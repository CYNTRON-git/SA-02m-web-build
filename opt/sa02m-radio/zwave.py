"""Z-Wave.Me classic static and bridge Serial API for UZB and Z-Station interface 00."""
import asyncio
import contextlib
import hashlib
import json
import math
import os
import re
import secrets
import time

from network import Refusal, stable_port
from zwave_cc import BINARY, GETS, LEVEL, SECURE, Node, parse_nif
from zwave_link import Serial

INIT, APPLICATION, CAPABILITIES, SETUP = 0x02, 0x04, 0x07, 0x0B
SEND, VERSION, MEMORY_ID, UPDATE, ADD, REMOVE, REQUEST = 0x13, 0x15, 0x20, 0x49, 0x4A, 0x4B, 0x60
BRIDGE_APPLICATION, BRIDGE_SEND = 0xA8, 0xA9
MODE = {"include": ADD, "exclude": REMOVE}
WINDOW = 60
SIGNATURES = {
    "uzb": (5, {bytes.fromhex("011504000001"), bytes.fromhex("011500000000")}),
    "station": (7, {bytes.fromhex("014704010301")}),
}
REGIONS = {0: "EU", 1: "US", 2: "ANZ", 3: "HK", 5: "IN", 6: "IL",
           7: "RU", 8: "CN", 9: "US LR", 0x20: "JP", 0x21: "KR"}


def _bits(mask):
    return {n + 1 for n in range(8 * len(mask)) if mask[n // 8] & (1 << (n % 8))}


def _expect(test, reason="mismatch"):
    if not test:
        raise Refusal(reason)


def _save(path, doc):
    tmp = path.with_suffix(".tmp")
    with tmp.open("w", encoding="ascii") as stream:
        os.fchmod(stream.fileno(), 0o600)
        json.dump(doc, stream, sort_keys=True)
        stream.flush()
        os.fsync(stream.fileno())
    tmp.replace(path)
    fd = os.open(path.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


class Driver:
    def __init__(self, changed, lost):
        self.changed, self.lost = changed, lost
        self.link = Serial(self._event, self._lost)
        self.nodes = {}
        self.info = self.mode = self.result = ""
        self.supported = set()
        self.primary = self.bridge = False
        self.ready = False
        self.resume = None
        self.region = "?"
        self.deadline = 0
        self.job = self.heartbeat = None
        self.lock = asyncio.Lock()
        self.cb = 0
        self.response = self.callback = self.progress = None
        self.stopping = asyncio.Event()
        self.closing = False

    def _lost(self):
        if not self.closing:
            self.ready = False
            self.stopping.set()
            self.lost()

    async def open(self, adapter, directory):
        _expect(adapter.get("variant") in SIGNATURES and adapter.get("stack") == "zwave"
                and not adapter.get("issue") and re.fullmatch(r"[a-f0-9]{16}", adapter["id"]))
        try:
            import serialx
        except ImportError:
            raise Refusal("dependencies") from None
        self.adapter = dict(adapter)
        self.chip, signatures = SIGNATURES[adapter["variant"]]
        self.storage = directory / ("zwave-" + adapter["id"] + ".json")
        self.path = stable_port(adapter)
        try:
            await serialx.create_serial_connection(asyncio.get_running_loop(), lambda: self.link,
                                                   self.path, 115200, exclusive=True)
            self._same_port()
            caps = await self.link.call(CAPABILITIES)
            _expect(len(caps) >= 40 and caps[2:8] in signatures)
            self.supported = _bits(caps[8:40])
            _expect({INIT, MEMORY_ID, VERSION, REQUEST} <= self.supported, "unsupported")
            version = await self.link.call(VERSION)
            release, separator, kind = version.partition(b"\0")
            _expect(separator and release and kind in (b"\x01", b"\x07"), "unsupported")
            self.bridge = kind == b"\x07"
            if self.bridge:
                _expect(self.chip == 7 and BRIDGE_SEND in self.supported, "unsupported")
            else:
                _expect(SEND in self.supported, "unsupported")
            # A 16-bit Node ID means the device is running a different packet format.
            self.identity = await self.link.call(MEMORY_ID)
            _expect(len(self.identity) == 5 and 1 <= self.identity[4] <= 232 and
                    self.identity[:4] not in (b"\0" * 4, b"\xff" * 4))
            self.saved = {}
            if self.storage.exists():
                registry = json.loads(self.storage.read_text(encoding="ascii"))
                _expect(isinstance(registry, dict))
                if registry.get("network") == self.identity.hex():
                    self.resume = registry.get("scan_region")
                    self.saved = registry["nodes"]
                    _expect(isinstance(self.saved, dict))
            await self._inventory()
            if SETUP in self.supported and self.api >= 8:
                setup = await self.link.call(SETUP, b"\x01")
                if len(setup) >= 2 and setup[0] == 1 and setup[1] & 0x20:
                    value = await self.link.call(SETUP, b"\x20")
                    if len(value) == 2 and value[0] == 0x20:
                        self.region = REGIONS.get(value[1], "?")
            role = "primary" if self.primary else "secondary"
            library = "Bridge" if self.bridge else "Static"
            self.info = (f"Z-Wave.Me · {caps[0]}.{caps[1]} · {library} {role} · RF {self.region}"
                         " · Classic · no S0/S2")
            self.ready = True
            self.heartbeat = asyncio.create_task(self._watch())
            if self.resume and self.resume == self.region and self._resumable():
                self._begin("scan")
            elif self.resume:
                self._save_registry(self.saved, None)
        except BaseException:
            self.link.close()
            raise

    def _same_port(self):
        _expect(self.path == stable_port(self.adapter))

    async def _check(self):
        _expect(self.ready and not self.closing, "offline")
        self._same_port()
        if await self.link.call(MEMORY_ID) != self.identity:
            self.link.connection_lost(None)
            raise Refusal("mismatch")

    def _resumable(self):
        return self.adapter.get("persistent") is True and self.region != "?"

    def _save_registry(self, nodes, region):
        _save(self.storage, {"network": self.identity.hex(), "nodes": nodes, "scan_region": region})
        self.resume = region

    async def _inventory(self, renewed=None):
        data = await self.link.call(INIT)
        _expect(len(data) == 34 and data[2] == 29 and data[32] == self.chip and not data[1] & 1)
        self.primary, self.api = not (data[1] & 4), data[0]
        known = _bits(data[3:32]) - {self.identity[4]}
        saved, nodes = {}, {}
        for number in sorted(known):
            # Never attach the old Home binding to a reassigned node number.
            token = self.saved.get(str(number)) if number != renewed else None
            if token is None:
                token = secrets.token_hex(8)
            _expect(isinstance(token, str) and re.fullmatch(r"[a-f0-9]{16}", token))
            saved[str(number)] = token
            source = self.identity + bytes([number]) + bytes.fromhex(token)
            uid = "zw_" + hashlib.sha256(source).hexdigest()[:16] + "_1"
            previous = self.nodes.get(number)
            nodes[number] = previous if previous and previous.uid == uid else Node(number, uid)
        if saved != self.saved or not self.storage.exists():
            # Reassignment or a changed topology invalidates automatic radio polling.
            self._save_registry(saved, None)
        self.saved, self.nodes = saved, nodes
        self.changed()

    def _next(self):
        self.cb = self.cb % 255 + 1
        return self.cb

    def _event(self, fn, payload):
        if self.progress is not None and fn == self.progress[0] and payload:
            _, tokens, queue = self.progress
            if payload[0] in tokens and len(payload) >= 2:
                if queue.full():
                    self.stopping.set()
                else:
                    queue.put_nowait(payload)
        if fn == (BRIDGE_SEND if self.bridge else SEND) and len(payload) >= 2 and self.callback:
            token, future = self.callback
            if payload[0] == token and not future.done():
                future.set_result(payload[1])
        if not self.ready or self.closing:
            return
        if fn == UPDATE and payload:
            if payload[0] in (0x20, 0x40):
                # An external topology change invalidates all admitted commands.
                if self.mode not in MODE:
                    self.link.connection_lost(None)
                return
            if payload[0] == 0x81:
                self._deliver(None, b"", None)
            elif payload[0] == 0x84 and len(payload) >= 3:
                item = parse_nif(payload[1:])
                if item:
                    node = self.nodes.get(payload[1])
                    if node and (item[2] & SECURE):
                        node.nif(item)
                        self.changed()
                    self._deliver(payload[1], b"", item)
            return
        if self.bridge:
            if (fn != BRIDGE_APPLICATION or len(payload) < 6 or
                    payload[1] != self.identity[4]):
                return
            # No virtual destination, no multicast or broadcast proxying.
            if payload[0] & 0x0C:
                return
            payload = payload[:1] + payload[2:]
        elif fn != APPLICATION or len(payload) < 5:
            return
        flags, number, size = payload[:3]
        node = self.nodes.get(number)
        if not node or flags & 0xC0 or size < 2 or len(payload) < size + 3:
            return
        command = payload[3:3 + size]
        if node.receive(command):
            if not flags & 0x0C:
                self._deliver(number, command[:2], command)
            self.changed()
        elif node.secure:
            self.changed()

    def _deliver(self, number, code, result):
        if self.response:
            expected, prefix, future = self.response
            if (number in (None, expected) and code == prefix and not future.done()):
                future.set_result(result)

    async def _send(self, node, command):
        token = self._next()
        future = asyncio.get_running_loop().create_future()
        self.callback = token, future
        try:
            data = bytes([node.number, len(command)]) + command + b"\x25"
            if self.bridge:
                # The controller itself is the only permitted source. The four
                # route bytes are reserved and must not carry a fixed route.
                data = self.identity[4:] + data + bytes(4)
            fn = BRIDGE_SEND if self.bridge else SEND
            _expect(await self.link.call(fn, data + bytes([token])) == b"\x01", "busy")
            status = await asyncio.wait_for(future, 5)
            _expect(status == 0, "offline")
        finally:
            self.callback = None

    async def _read(self, node, cc=None):
        future = asyncio.get_running_loop().create_future()
        self.response = node.number, GETS[cc][1] if cc else b"", future
        try:
            if cc is None:
                _expect(await self.link.call(REQUEST, bytes([node.number])) == b"\x01", "busy")
            else:
                _expect(node.admits(cc), "unsupported")
                await self._send(node, GETS[cc][0])
            reply = await asyncio.wait_for(future, 4)
            _expect(reply is not None, "offline")
            if cc is None:
                node.nif(reply)
                self.changed()
        finally:
            self.response = None

    async def _refresh(self, node):
        if node.secure:
            raise Refusal("unsupported")
        await self._read(node)
        if node.secure:
            raise Refusal("unsupported")
        supported = [cc for cc in GETS if node.admits(cc)]
        seen = False
        for cc in supported:
            if self.stopping.is_set():
                return
            try:
                await self._read(node, cc)
                seen = True
            except (TimeoutError, Refusal):
                if not self.ready or node.secure:
                    raise
        if supported and not seen:
            raise Refusal("offline")

    async def _write(self, node, control, value):
        _expect(not node.secure and node.row()["online"], "offline")
        _expect(type(value) is int and control in ("power", "brightness"), "invalid")
        _expect(control in node.values, "unsupported")
        if control == "power":
            _expect(value in (0, 1), "invalid")
            cc = BINARY if BINARY in node.classes else LEVEL
            raw = 255 if value else 0
        else:
            _expect(0 <= value <= 100, "invalid")
            cc = LEVEL
            raw = round(value * 99 / 100)
        _expect(node.admits(cc), "unsupported")
        # Confirm the NIF again before acting on a cached node number.
        previous = node.generic, node.specific, node.classes
        try:
            await self._read(node)
            _expect((node.generic, node.specific, node.classes) == previous and
                    node.admits(cc), "denied")
            await self._send(node, bytes((cc, 1, raw)))
            await self._read(node, cc)
            expected = round(raw * 100 / 99) if control == "brightness" else value
            _expect(node.values.get(control) == expected and not node.secure, "failed")
        except (asyncio.CancelledError, TimeoutError, Refusal) as exc:
            if not isinstance(exc, Refusal) or str(exc) != "failed":
                node.missed = True
                self.changed()
            raise

    async def _watch(self):
        while self.ready:
            await asyncio.sleep(45)
            if self.lock.locked() or self.mode:
                continue
            try:
                async with self.lock:
                    await self._check()
            except Exception:
                self.link.connection_lost(None)
                return

    def status(self):
        return dict(devices=[n.row() for n in self.nodes.values()] if self.ready else [],
                    info=self.info, mode=self.mode, result=self.result,
                    can_include=self.primary and ADD in self.supported,
                    can_exclude=self.primary and REMOVE in self.supported,
                    seconds=max(0, math.ceil(self.deadline - time.monotonic())))

    def _begin(self, op):
        self.result, self.mode = "", op
        self.stopping.clear()
        self.deadline = time.monotonic() + (120 if op == "scan" else WINDOW)
        self.job = asyncio.create_task(self._run(op))
        self.changed()

    async def command(self, req):
        _expect(self.ready and not self.closing, "offline")
        op = req.get("action")
        if op == "cancel":
            await self._stop_job()
            return
        _expect(not self.mode and not self.lock.locked(), "busy")
        async with self.lock:
            try:
                await self._check()
                if op in ("scan", "include", "exclude"):
                    await self._inventory()
                    if op != "scan":
                        _expect(self.primary and MODE[op] in self.supported, "unsupported")
                    self._begin(op)
                    return
                _expect(op in ("set", "read"), "invalid")
                item = next((n for n in self.nodes.values() if n.uid == req.get("id")), None)
                _expect(item is not None, "offline")
                if op == "set":
                    await self._write(item, req.get("control"), req.get("value"))
                else:
                    await self._refresh(item)
            except TimeoutError:
                raise Refusal("timeout") from None

    async def _scan(self):
        for node in self.nodes.values():
            _expect(self.ready, "offline")
            if self.stopping.is_set():
                return "cancelled"
            if time.monotonic() >= self.deadline:
                return "timeout"
            try:
                await self._refresh(node)
            except (Refusal, TimeoutError):
                if not self.ready:
                    raise
                node.missed = True
            self.changed()
        return "cancelled" if self.stopping.is_set() else "done"

    async def _pair(self, fn):
        token = self._next()
        queue = asyncio.Queue(maxsize=12)
        tokens = {token}
        self.progress = fn, tokens, queue
        target, completion = None, None
        try:
            await self.link.call(fn, bytes([0xC1, token]), reply=False)
            while time.monotonic() < self.deadline:
                if self.stopping.is_set():
                    return "cancelled"
                try:
                    event = await asyncio.wait_for(queue.get(), 0.25)
                except TimeoutError:
                    continue
                if completion is not None and event[0] != completion:
                    continue
                stage = event[1]
                if stage in (1, 2):
                    continue
                if stage == 3 and len(event) >= 3:
                    target = event[2]
                    if fn == ADD:
                        nif = parse_nif(event[2:])
                        _expect(nif and target not in self.nodes and 1 <= target <= 232, "failed")
                        if nif[2] & SECURE:
                            return "secure"
                    continue
                if stage == 5 and fn == ADD and target is not None and completion is None:
                    completion = self._next()
                    tokens.add(completion)
                    await self.link.call(fn, bytes([5, completion]), reply=False)
                    continue
                if stage == 6 and target is not None:
                    if fn == ADD:
                        _expect(completion and len(event) >= 3 and event[2] == target, "failed")
                    break
                return "failed"
            else:
                return "timeout"
        finally:
            self.progress = None
            # Never leave an open window after cancellation, timeout or failure.
            try:
                await self.link.call(fn, b"\x05\x00", reply=False)
            except Refusal:
                self.link.connection_lost(None)
                raise
            await self._check()
            await self._inventory(renewed=target if fn == ADD else None)
        if fn == REMOVE:
            return "excluded" if target not in self.nodes else "failed"
        _expect(target in self.nodes, "failed")
        try:
            await self._refresh(self.nodes[target])
        except (Refusal, TimeoutError):
            pass  # Radio membership is known; a sleeping node may not interview yet.
        return "secure" if self.nodes[target].secure else "included"

    async def _run(self, op):
        async with self.lock:
            try:
                if self.stopping.is_set():
                    self.result = "cancelled"
                elif op == "scan":
                    self.result = await self._scan()
                    if self.result == "done" and self._resumable() and self.resume != self.region:
                        self._save_registry(self.saved, self.region)
                    elif self.result == "cancelled" and self.resume:
                        self._save_registry(self.saved, None)
                else:
                    self.result = await self._pair(MODE[op])
            except Exception:
                self.result = "failed"
            finally:
                self.mode, self.deadline = "", 0
                self.stopping.clear()
                self.changed()

    async def _stop_job(self):
        if self.job and not self.job.done():
            self.stopping.set()
            try:
                await asyncio.wait_for(asyncio.shield(self.job), 7)
            except TimeoutError:
                self.job.cancel()
                await asyncio.gather(self.job, return_exceptions=True)
                self.link.connection_lost(None)
                raise Refusal("connection")

    async def close(self):
        try:
            with contextlib.suppress(Refusal):
                await self._stop_job()
        finally:
            self.closing = True
            self.ready = False
            if self.heartbeat:
                self.heartbeat.cancel()
                await asyncio.gather(self.heartbeat, return_exceptions=True)
            self.link.close()
