"""SA-02m local radio supervisor. No HTTP listener, no network keys in status."""
import asyncio
import json
import logging
import math
import os
from pathlib import Path
import re
import signal
import socket
import sys
import time

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE / "vendor")]

from bridge import Bridge
from discovery import scan
from network import Network, Refusal
from zboss_worker import Remote

LOG = logging.getLogger("sa02m-radio")
RUNTIME = Path("/run/sa02m-radio")
DATA = Path("/var/lib/sa02m-radio")
FIELDS = {"identify": {"id"}, "configure": {"id"}, "start": {"adapter"}, "form": {"adapter", "channel"}, "stop": set(),
          "join": {"seconds"}, "rename": {"id", "name"}, "read": {"id"},
          "set": {"id", "control", "value"}, "remove": {"id"}}
RANGES = {"power": (0, 1), "brightness": (0, 100), "color_temp": (153, 500)}


def require(ok, error="invalid"):
    if not ok:
        raise Refusal(error)


def validate(req):
    require(type(req) is dict and type(req.get("action")) is str)
    action = req["action"]
    require(action in FIELDS and req.keys() == FIELDS[action] | {"action"})
    if "id" in req:
        require(type(req["id"]) is str and re.fullmatch(r"zb_[a-f0-9]{16}_[1-9][0-9]{0,2}", req["id"]))
    if "adapter" in req:
        require(type(req["adapter"]) is str and re.fullmatch("[a-f0-9]{16}", req["adapter"]))
    if action == "form":
        require(type(req["channel"]) is int and 11 <= req["channel"] <= 26)
    elif action == "join":
        require(type(req["seconds"]) is int and req["seconds"] in (0, 120))
    elif action == "rename":
        name = req["name"]
        require(type(name) is str and name.isprintable() and name.strip() and len(name) <= 64)
    elif action == "set":
        tag = req["control"]
        require(type(tag) is str and tag in RANGES and type(req["value"]) is int)
        low, high = RANGES[tag]
        require(low <= req["value"] <= high)
    return action


def encode(value):
    return json.dumps(value, allow_nan=False, ensure_ascii=False, separators=(",", ":")).encode()


def atomic(path, data, private):
    tmp = path.with_suffix(".tmp")
    with tmp.open("wb") as file:
        os.fchmod(file.fileno(), 0o600 if private else 0o644)
        file.write(encode(data))
        if private:
            file.flush()
            os.fsync(file.fileno())
    tmp.replace(path)
    if private:
        fd = os.open(path.parent, os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)


class Radio:
    def __init__(self, runtime=RUNTIME, directory=DATA, discover=scan, factory=Network):
        self.runtime, self.directory = runtime, directory
        self.config = directory / "settings.json"
        self.home = runtime / "home.json"
        self.discover, self.factory = discover, factory
        saved = json.loads(self.config.read_bytes()) if self.config.exists() else {}
        self.names = saved.get("names", {})
        self.selected = saved.get("selected", "")
        self.adapters = []
        self.state, self.error = "idle", ""
        self.channel, self.deadline, self.retry = 0, 0, 0
        self.attempt = 0
        self.network = self.port = self.opening = self.bridge = None
        self.guard = asyncio.Lock()
        self.dirty = asyncio.Event()
        self.failed = False
        self.previous = []
        self.generation = 0
        self.next_pulse = 0

    def save(self, selected, names):
        atomic(self.config, {"selected": selected, "names": names}, True)
        self.selected, self.names = selected, names

    def changed(self):
        self.dirty.set()

    def lost(self):
        self.failed = True
        self.changed()

    def snapshot(self):
        if self.network and self.state == "online" and not self.failed:
            if isinstance(self.network, Remote):
                return [dict(row, name=self.names.get(key, row["name"])) for key, row in self.network.devices.items()]
            return [p.snapshot(self.names.get(key)) for key, p in self.network.points.items()]
        return [dict(row, online=False) for row in self.previous]

    def status(self):
        net = self.network if self.state == "online" else None
        return dict(ok=True, adapters=self.adapters, state=self.state, error=self.error,
                    interviews=list(net.interviews) if net else [], added=sorted(net.added) if net else [],
                    selected=self.selected, channel=self.channel, devices=self.snapshot(),
                    join=max(0, math.ceil(self.deadline - time.monotonic())))

    def flush(self):
        pulse = time.monotonic() >= self.next_pulse
        if not self.dirty.is_set() and not pulse:
            return
        rows = self.snapshot()
        self.dirty.clear()
        self.export(rows, pulse)
        self.previous = rows
        if pulse:
            self.next_pulse = time.monotonic() + 25

    def export(self, rows, pulse):
        atomic(self.home, {"version": 1, "devices": rows}, False)
        if self.bridge:
            self.bridge.publish(rows, self.state == "online" and not self.failed, pulse)

    def presence(self):
        return {"ok": True, "present": bool(self.adapters)}

    def command_epoch(self, owner):
        return self.generation

    async def mqtt_dispatch(self, req):
        return await self.dispatch(req)

    async def shutdown(self):
        async with self.guard:
            await self.close()

    def match(self, uid):
        return next((a for a in self.adapters if a["id"] == uid and not a["issue"]), None)

    async def close(self):
        self.state = "idle"
        self.generation += 1
        self.channel = self.deadline = 0
        self.changed()
        self.flush()
        if self.opening:
            self.opening.cancel()
            await asyncio.gather(self.opening, return_exceptions=True)
            self.opening = None
        if self.network:
            try:
                await asyncio.wait_for(self.network.close(), 12)
            except Exception as exc:
                LOG.error("shutdown: %s", type(exc).__name__)
                # A stuck serial transport must die before a new process can own it.
                raise SystemExit(1) from None
        self.network = self.port = None
        self.failed = False

    def start(self, adapter, channel=None):
        self.port = adapter
        factory = Remote if self.factory is Network and adapter["stack"] == "zboss" else self.factory
        self.network = factory(self.changed, self.lost)
        self.state, self.error = "starting", ""
        self.opening = asyncio.create_task(asyncio.wait_for(
            self.network.open(adapter, self.directory, channel), 75))

    async def maintain(self):
        self.adapters = self.discover()
        if self.guard.locked() or not self.selected:
            return
        async with self.guard:
            adapter = self.match(self.selected)
            if adapter != self.port or not adapter:
                if self.network:
                    await self.close()
                self.state, self.error = "missing", ""
                self.attempt = self.retry = 0
            if not adapter:
                return
            if self.failed or self.opening and self.opening.done():
                try:
                    if self.opening and self.opening.done():
                        self.channel = self.opening.result()
                    if self.failed:
                        raise Refusal("connection")
                except Exception as exc:
                    error = str(exc) if isinstance(exc, Refusal) else "connection"
                    if isinstance(exc, TimeoutError):
                        error = "timeout"
                    LOG.warning("coordinator: %s (%s)", error, type(exc).__name__)
                    await self.close()
                    self.port = adapter
                    self.state, self.error = "error", error
                    self.attempt = min(6, self.attempt + 1)
                    self.retry = time.monotonic() + 2 ** self.attempt
                    return
                self.opening = None
                self.attempt, self.retry = 0, 0
                self.state = "online"
                self.changed()
            if not self.network and self.error not in ("not_formed", "mismatch", "dependencies", "identity", "unsupported"):
                if time.monotonic() >= self.retry:
                    self.start(adapter)
            if self.deadline and time.monotonic() >= self.deadline:
                try:
                    await asyncio.wait_for(self.network.app.permit(0), 6)
                    self.deadline = 0
                    self.network.pairing = False
                except Exception:
                    self.lost()

    async def change(self, action, req):
        if action == "stop":
            self.save("", self.names)
            await self.close()
            self.error = ""
            return
        self.adapters = self.discover()
        if action in ("start", "form"):
            adapter = self.match(req["adapter"])
            require(adapter, "unavailable")
            require(self.state not in ("starting", "online"), "busy")
            if action == "form":
                require(self.error == "not_formed" and adapter == self.port, "denied")
            self.save(adapter["id"], self.names)
            await self.close()
            self.start(adapter, req.get("channel"))
            return
        require(self.state == "online" and not self.failed and
                self.match(self.selected) == self.port, "offline")
        if action == "join":
            seconds = req["seconds"]
            require(not seconds or not self.deadline, "busy")
            if seconds:
                self.network.interviews.clear()
                self.network.added.clear()
            self.network.pairing = bool(seconds)
            self.deadline = time.monotonic() + seconds
            try:
                await self.network.app.permit(seconds)
            except BaseException:
                self.lost()
                raise
            if not seconds:
                self.deadline = 0
            return
        key = req["id"]
        if isinstance(self.network, Remote):
            require(key in self.network.devices, "offline")
            if action == "rename":
                self.save(self.selected, {**self.names, key: req["name"].strip()})
            else:
                await self.network.command(req)
                if action == "remove":
                    self.remove_names(key)
            return
        point = self.network.points.get(key)
        require(point, "offline")
        if action == "rename":
            self.save(self.selected, {**self.names, key: req["name"].strip()})
        elif action == "remove":
            await self.network.app.remove(point.ep.device.ieee, remove_children=False)
            self.remove_names(key)
        elif action == "identify":
            require(3 in point.ep.in_clusters, "unsupported")
            require(not point.lock.locked(), "busy")
            await point.identify()
        elif action in ("read", "configure"):
            require(point.clusters, "unsupported")
            require(not point.lock.locked(), "busy")
            await point.refresh(action == "configure")
        else:
            require(req["control"] in point.controls(), "unsupported")
            require(point.snapshot("")["online"], "offline")
            require(not point.lock.locked(), "busy")
            await point.write(req["control"], req["value"])

    def remove_names(self, key):
        prefix = key.rsplit("_", 1)[0] + "_"
        self.save(self.selected, {k: v for k, v in self.names.items() if not k.startswith(prefix)})

    async def dispatch(self, req):
        try:
            action = validate(req)
            require(not self.guard.locked(), "busy")
            async with self.guard:
                await asyncio.wait_for(self.change(action, req), 18)
                self.changed()
                self.flush()
            return {"ok": True}
        except Refusal as exc:
            return {"ok": False, "error": str(exc)}
        except TimeoutError:
            return {"ok": False, "error": "timeout"}
        except Exception as exc:
            LOG.warning("command: %s", type(exc).__name__)
            return {"ok": False, "error": "failed"}

    async def run(self):
        while True:
            await self.maintain()
            self.flush()
            for _ in range(10):
                await asyncio.sleep(0.1)
                if self.dirty.is_set():
                    self.flush()


def unique(pairs):
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError("duplicate")
    return result


async def client(radio, reader, writer):
    try:
        body = await asyncio.wait_for(reader.readuntil(b"\n"), 2)
        if body == b"GET\n":
            reply = radio.status()
        elif body == b"PRESENCE\n":
            reply = radio.presence()
        else:
            req = json.loads(body.decode(), object_pairs_hook=unique)
            if type(req) is dict and req.get("action") == "pmg24" and req.get("operation") == "stage":
                size = req.get("size")
                if type(size) is not int or not 0 < size <= 393216:
                    raise ValueError("image")
                payload = await asyncio.wait_for(reader.readexactly(size), 5)
                reply = await radio.dispatch(req, payload)
            else:
                reply = await radio.dispatch(req)
        writer.write(encode(reply) + b"\n")
        await asyncio.wait_for(writer.drain(), 2)
    except (ValueError, RecursionError, OSError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        pass
    finally:
        writer.close()


async def serve(radio, broker=1883):
    path = radio.runtime / "radio.sock"
    inherited = os.getenv("LISTEN_PID") == str(os.getpid()) and os.getenv("LISTEN_FDS") == "1"
    if not inherited:
        path.unlink(missing_ok=True)
    radio.bridge = Bridge(radio.mqtt_dispatch, radio.changed, radio.command_epoch, broker)
    runner = asyncio.create_task(radio.run())
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        loop.add_signal_handler(sig, runner.cancel)
    args = {"sock": socket.socket(fileno=3)} if inherited else {"path": path}
    server = await asyncio.start_unix_server(lambda r, w: client(radio, r, w),
                                             limit=2048, backlog=12, **args)
    if not inherited:
        path.chmod(0o660)
    try:
        async with server:
            await runner
    except asyncio.CancelledError:
        pass
    finally:
        await radio.shutdown()
        radio.bridge.close()


if __name__ == "__main__":
    sys.modules["service"] = sys.modules[__name__]
    logging.basicConfig(level=logging.WARNING)
    for package in ("bellows", "zigpy", "zigpy_znp", "serialx"):
        logging.getLogger(package).setLevel(logging.CRITICAL)
    from hub import Hub
    asyncio.run(serve(Hub()))
