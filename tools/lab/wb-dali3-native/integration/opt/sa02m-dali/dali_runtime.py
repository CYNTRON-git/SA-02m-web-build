#!/usr/bin/python3 -Es
"""Foreground SA-02m pilot. Default example is simulation with no external I/O."""
from __future__ import annotations

import argparse
import contextlib
import json
import os
import re
import secrets
import select
import signal
import sys
import threading
import time
from pathlib import Path

from dali_owner import Board, BoardSession, Denied, VerifiedBackend, keys, reject_duplicates, root_file
from sa02m_dali_engine import DaliEngine, DaliError, Epoch


class SimSession:
    """Independent register bank for the CLI demo, never a serial endpoint."""
    class Mark:
        inode = None
        def begin(self, _): self.inode = 1
        def complete(self):
            if self.inode is None: raise Denied("simulated write missing")
            self.inode = None

    def __init__(self, targets):
        self._mark, self._call = self.Mark(), threading.local()
        self._operation_lock = threading.Lock()
        self.epoch = Epoch("simulated:" + secrets.token_hex(8), 0xACED1234, secrets.token_hex(16))
        self.active, self.count = True, 0
        self.levels = {t: 23 for t in targets}
        self.pointers = [0, 0, 0]
        self.answers = [[0] * 16 for _ in range(3)]
        self.inflight = None

    def invalidate(self): self.active = False
    def check(self):
        if not self.active: raise Denied("simulated session ended")
        return self.epoch
    def attest(self): self.check()
    def home_bus_health(self, buses):
        self.check()
        if type(buses) is not frozenset or not buses.issubset({b for b,_ in self.levels}):
            raise Denied("invalid simulated bus health check")
        return buses
    def read_discrete(self, r, n):
        if n == 1 and 1010 <= r <= 1012: return [0]
        raise Denied("bad simulated bit")
    def read_input(self, r, n):
        if n == 1 and 1050 <= r <= 1052: return [1]
        bus, off = divmod(r - 1500, 1000)
        if n == 1 and 0 <= bus < 3 and off < 16: return [self.answers[bus][off]]
        raise Denied("bad simulated input")
    def read_holding(self, r, n):
        b, off = divmod(r - 1400, 1000)
        if not 0 <= b < 3: raise Denied("bad simulated bus")
        if (off, n) == (32, 1): return [self.pointers[b]]
        if (off, n) != (0, 32): raise Denied("bad simulated queue read")
        words = [0] * 32
        if self.inflight and self.inflight[0] == b:
            _, p, lo = self.inflight
            words[2*p:2*p+2] = [lo, 0x2000]
            key = (b+1, lo >> 9)
            if lo & 0x100:
                self.answers[b][p] = 0x100 | self.levels[key]
            else:
                self.levels[key] = lo & 255
                self.answers[b][p] = 0x200
            self.pointers[b] = (p+1) % 16
            self.inflight = None
        return words
    def write_holding(self, r, words):
        b, off = divmod(r - 1400, 1000)
        lo, hi = words
        p = self.pointers[b]
        if (self.inflight or off != 2*p or hi != 0x2000 or
                (b+1, lo >> 9) not in self.levels or (lo & 0x100 and lo & 255 != 160)):
            raise Denied("invalid simulated request")
        self.check()
        self._mark.begin(self.epoch)
        if not lo & 0x100 and self._call.gate() is not True:
            raise Denied("simulated command expired")
        self.answers[b][p] = 0
        self.inflight = (b, p, lo)
        self.count += 1


def simulate(a):
    spec = (("sim_light", a.bus, a.address),)
    from dali_owner import exact_int
    exact_int(a.bus, 1, 3); exact_int(a.address, 0, 63); exact_int(a.level, 0, 254)
    s = SimSession([(a.bus, a.address)])
    e = VerifiedBackend(s, DaliEngine(s, s), spec)
    before = e.requalify(a.bus, a.address)
    after = e.set_level_guarded(a.bus, a.address, a.level, lambda: True)
    print(json.dumps({"mode":"SIMULATION", "physical":False, "bus":a.bus, "address":a.address,
                      "observed_before":before, "requested":a.level,
                      "observed_after":after, "fc16_frames":s.count}))
    return 0


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def console(backend, session, lights, bridge, deadline, commands, *, script=False):
    """No startup commands; no retry on timeout, and EOF disarms/exits."""
    lookup = {name:(bus, address) for name, bus, address in lights}
    emit({"ready":True, "armed":False, "lights":list(lookup),
          "commands":"qualify|read|refresh <id>, arm, disarm, set! <id> <0..254>, quit"})
    local_arm_until = 0.0
    while time.monotonic() < deadline:
        session.check()
        if not bridge.ready.is_set():
            raise Denied("broker session ended")
        if not script and not select.select([sys.stdin], [], [], min(.2, max(0,deadline-time.monotonic())))[0]:
            continue
        row = sys.stdin.readline(300)
        if not row or row.strip() == "quit":
            return
        if len(row) == 300 and not row.endswith("\n"):
            raise Denied("oversized console instruction")
        bits = row.strip().split()
        try:
            if len(bits) == 2 and bits[0] in ("qualify","read","refresh") and bits[1] in lookup:
                target = lookup[bits[1]]
                if bits[0] == "refresh":
                    emit({"accepted_for_read":bool(bridge.refresh(bits[1]))})
                else:
                    call = backend.requalify if bits[0] == "qualify" else backend.query
                    emit({"observed":call(*target),"id":bits[1]})
            elif bits == ["arm"]:
                armed = bool(commands and bridge.arm())
                local_arm_until = min(deadline,time.monotonic()+60) if armed else 0
                emit({"armed":armed})
            elif bits == ["disarm"]:
                local_arm_until = 0
                bridge.disarm()
                emit({"armed":False})
            elif (len(bits) == 3 and bits[0] == "set!" and bits[1] in lookup and
                    re.fullmatch(r"[0-9]{1,3}", bits[2]) and int(bits[2]) <= 254):
                if not commands or time.monotonic() >= local_arm_until:
                    raise Denied("local interactive arm required")
                # One explicit console command on this terminal has its own short
                # grant; independent of MQTT, never extended by broker activity.
                expires = min(local_arm_until, time.monotonic() + 15)
                value = backend.set_level_guarded(*lookup[bits[1]], int(bits[2]),
                                                   lambda: time.monotonic() < expires and bridge.ready.is_set())
                emit({"id":bits[1], "observed":value})
            else:
                emit({"error":"invalid_local_instruction"})
        except DaliError as exc:
            emit({"error":exc.code, "actuation_possible":exc.actuation_possible})
        except Denied as exc:
            emit({"error":str(exc)})
    emit({"closed":"bench_time_limit"})


def broker_settings(v):
    keys(v,"driver_password")
    password = v["driver_password"]
    if type(password) is not str or not 16 <= len(password) <= 128 or not password.isascii() or not password.isprintable():
        raise Denied("invalid dedicated driver credential")
    return password


def board_bench(args):
    from dali_broker import PrivateBroker, publish_session
    cfg = json.loads(root_file(args.config, private=True), object_pairs_hook=reject_duplicates)
    if type(cfg) is dict and cfg.get("enabled") is False:
        emit({"enabled":False, "port_opened":False, "broker_started":False})
        return 0
    keys(cfg, "enabled board mqtt allow_level")
    if (cfg["enabled"] is not True or os.geteuid() != 0 or not sys.stdin.isatty() or
            not args.take_isolated_port or type(cfg["allow_level"]) is not bool):
        raise Denied("requires root on isolated bench, local TTY and explicit port-takeover flag")
    board = Board.parse(cfg["board"])
    allow = cfg["allow_level"] and args.allow_level
    if allow and board.baud < 9600:
        raise Denied("under 9600 baud: identity/query only; full preflight can exceed the five-second MQTT grant")
    if args.home_zones:
        from dali_home_peer import HomeLighting, local_peer
        config = json.loads(root_file(args.home_zones, private=True), object_pairs_hook=reject_duplicates)
        # Validate even the labels and route selection before taking a port.
        HomeLighting(board, None, config)
        with BoardSession(board) as session:
            e = DaliEngine(session, session, timeout=40 if board.baud < 9600 else 10)
            guarded = VerifiedBackend(session, e, board.lights)
            def ready():
                try:
                    session.check()
                    return time.monotonic() < session._expires
                except (OSError, RuntimeError):
                    return False
            lighting = HomeLighting(board, guarded, config, live=ready)
            with local_peer(lighting):
                emit({"mode":"HOME_DALI_ISOLATED_PILOT", "mqtt_command_transport":False,
                      "commands":"qualify <light>, arm, disarm, quit", "allowed":allow})
                while ready():
                    if not select.select([sys.stdin], [], [], .2)[0]:
                        continue
                    line = sys.stdin.readline(300)
                    if not line or line.strip() == "quit":
                        break
                    if len(line) == 300 and not line.endswith("\n"):
                        raise Denied("oversized console instruction")
                    bits = line.strip().split()
                    try:
                        if len(bits) == 2 and bits[0] == "qualify":
                            emit({"observed":lighting.qualify(bits[1]),"id":bits[1]})
                        elif bits == ["arm"] and allow:
                            emit({"armed":lighting.arm(session._expires)})
                        elif bits == ["disarm"]:
                            lighting.disarm()
                            emit({"armed":False})
                        else:
                            emit({"error":"invalid_local_instruction"})
                    except (DaliError, ValueError, Denied) as exc:
                        emit({"error":exc.code if isinstance(exc,DaliError) else type(exc).__name__})
            return 0
    driver_pw = broker_settings(cfg["mqtt"])
    hashes = root_file("/etc/sa02m/dali-bench.passwd", private=True, limit=4096)
    # Keep the preexisting private MQTT bench unchanged.
    with PrivateBroker([x[0] for x in board.lights], hashes) as broker, BoardSession(board) as session:
        e = DaliEngine(session, session, timeout=40 if board.baud < 9600 else 10)
        guarded = VerifiedBackend(session, e, board.lights)
        with publish_session(guarded, board.lights, broker, driver_pw, allow,
                             session.invalidate) as bridge:
            emit({"mode":"ISOLATED_HARDWARE_BENCH", "model":board.model, "serial":board.serial,
                  "unit":board.unit, "dedicated_broker_unix":broker.path, "level_enabled":allow})
            console(guarded, session, board.lights, bridge, session._expires, allow)
    return 0


def sim_broker(args):
    from dali_broker import PrivateBroker, publish_session
    names = (("sim_light", 1, 7),)
    hashfile, config = Path(args.hashes), Path(args.credentials)
    for entry in (hashfile, config):
        st = entry.lstat()
        if not entry.is_file() or entry.is_symlink() or st.st_uid != os.getuid() or st.st_mode & 0o077:
            raise Denied("fixture credentials must belong to this unprivileged user, mode 0600")
    password = broker_settings(json.loads(config.read_text(), object_pairs_hook=reject_duplicates))
    with PrivateBroker(["sim_light"], hashfile.read_text(), physical=False,
                       fixture_executable=args.mosquitto) as broker:
        s = SimSession([(1,7)])
        b = VerifiedBackend(s, DaliEngine(s,s), names)
        with publish_session(b, names, broker, password, True, s.invalidate) as client:
            emit({"mode":"SIMULATION","physical":False,"dedicated_broker_unix":broker.path})
            console(b,s,names,client,time.monotonic()+120,True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action",required=True)
    s = commands.add_parser("simulate",help="self-contained, no broker/UART/network")
    s.add_argument("--bus",type=int,default=1); s.add_argument("--address",type=int,default=7)
    s.add_argument("--level",type=int,default=90); s.set_defaults(run=simulate)
    s = commands.add_parser("bench",help="foreground dedicated isolated physical bench only")
    s.add_argument("--config",default="/etc/sa02m/dali-bench.json")
    s.add_argument("--take-isolated-port",action="store_true",help="allow coordinator to pause managed services")
    s.add_argument("--allow-level",action="store_true",help="also requires allow_level=true and explicit local arm")
    s.add_argument("--home-zones", help="explicit root-owned bench zone map; separate root-peer mode, no MQTT")
    s.set_defaults(run=board_bench)
    s = commands.add_parser("sim-mqtt",help="private unprivileged Unix broker + simulation, no UART")
    s.add_argument("--mosquitto",required=True); s.add_argument("--hashes",required=True)
    s.add_argument("--credentials",required=True); s.set_defaults(run=sim_broker)
    args = parser.parse_args()
    def interrupt(_sig, _frame):
        raise KeyboardInterrupt
    if args.action != "simulate":
        signal.signal(signal.SIGTERM, interrupt)
        signal.signal(signal.SIGHUP, interrupt)
    try:
        return args.run(args)
    except KeyboardInterrupt:
        return 130
    except (ValueError, KeyError, OSError, RuntimeError, DaliError, ImportError) as exc:
        # Never stringify a credentials document or a subprocess command line.
        print("DALI bench refused:", str(exc) if isinstance(exc, (Denied,DaliError)) else type(exc).__name__,
              file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())

