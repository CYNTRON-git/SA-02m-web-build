"""Projection of secure, root-endpoint Z-Wave JS values into the SA Home schema."""
from dataclasses import dataclass, field
import hashlib
import math
import re
import time

from network import Refusal
from zwave_cc import BATTERY, BINARY, LEVEL, SENSOR, SENSORS

CLASSES = {1: "S2 Authenticated", 2: "S2 Access Control"}
DSK = re.compile(r"[0-9]{5}(?:-[0-9]{5}){7}")
LIGHTS = {BINARY: 16, LEVEL: 17}
# CC 0x31 scale is a unit index, unlike Meter CC's decimal scale factor.
UNITS = {(1, 0): "°C", (1, 1): "°F", (3, 1): "Lux", (4, 0): "W",
         (5, 0): "%", (8, 0): "kPa", (9, 0): "kPa", (15, 0): "V", (15, 1): "mV"}


def integer(value, low, high):
    return type(value) is int and low <= value <= high


def identity(usb_id, home, node):
    # The server supplies the public device fingerprint in schema 53. Keep
    # neither the fingerprint nor a serialized node object in the inventory.
    public = node.get("dsk")
    valid = (type(public) is str and DSK.fullmatch(public) and
             all(int(part) < 65536 for part in public.split("-")) and
             any(int(part) for part in public.split("-")))
    fields = [node.get(key) for key in ("manufacturerId", "productType", "productId")]
    known = all(integer(n, 0, 65535) for n in fields)
    key = f"{usb_id}|{home}|{node['nodeId']}|{fields if known else '-'}|{public if valid else '-'}"
    uid = "zw_" + hashlib.sha256(key.encode()).hexdigest()[:16] + "_1"
    return uid, bool(known and valid)


@dataclass(frozen=True)
class Route:
    cc: int
    prop: str
    tag: str
    scale: tuple = ()

    def value_id(self, target=False):
        return {"commandClass": self.cc, "endpoint": 0,
                "property": "targetValue" if target else self.prop}

    def normalize(self, raw):
        if self.cc == BINARY and type(raw) is bool:
            return {"power": int(raw)}
        if self.cc == LEVEL and integer(raw, 0, 99):
            return {"power": int(raw > 0), "brightness": round(raw * 100 / 99)}
        if self.cc == BATTERY and integer(raw, 0, 100):
            return {"battery": raw}
        if (self.cc == SENSOR and type(raw) in (float, int) and abs(raw) < 1e10
                and math.isfinite(raw)):
            if self.scale == (1, 1):
                return {"temperature": round((raw - 32) * 5 / 9, 3)}
            name, multiplier = SENSORS[self.scale]
            if name != "humidity" or 0 <= raw <= 100:
                return {name: round(raw * multiplier, 7)}
        raise Refusal("failed")


@dataclass
class Node:
    number: int
    uid: str
    security: int
    ready: bool
    listening: bool
    routes: dict = field(default_factory=dict)
    values: dict = field(default_factory=dict)
    observed: dict = field(default_factory=dict)
    seen: float = 0

    def accept(self, route, raw):
        readings = route.normalize(raw)
        self.seen = time.time()
        self.values.update(readings)
        self.observed.update(dict.fromkeys(readings, self.seen))

    def row(self):
        allowed = bool(self.routes)
        online = self.ready and allowed and 0 <= time.time()-self.seen < (1200 if self.listening else 86400)
        security = CLASSES.get(self.security, "S2 required")
        return dict(id=self.uid, name=f"Z-Wave · {self.number}", model=security, node=self.number,
                    secure=not allowed, security=security, controls=sorted(self.values),
                    online=online, last_seen=int(self.seen), values=dict(self.values),
                    observed=dict(self.observed))


def _routes(node, supported):
    streams = {}
    for entry in node["values"]:
        cid, ep, prop = entry.get("commandClass"), entry.get("endpoint"), entry.get("property")
        meta = entry.get("metadata")
        if (not integer(cid, 0, 255) or cid not in supported or not integer(ep, 0, 0)
                or entry.get("propertyKey") is not None or type(prop) is not str
                or not isinstance(meta, dict) or meta.get("secret") or len(prop) > 80):
            continue
        streams.setdefault((cid, prop), []).append(meta)

    def single(cid, prop, flag):
        records = streams.get((cid, prop), ())
        return len(records) == 1 and records[0].get(flag) is True

    device = node.get("deviceClass") or {}
    generic = (device.get("generic") or {}).get("key")
    specific = (device.get("specific") or {}).get("key")
    for cid, kind in LIGHTS.items():
        if (integer(generic, kind, kind) and integer(specific, 1, 2)
                and single(cid, "currentValue", "readable") and single(cid, "targetValue", "writeable")):
            route = Route(cid, "currentValue", "power")
            yield "power", route
            if cid == LEVEL:
                yield "brightness", route
    if single(BATTERY, "level", "readable"):
        yield "battery", Route(BATTERY, "level", "battery")
    for (cid, prop), records in streams.items():
        if cid != SENSOR or not single(cid, prop, "readable"):
            continue
        meta = records[0]
        spec = meta.get("ccSpecific") or {}
        s = spec.get("sensorType"), spec.get("scale")
        if (all(integer(n, 0, 255) for n in s) and s in UNITS and
                (meta.get("unit") == UNITS[s] or s == (3, 1) and meta.get("unit") == "lx")):
            tag = "temperature" if s == (1, 1) else SENSORS[s][0]
            yield tag, Route(cid, prop, tag, s)


def describe(usb_id, home, node):
    if not isinstance(node, dict) or not integer(node.get("nodeId"), 1, 232):
        raise Refusal("mismatch")
    uid, known = identity(usb_id, home, node)
    security = node.get("highestSecurityClass")
    trusted = integer(security, 1, 2)
    result = Node(node["nodeId"], uid, security if trusted else -1,
                  integer(node.get("status"), 2, 2) or integer(node.get("status"), 4, 4),
                  node.get("isListening") is True)
    if (not known or not trusted or node.get("isSecure") is not True or node.get("ready") is not True
            or node.get("interviewStage") != "Complete" or not integer(node.get("protocol"), 0, 0)
            or not isinstance(node.get("values"), list) or node.get("isControllerNode")):
        return result
    roots = [ep for ep in node.get("endpoints", []) if integer(ep.get("index"), 0, 0)]
    if len(roots) != 1:
        return result
    secure, seen = set(), set()
    for cc in roots[0].get("commandClasses", []):
        code = cc.get("id")
        if not integer(code, 0, 65535) or code in seen:
            return result
        seen.add(code)
        if cc.get("isSecure") is True:
            secure.add(code)
    candidates = {}
    for tag, route in _routes(node, secure):
        candidates.setdefault(tag, []).append(route)
    result.routes = {tag: routes[0] for tag, routes in candidates.items() if len(routes) == 1}
    return result
