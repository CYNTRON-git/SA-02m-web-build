"""Classic single-endpoint Z-Wave command classes in SA engineering units."""
from dataclasses import dataclass, field
import time

BINARY, LEVEL, SENSOR, METER = 0x25, 0x26, 0x31, 0x32
SECURITY, SECURITY_2, MANUFACTURER = 0x98, 0x9F, 0x72
BATTERY, NOTIFICATION = 0x80, 0x71
SECURE = frozenset((SECURITY, SECURITY_2))
GETS = {
    MANUFACTURER: (b"\x72\x04", b"\x72\x05"),
    BINARY: (b"\x25\x02", b"\x25\x03"),
    LEVEL: (b"\x26\x02", b"\x26\x03"),
    SENSOR: (b"\x31\x04", b"\x31\x05"),
    METER: (b"\x32\x01", b"\x32\x02"),
    BATTERY: (b"\x80\x02", b"\x80\x03"),
}
EVENTS = {
    (1, 1): ("smoke", 1), (1, 2): ("smoke", 1),
    (5, 1): ("leak", 1), (5, 2): ("leak", 1),
    (6, 0x16): ("contact", 1), (6, 0x17): ("contact", 0),
    (7, 7): ("occupancy", 1), (7, 8): ("occupancy", 1),
}
SENSORS = {
    (1, 0): ("temperature", 1), (3, 1): ("illuminance", 1),
    (4, 0): ("electrical_power", 1), (5, 0): ("humidity", 1),
    (8, 0): ("pressure", 1), (9, 0): ("pressure", 1),
    (15, 0): ("voltage", 1), (15, 1): ("voltage", 0.001),
}
METERS = {0: "energy", 2: "electrical_power", 4: "voltage"}


def decode(data):
    if len(data) < 3:
        return {}
    cc, report, raw = data[:3]
    if (cc, report) == (BINARY, 3) and raw in (0, 0xFF):
        return {"power": int(raw != 0)}
    if (cc, report) == (LEVEL, 3) and raw <= 99:
        return {"power": int(raw > 0), "brightness": round(raw * 100 / 99)}
    if (cc, report) == (BATTERY, 3) and (raw <= 100 or raw == 0xFF):
        # 0xff is a low-battery alarm, not a measured percentage.
        return {"battery": raw} if raw <= 100 else {}
    if (cc, report) == (NOTIFICATION, 5) and len(data) >= 9:
        kind, event, count = data[6], data[7], data[8] & 0x1F
        if len(data) < 9 + count:
            return {}
        if event == 0:
            # Only clear the alarm explicitly named by this idle report.
            previous = EVENTS.get((kind, data[9])) if count else None
            return {previous[0]: 0} if previous and kind != 6 else {}
        item = EVENTS.get((kind, event))
        return dict([item]) if item else {}
    if (cc, report) not in ((SENSOR, 5), (METER, 2)) or len(data) < 5:
        return {}
    size, scale, precision = data[3] & 7, data[3] >> 3 & 3, data[3] >> 5
    if size not in (1, 2, 4) or len(data) < 4 + size:
        return {}
    value = int.from_bytes(data[4:4 + size], "big", signed=True) / (10 ** precision)
    if cc == METER:
        scale += (raw >> 7) * 4
        if raw & 0x1F != 1 or (raw >> 5) & 3 not in (0, 1) or scale not in METERS:
            return {}
        return {METERS[scale]: value}
    if (raw, scale) == (1, 1):
        return {"temperature": round((value - 32) * 5 / 9, 3)}
    item = SENSORS.get((raw, scale))
    if not item or (item[0] == "humidity" and not 0 <= value <= 100):
        return {}
    return {item[0]: round(value * item[1], 7)}


def parse_nif(payload):
    """Node ID | size | basic | generic | specific | supported | mark | controlled."""
    if len(payload) < 5 or payload[1] < 3 or len(payload) < payload[1] + 2:
        return None
    classes = set()
    stream = iter(payload[5:2 + payload[1]])
    for cc in stream:
        if cc == 0xEF:
            break
        if cc >= 0xF1:
            if next(stream, None) is None:
                return None
        else:
            classes.add(cc)
    return payload[3], payload[4], classes


@dataclass
class Node:
    number: int
    uid: str
    generic: int = 0
    specific: int = 0
    manufacturer: str = ""
    model: str = ""
    classes: set = field(default_factory=set)
    secure: bool = False
    values: dict = field(default_factory=dict)
    observed: dict = field(default_factory=dict)
    seen: float = 0
    low: bool = False
    missed: bool = False

    def nif(self, parsed):
        previous = (self.generic, self.specific, self.classes)
        self.generic, self.specific, self.classes = parsed
        # A later incomplete NIF must not downgrade a security-capable node.
        self.secure |= bool(self.classes & SECURE)
        if previous != parsed or self.secure:
            self.values.clear()
            self.observed.clear()
        self.seen = time.time()
        self.missed = False

    def admits(self, cc):
        if self.secure or cc not in self.classes:
            return False
        if cc in (BINARY, LEVEL):
            # Both generic switch classes also cover actuators such as valves
            # and motors. Admit only power switches and tunable color lights.
            return self.generic in (0x10, 0x11) and self.specific in (1, 2)
        return True

    def receive(self, data):
        if data and data[0] in SECURE:
            self.secure = True
            self.values.clear()
            self.observed.clear()
        if len(data) < 3 or not self.admits(data[0]):
            return False
        if data[:2] == b"\x72\x05" and len(data) == 8:
            self.manufacturer = f"0x{data[2:4].hex().upper()}"
            self.model = f"{data[4:6].hex().upper()}:{data[6:8].hex().upper()}"
        elif data[:3] == b"\x80\x03\xff":
            self.low = True
            self.values.pop("battery", None)
            self.observed.pop("battery", None)
        else:
            values = decode(data)
            if not values:
                return False
            if "battery" in values:
                self.low = False
            self.values.update(values)
            self.observed.update(dict.fromkeys(values, time.time()))
        self.seen = time.time()
        self.missed = False
        return True

    def row(self):
        model = self.model or (f"0x{self.generic:02X}:0x{self.specific:02X}" if self.generic else "")
        return dict(id=self.uid, name=f"Z-Wave · {self.number}", node=self.number,
                    model=model, manufacturer=self.manufacturer, secure=self.secure,
                    controls=sorted(self.values), values=dict(self.values),
                    observed=dict(self.observed), last_seen=int(self.seen),
                    online=not self.secure and not self.missed and self.seen > 0 and
                    0 <= time.time() - self.seen < (86400 if BATTERY in self.classes else 1200),
                    battery_low=self.low)
