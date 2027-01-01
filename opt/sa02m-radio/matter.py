"""Local Home projection for an explicitly admitted OHF Matter Server fabric."""
import asyncio
import hashlib
import math
import time

from matter_link import Link, configuration, profile, require
from network import Refusal

# Only luminaires, never a random endpoint exposing OnOff (locks, actuators, plugs).
LIGHTS = {0x0100, 0x0101, 0x010C, 0x010D}
DIMMERS = LIGHTS - {0x0100}
SENSORS = {"1026/0": "temperature", "1029/0": "humidity", "1027/0": "pressure",
           "1024/0": "illuminance", "1030/0": "occupancy", "47/12": "battery",
           "144/4": "voltage", "144/8": "electrical_power", "145/1": "energy"}
WRITES = {"6/0": "power", "8/0": "brightness"}
FRESH_FOR = 240


def label(value):
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:64] if type(value) is str else ""


def engineering(tag, value):
    if tag == "power" and type(value) is bool:
        return int(value)
    if tag == "contact" and type(value) is bool:
        # Matter Contact Sensor BooleanState TRUE denotes contact closed.
        return int(not value)
    if tag == "leak" and type(value) is bool:
        return int(value)
    if tag == "energy":
        # OHF schemas 14/15 expose TLV field IDs, not JS property names.
        # Only EnergyMeasurement.energy from CumulativeEnergyImported is kWh.
        raw = value.get("0") if type(value) is dict else None
        return raw / 1_000_000 if type(raw) is int and 0 <= raw <= 2**62 else None
    if type(value) is not int:
        return None
    if tag == "smoke" and value in (0, 1, 2):
        return int(value != 0)
    if tag in ("voltage", "electrical_power") and -(2**62) <= value <= 2**62:
        return value / 1000
    if tag == "brightness" and 0 <= value <= 254:
        return round(value * 100 / 254)
    if tag == "battery" and 0 <= value <= 200:
        return value / 2
    if tag == "temperature" and -27315 <= value <= 32767:
        return value / 100
    if tag == "humidity" and 0 <= value <= 10000:
        return value / 100
    if tag == "pressure" and -32768 < value <= 32767:
        return value / 10
    if tag == "illuminance" and 0 <= value < 65535:
        return round(10 ** ((value - 1) / 10000), 2) if value else 0
    if tag == "occupancy" and value in (0, 1):
        return value
    return None


def device_type(items):
    if not isinstance(items, list) or not items or not isinstance(items[0], dict):
        return None
    value = items[0].get("0")
    return value if type(value) is int else None


class Point:
    def __init__(self, fabric, node, ep, rule, attrs):
        stamp, write = rule
        self.node, self.ep = node, ep
        signature = f"{fabric}/{node}/{ep}/{stamp}".encode()
        self.id = "mt_" + hashlib.sha256(signature).hexdigest()[:16] + "_1"
        self.vendor = label(attrs.get("0/40/1"))
        self.model = label(attrs.get("0/40/3"))
        self.name = label(attrs.get(f"{ep}/57/5") or attrs.get("0/40/5"))
        self.descriptor = f"{ep}/29/0"
        self.kind = device_type(attrs.get(self.descriptor))
        templates = dict(SENSORS)
        if self.kind == 0x0015:
            templates["69/0"] = "contact"
        elif self.kind == 0x0043:
            templates["69/0"] = "leak"
        elif self.kind == 0x0076:
            # SmokeState only. COState and ExpressedState are different alarms.
            templates["92/1"] = "smoke"
        if write and self.kind in LIGHTS and f"{ep}/6/0" in attrs:
            templates["6/0"] = "power"
            if self.kind in DIMMERS:
                templates["8/0"] = "brightness"
        self.paths = {f"{ep}/{path}": tag for path, tag in templates.items() if f"{ep}/{path}" in attrs}
        self.available = False
        self.writing = False
        self.next_read = 0.0
        self.retry = 5
        self.values = {}
        self.observed = {}
        self.ticks = {}

    def _measure(self, tag, value):
        if value is None:
            self.values.pop(tag, None)
            self.observed.pop(tag, None)
            self.ticks.pop(tag, None)
            return
        self.values[tag] = value
        self.observed[tag] = time.time()
        self.ticks[tag] = time.monotonic()

    def observe(self, path, raw):
        tag = self.paths[path]
        value = engineering(tag, raw)
        if tag == "brightness":
            power = self.values.get("power")
            if power is None or time.monotonic()-self.ticks["power"] >= FRESH_FOR:
                self._measure(tag, None)
                self.next_read = 0
            else:
                self._measure(tag, 0 if power == 0 else value)
        else:
            previous = self.values.get(tag)
            self._measure(tag, value)
            # CurrentLevel is the remembered level even while the light is off.
            if tag == "power" and "brightness" in self.paths.values():
                if value == 0:
                    self._measure("brightness", 0)
                elif previous != value:
                    self._measure("brightness", None)
                    self.next_read = 0

    def expire(self):
        self.values.clear()
        self.observed.clear()
        self.ticks.clear()

    def row(self):
        now = time.monotonic()
        fresh = [tag for tag, stamp in self.ticks.items() if now - stamp < FRESH_FOR]
        return dict(id=self.id, model=self.model, manufacturer=self.vendor, node=str(self.node),
                    device_type=self.kind,
                    endpoint=self.ep, name=self.name or self.model or f"Matter · {self.ep}",
                    online=self.available and bool(fresh),
                    controls=list(self.paths.values()), values={k:self.values[k] for k in fresh},
                    observed={k:self.observed[k] for k in fresh},
                    last_seen=int(max(self.observed.values(), default=0)))


class Driver:
    def __init__(self, changed, lost):
        self.changed, self.lost = changed, lost
        self.link = Link(self._event, self._lost)
        self.lock = asyncio.Lock()
        self.points = {}
        self.failed = self.closed = False
        self.poller = self.scan = None
        self.deadline = self.discovered_at = 0
        self.discovered = []
        self.result = ""

    async def open(self, adapter, directory):
        require(adapter == profile() and adapter and not adapter.get("issue"), "identity")
        self.adapter = adapter
        self.fabric, self.rules, self.digest = configuration()
        try:
            await self.link.open(self.fabric)
            self._replace(await self.link.call("start_listening"))
            self.poller = asyncio.create_task(self._poll())
            self.changed()
        except BaseException:
            await self.close()
            raise

    def _valid(self):
        require(not self.failed and not self.closed, "offline")
        try:
            require(configuration()[2] == self.digest, "identity")
        except (OSError, Refusal, ValueError, RecursionError):
            self._lost()
            raise Refusal("identity") from None

    def _lost(self):
        if self.closed or self.failed:
            return
        self.failed = True
        for point in self.points.values():
            point.expire()
            point.available = False
        self.lost()

    def _remove(self, node):
        self.points = {k:p for k,p in self.points.items() if p.node != node}

    def _admit(self, data):
        require(isinstance(data, dict))
        number = data.get("node_id")
        require(type(number) is int)
        attrs = data.get("attributes", {})
        require(type(attrs) is dict)
        retained = {}
        for (n, ep), rule in self.rules.items():
            if number != n or data.get("date_commissioned") != rule[0] or data.get("is_bridge") is not False:
                continue
            p = Point(self.fabric, n, ep, rule, attrs)
            if not p.paths:
                continue
            previous = self.points.get(p.id)
            # Never let the reply of a pre-disconnect read revive this endpoint.
            if previous and previous.available and previous.kind == p.kind and previous.paths == p.paths:
                previous.model, previous.vendor, previous.name = p.model, p.vendor, p.name
                p = previous
            p.available = data.get("available") is True
            if not p.available:
                p.expire()
                p.next_read = 0
            retained[p.id] = p
        self._remove(number)
        self.points.update(retained)

    def _replace(self, nodes):
        require(isinstance(nodes, list))
        found = set()
        for data in nodes:
            self._admit(data)
            number = data["node_id"]
            require(number not in found)
            found.add(number)
        self.points = {k:p for k,p in self.points.items() if p.node in found}

    def _event(self, kind, data):
        if self.closed or self.failed:
            return
        if kind in ("node_added", "node_updated"):
            self._admit(data)
        elif kind == "node_removed":
            require(type(data) is int)
            self._remove(data)
        elif kind == "attribute_updated":
            require(isinstance(data,list) and len(data)==3)
            number, path, value = data
            require(type(number) is int and type(path) is str)
            for p in self.points.values():
                if p.node != number or not p.available:
                    continue
                if path == p.descriptor and device_type(value) != p.kind:
                    p.expire()
                    p.available = False
                elif path in p.paths and not p.writing:
                    p.observe(path, value)
        elif kind == "server_shutdown":
            self._lost()
        else:
            return
        self.changed()

    async def _live_read(self, p, paths):
        self._valid()
        require(p.available and self.points.get(p.id) is p, "offline")
        result = await self.link.call("read", {"node_id":p.node, "attribute_paths":paths,
                                              "fabric_filtered":True}, timeout=4)
        self._valid()
        require(p.available and self.points.get(p.id) is p, "offline")
        require(isinstance(result, dict) and isinstance(result.get("attributes"),dict), "failed")
        return result["attributes"]

    async def _refresh(self, p):
        try:
            attrs = await self._live_read(p, list(p.paths))
            for path in p.paths:
                p.observe(path, attrs.get(path))
            require(p.values, "failed")
            p.retry = 5
            p.next_read = time.monotonic() + 90
        except BaseException:
            p.expire()
            p.next_read = time.monotonic() + p.retry
            p.retry = min(90, p.retry * 2)
            raise
        finally:
            self.changed()

    async def _write(self, p, tag, value):
        require(tag in ("power", "brightness") and tag in p.paths.values(), "denied")
        require(type(value) is int and 0 <= value <= (1 if tag == "power" else 100), "invalid")
        row = p.row()
        # OnOff must be fresh. CurrentLevel is nullable on first power-up:
        # an absolute target is admissible, but only its readback confirms it.
        require(row["online"] and "power" in row["values"], "offline")
        # A remove/recommission event can be delayed. Check the controller's
        # commissioning identity separately from a fresh device descriptor.
        meta = await self.link.call("get_node", {"node_id": p.node}, timeout=2)
        if (type(meta) is not dict or type(meta.get("node_id")) is not int
                or meta["node_id"] != p.node or meta.get("is_bridge") is not False
                or meta.get("available") is not True
                or meta.get("date_commissioned") != self.rules[p.node, p.ep][0]):
            self._remove(p.node)
            self.changed()
            raise Refusal("identity")
        before = await self._live_read(p, [p.descriptor, f"{p.ep}/6/0"])
        if (device_type(before.get(p.descriptor)) != p.kind or
                type(before.get(f"{p.ep}/6/0")) is not bool):
            p.available = False
            p.expire()
            self.changed()
            raise Refusal("mismatch")
        self._valid()
        onoff = tag == "power" or value == 0
        cmd = "On" if value else "Off"
        args = dict(node_id=p.node, endpoint_id=p.ep, cluster_id=6 if onoff else 8,
                    command_name=cmd if onoff else "MoveToLevelWithOnOff",
                    payload={} if onoff else {"level": round(value * 254 / 100), "transitionTime": 0,
                                              "optionsMask": 0, "optionsOverride": 0})
        p.writing = True
        try:
            await self.link.call("device_command", args, timeout=5)
            await self._refresh(p)
            actual = "power" if onoff else tag
            require(p.values.get(actual) == value and (onoff or p.values.get("power")==1), "failed")
        except BaseException:
            p.expire()
            self.changed()
            raise
        finally:
            p.writing = False

    async def _poll(self):
        try:
            while True:
                self._valid()
                for p in tuple(self.points.values()):
                    if p.available and p.next_read <= time.monotonic() and not self.lock.locked():
                        async with self.lock:
                            try:
                                await self._refresh(p)
                            except Refusal:
                                pass
                        await asyncio.sleep(.1)
                await asyncio.sleep(1)
        except Exception:
            self._lost()

    async def _discover(self):
        self.deadline = time.monotonic() + 30
        self.changed()
        try:
            rows = await self.link.call("discover", timeout=30)
            require(type(rows) is list, "failed")
            self.discovered = [dict(name=label(row.get("device_name")) or "Matter",
                               manufacturer=str(row["vendor_id"]) if type(row.get("vendor_id")) is int else "",
                               model=str(row["product_id"]) if type(row.get("product_id")) is int else "")
                               for row in rows[:32] if type(row) is dict]
            self.discovered_at = time.monotonic()
            self.result = "done"
        except Exception:
            self.result = "failed"
        finally:
            self.deadline = 0
            self.changed()

    def status(self):
        now = time.monotonic()
        found = self.discovered if now - self.discovered_at < 60 else []
        return dict(info=f"Matter · API {self.link.schema} · {len(self.points)}",
                    configured_endpoints=len(self.rules), active_endpoints=len(self.points),
                    seconds=max(0,math.ceil(self.deadline-now)), mode="scan" if self.deadline else "",
                    devices=[p.row() for p in self.points.values()], discovered=found, result=self.result)

    async def command(self, req):
        self._valid()
        op = req.get("action")
        if op == "scan":
            require(not self.scan or self.scan.done(), "busy")
            self.discovered, self.result = [], ""
            self.scan = asyncio.create_task(self._discover())
            return
        if op == "cancel":
            if self.scan:
                self.scan.cancel()
                await asyncio.gather(self.scan, return_exceptions=True)
            self.result = "cancelled"
            self.deadline = 0
            self.changed()
            return
        require(not self.lock.locked(), "busy")
        async with self.lock:
            if op == "refresh":
                self._replace(await self.link.call("get_nodes"))
                for p in self.points.values():
                    p.next_read = 0
                self.changed()
                return
            p = self.points.get(req.get("id"))
            require(p is not None, "offline")
            if op == "read":
                await self._refresh(p)
            elif op == "set":
                await self._write(p, req.get("control"), req.get("value"))
            else:
                raise Refusal("unsupported")

    async def close(self):
        self.closed = True
        tasks = [t for t in (self.poller, self.scan) if t]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await self.link.close()
