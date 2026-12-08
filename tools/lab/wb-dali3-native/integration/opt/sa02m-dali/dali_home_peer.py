"""Opt-in local peer for one manually leased/armed, isolated DALI bench."""
import contextlib
import hashlib
import json
import os
import re
import socket
import socketserver
import stat
import struct
import threading
import time
import uuid

from sa02m_dali_engine import Busy, DaliError

PATH = "/run/sa02m-dali-home.sock"


class HomeLighting:
    def __init__(self, board, backend, definitions, *, clock=time.monotonic,
                 wall=time.time, live=lambda:False):
        if type(definitions) is not list or not 1 <= len(definitions) <= 24:
            raise ValueError("invalid zone list")
        self.backend, self.clock, self.wall, self.live = backend, clock, wall, live
        self.lock = threading.RLock()
        self.rows, self.labels, self.samples, self.limits, self.results = {}, {}, {}, {}, {}
        self.armed = 0
        self.arm_token = None
        self._health_fenced = False
        self.disarmed = threading.Event()
        self.disarmed.set()
        self.last_on = {}
        self.qual_epoch = {}
        lights = {name:(bus, addr) for name,bus,addr in board.lights}
        selected = set()
        for spec in definitions:
            if type(spec) is not dict or set(spec) != {"light","name","room_id","default_on_percent"}:
                raise ValueError("invalid zone fields")
            light, label, room, default = (spec[k] for k in ("light","name","room_id","default_on_percent"))
            if (type(light) is not str or light not in lights or light in selected
                    or type(label) is not str or not 1 <= len(label) <= 70
                    or any(ord(c)<32 for c in label)
                    or (room is not None and (type(room) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}",room)))
                    or type(default) is not int or not 1 <= default <= 100):
                raise ValueError("invalid zone selection")
            selected.add(light)
            bus, addr = lights[light]
            ident = "dali3_"+hashlib.sha256(f"{board.serial}:{bus}:{addr}".encode()).hexdigest()[:20]
            self.rows[ident] = {"id":ident,"name":label,"room_id":room}
            self.labels[light] = (ident,bus,addr)
            self.limits[ident] = (bus,addr,(default*254+50)//100)

    def _observe(self, ident, level):
        if type(level) is not int or not 0 <= level <= 254:
            raise ValueError("invalid DALI level")
        self.samples[ident] = (self.clock(),self.wall(),level,True)
        if level > 0:
            self.last_on[ident] = level

    def _stale(self, ident):
        if ident in self.samples:
            self.samples[ident] = (*self.samples[ident][:3],False)
        self.qual_epoch.pop(ident,None)

    def qualify(self, light):
        with self.lock:
            if light not in self.labels:
                raise ValueError("unknown named light")
            ident,bus,addr = self.labels[light]
            self._stale(ident)
            level = self.backend.requalify(bus,addr)
            self._observe(ident,level)
            self.qual_epoch[ident] = str(uuid.uuid4())
            return level

    def disarm(self):
        self.disarmed.set()
        with self.lock:
            self.armed = 0
            self.arm_token = None

    def arm(self, deadline):
        with self.lock:
            self.armed = min(deadline,self.clock()+60) if self.live() and not self._health_fenced else 0
            if self.armed:
                self.arm_token = str(uuid.uuid4())
                self.disarmed.clear()
            else:
                self.arm_token = None
                self.disarmed.set()
            return not self.disarmed.is_set()

    def _ready(self, ident):
        sample = self.samples.get(ident)
        good = self.live() and sample and sample[3] and 0 <= self.clock()-sample[0] <= 60
        return bool(good)

    def _operation_epoch(self, ident):
        if self.arm_token and ident in self.qual_epoch:
            tag = hashlib.sha256((self.arm_token+self.qual_epoch[ident]).encode()).hexdigest()
            return str(uuid.UUID(hex=tag[:32]))
        return None

    def _capacity(self, ident):
        bus,addr,_ = self.limits[ident]
        return self.backend.engine.can_set_cached(bus,addr)

    def _snapshot(self):
        # No Modbus at startup or after all observations have aged out. A
        # cached lamp value never causes a new DALI QUERY/FC16. Health is an
        # independent, bounded witness for this particular snapshot only.
        buses = frozenset(bus for ident,(bus,_,_) in self.limits.items() if self._ready(ident))
        healthy = frozenset()
        if buses and not self._health_fenced:
            try:
                healthy = self.backend.home_bus_health(buses)
                if (type(healthy) is not frozenset or not healthy.issubset(buses)
                        or any(type(b) is not int for b in healthy)):
                    raise ValueError("invalid bus health witness")
            except Busy:
                # A concurrent operation still holds the same serializer.
                # This response is read-only, not a revocation of its grant.
                healthy = frozenset()
            except (OSError, RuntimeError, DaliError, ValueError, TypeError, AttributeError):
                healthy = frozenset()
                self._health_fenced = True
                self.disarm()
                for ident in self.rows:
                    self._stale(ident)
            else:
                for ident,(bus,_,_) in self.limits.items():
                    if bus in buses - healthy:
                        self._stale(ident)
        out = []
        for ident,row in self.rows.items():
            sample = self.samples.get(ident)
            fresh = self.limits[ident][0] in healthy and self._ready(ident)
            token = self._operation_epoch(ident)
            control = bool(fresh and token and not self.disarmed.is_set()
                           and self.clock() < self.armed and self._capacity(ident))
            out.append({**row,"level":sample[2] if sample else None,"observed_at":sample[1] if sample else None,
                        "quality":"live" if fresh else "cached" if sample else "unknown",
                        "can_control":control,"arm_token":token if control else None})
        return {"zones":out}

    def __call__(self, request):
        rejected = {"status":"rejected"}
        with self.lock:
            if request == {"op":"snapshot"}:
                return self._snapshot()
            if type(request) is not dict or set(request) != {"op","id","instance","value","command_id","arm_token","expires_mono"}:
                return rejected
            ident, instance, value, cid = (request[k] for k in ("id","instance","value","command_id"))
            if request["op"] != "set" or type(ident) is not str or ident not in self.rows or type(cid) is not str:
                return rejected
            try:
                if str(uuid.UUID(cid)) != cid:
                    return rejected
            except ValueError:
                return rejected
            if not (instance == "on" and type(value) is bool
                    or instance == "brightness" and type(value) in (float,int)
                    and 0 <= value <= 100 and int(value) == value):
                return rejected
            arm_token = request["arm_token"]
            command = (ident,instance,type(value).__name__,value,arm_token)
            if cid in self.results:
                old, result = self.results[cid]
                return result if old == command else rejected
            expires = request["expires_mono"]
            now = self.clock()
            if type(expires) not in (int,float) or not now < expires <= now+5:
                return rejected
            if (len(self.results) >= 256 or not self._ready(ident) or self.disarmed.is_set()
                    or self.clock() >= self.armed or arm_token is None or arm_token != self._operation_epoch(ident)
                    or not self._capacity(ident)):
                return rejected
            bus, addr, default = self.limits[ident]
            level = ((self.last_on.get(ident,default)) if value else 0) if instance == "on" else (int(value)*254+50)//100
            deadline = min(self.armed,expires)
            def admitted():
                return not self.disarmed.is_set() and arm_token == self._operation_epoch(ident) and self.clock() < deadline and self._ready(ident)
            self.results[cid] = (command,{"status":"outcome_unknown"})
            try:
                observed = self.backend.set_level_guarded(bus,addr,level,admitted)
                if observed != level:
                    raise ValueError("unconfirmed readback")
                self._observe(ident,observed)
                result = {"status":"observed","observed":observed}
            except DaliError as exc:
                for peer,(peer_bus,_,_) in self.limits.items():
                    if peer_bus == bus:
                        self._stale(peer)
                result = {"status":"outcome_unknown" if exc.actuation_possible else "rejected"}
            except Exception:
                for peer in self.limits:
                    self._stale(peer)
                result = {"status":"outcome_unknown"}
            self.results[cid] = (command,result)
            return result


def _bound_server(lighting):
    class Handler(socketserver.StreamRequestHandler):
        def handle(self):
            self.request.settimeout(.5)
            if struct.unpack("3i", self.request.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))[1] != 0:
                return
            try:
                raw = self.rfile.readline(2049)
                if len(raw)>2048 or not raw.endswith(b"\n"):
                    return
                reply = lighting(json.loads(raw))
                self.wfile.write(json.dumps(reply,allow_nan=False).encode()+b"\n")
            except (ValueError,OSError):
                return
    return Handler


@contextlib.contextmanager
def local_peer(lighting):
    if os.geteuid() != 0 or not stat.S_ISDIR(os.lstat("/run").st_mode) or os.lstat("/run").st_uid != 0:
        raise PermissionError("root-owned runtime directory required")
    # Existing path is a refusal, not an excuse to remove another listener.
    with socketserver.UnixStreamServer(PATH, _bound_server(lighting), bind_and_activate=False) as srv:
        old = os.umask(0o177)
        try:
            srv.server_bind()
        finally:
            os.umask(old)
        ino = os.lstat(PATH).st_ino
        try:
            if stat.S_IMODE(os.lstat(PATH).st_mode) != 0o600:
                raise PermissionError("unexpected DALI socket permissions")
            srv.server_activate()
            thread = threading.Thread(target=srv.serve_forever,daemon=True)
            thread.start()
            try:
                yield
            finally:
                lighting.disarm()
                srv.shutdown()
                thread.join()
        finally:
            if os.path.lexists(PATH) and os.lstat(PATH).st_ino == ino:
                os.unlink(PATH)
