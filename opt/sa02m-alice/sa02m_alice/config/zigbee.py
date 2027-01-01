"""Shared local radio boundary for the picker, device registry and Rules.

MQTT state alone is not trusted. The radio service atomically publishes its
own snapshot before each report, including an independent per-attribute time.
"""

from functools import lru_cache
import json
import math
import os
import re
import stat
import time


HEARTBEAT = "/devices/zb_coordinator/meta/error"
COMMAND_ROOT = "/sa02m-radio/"
MAX_SIZE = 2 * 1024 * 1024
MAX_AGE = 90
ID = re.compile(r"(?:zb|zw|ble|mt)_[0-9a-f]{16}_([1-9][0-9]{0,2})")
# Names from the radio service are never used as topic fragments or HTML.
# tag: UI kind, reading instance, native unit, target unit
CHANNELS = {
    "power": ("switch", "on", "", ""),
    "brightness": ("wb_brightness", "brightness", "%", "unit.percent"),
    "contact": ("open", "open", "", ""),
    "occupancy": ("motion", "motion", "", ""),
    "leak": ("water_leak", "water_leak", "", ""),
    "smoke": ("smoke", "smoke", "", ""),
    "temperature": ("temperature", "temperature", "°C", "unit.temperature.celsius"),
    "humidity": ("humidity", "humidity", "%", "unit.percent"),
    "pressure": ("pressure", "pressure", "kPa", "unit.pressure.mmhg"),
    "illuminance": ("illumination", "illumination", "lx", "unit.illumination.lux"),
    "voltage": ("voltage", "voltage", "V", "unit.volt"),
    "electrical_power": ("power", "power", "W", "unit.watt"),
    "energy": ("electricity_meter", "electricity_meter", "kWh", "unit.kilowatt_hour"),
    "battery": ("battery_level", "battery_level", "%", "unit.percent"),
}
WRITABLE = frozenset(("power", "brightness"))
# Matter On/Off Light, Dimmable Light, Color Temperature and Extended Color Light.
# An outlet can report instantaneous power without granting actuator control.
MATTER_LIGHTS = frozenset((0x0100, 0x0101, 0x010C, 0x010D))


def device_id(mid):
    match = ID.fullmatch(mid or "") if isinstance(mid, str) else None
    return bool(match and int(match[1]) <= 240)


def writable(mid, tag):
    return not mid.startswith("ble_") and tag in WRITABLE


def split(topic):
    if isinstance(topic, str) and topic.startswith(("/devices/zb_", "/devices/zw_", "/devices/ble_", "/devices/mt_")):
        mid, _, tag = topic[9:].partition("/controls/")
        if device_id(mid):
            return mid, tag
    return "", ""


def bound(device):
    return any(split(item.get("mqtt"))[0] for key in ("capabilities", "properties")
               for item in device.get(key, []) or () if isinstance(item, dict))


def _unique(fields):
    value = dict(fields)
    if len(value) != len(fields):
        raise ValueError("duplicate field")
    return value


@lru_cache(maxsize=1)
def _read(path, identity):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    with os.fdopen(os.open(path, flags), "rb") as stream:
        info = os.fstat(stream.fileno())
        if identity != _identity(info) or not stat.S_ISREG(info.st_mode):
            return {}
        raw = stream.read(MAX_SIZE + 1)
    if len(raw) > MAX_SIZE:
        return {}
    doc = json.loads(raw.decode(), object_pairs_hook=_unique)
    if not isinstance(doc, dict) or type(doc.get("version")) is not int or doc["version"] != 1:
        return {}
    rows = doc.get("devices")
    if not isinstance(rows, list) or len(rows) > 672:
        return {}
    result = {}
    for row in rows:
        if not isinstance(row, dict) or not device_id(row.get("id")):
            continue
        mid = row["id"]
        if mid in result:
            return {}
        controls = row.get("controls")
        if type(row.get("online")) is not bool or not isinstance(controls, list):
            continue
        if not all(isinstance(tag, str) for tag in controls):
            continue
        if mid.startswith("ble_"):
            if row.get("saved", True) is not True:
                continue
            row = dict(row, controls=[tag for tag in controls if tag not in WRITABLE])
        if mid.startswith("mt_") and "device_type" in row:
            kind = row["device_type"]
            trusted = type(kind) is int and kind in MATTER_LIGHTS and "power" in controls
            controls = [tag for tag in controls if tag not in WRITABLE or
                        (trusted and (tag == "power" or kind != 0x0100))]
            row = dict(row, controls=controls)
        if mid.startswith("zw_") and row.get("secure", False) is not False:
            continue
        result[mid] = row
    return result


def _identity(info):
    return info.st_dev, info.st_ino, info.st_mtime_ns, info.st_ctime_ns, info.st_size


def inventory():
    path = os.environ.get("SA02M_RADIO_HOME") or "/run/sa02m-radio/home.json"
    try:
        info = os.stat(path, follow_symlinks=False)
        if (not stat.S_ISREG(info.st_mode) or info.st_size > MAX_SIZE or
                not -1 <= time.time() - info.st_mtime <= MAX_AGE):
            return {}
        return _read(path, _identity(info))
    except (OSError, ValueError, RecursionError):
        return {}


def _label(value):
    if not isinstance(value, str):
        return ""
    return " ".join("".join(c if c.isprintable() else " " for c in value).split())[:64]


def entries(reserved):
    from .inventory import _channel, _empty_groups
    for mid, row in inventory().items():
        if mid in reserved:
            continue
        groups = _empty_groups()
        for tag, (kind, _, units, _) in CHANNELS.items():
            if tag not in row["controls"]:
                continue
            command = writable(mid, tag)
            ch = _channel(tag, mid, tag, "rw" if command else "r")
            ch.update(zigbee_kind=kind, command_supported=command, units=units)
            groups["other"].append(ch)
        if groups["other"]:
            protocol, title = {"zb": ("zigbee", "Zigbee"), "zw": ("zwave", "Z-Wave"),
                               "ble": ("ble", "Bluetooth LE"), "mt": ("matter", "Matter")}[mid.split("_")[0]]
            yield dict(id=mid, name=_label(row.get("name")) or mid, type=protocol, port=title,
                       model=_label(row.get("model")), model_ru="", model_source="", yaml_model="",
                       address=None, channels=groups, online=row["online"])


def valid_binding(item):
    """The selected radio channel fixes its normalized unit and action domain."""
    mid, tag = split(item.get("mqtt"))
    if not mid:
        return True
    if mid.startswith("ble_") and tag in WRITABLE:
        return False
    if tag not in CHANNELS or tag not in inventory().get(mid, {}).get("controls", ()):
        return False
    _, instance, _, unit = CHANNELS[tag]
    params = item.get("parameters")
    if not isinstance(params, dict) or params.get("instance") != instance:
        return False
    if any(k in item for k in ("range_scale", "mode_map", "carel_family", "wb_binding")):
        return False
    typ = item.get("type")
    if tag == "power":
        return typ == "devices.capabilities.on_off"
    if tag == "brightness":
        return (typ == "devices.capabilities.range" and params.get("unit") == unit
                and params.get("range") == dict(min=0, max=100, precision=1))
    if not unit:
        return typ == "devices.properties.event"
    return (typ == "devices.properties.float" and params.get("unit") == unit
            and item.get("scale", 1) == (7.50062 if tag == "pressure" else 1))


def online(topic):
    mid, tag = split(topic)
    row = inventory().get(mid)
    return bool(row and row["online"] and (tag == "uptime_s" or
                (tag in CHANNELS and tag in row["controls"])))


def observed(topic, raw=None):
    """Accept only the matching numeric MQTT payload for a live radio endpoint."""
    mid, tag = split(topic)
    row = inventory().get(mid)
    if not row or not row["online"] or tag not in CHANNELS or tag not in row["controls"]:
        return None
    try:
        value = row["values"][tag]
        stamp = row["observed"][tag]
        if (type(stamp) not in (int, float) or not math.isfinite(stamp) or stamp <= 0
                or type(value) not in (int, float) or not math.isfinite(value)):
            return None
        if raw is not None:
            if (not isinstance(raw, str) or len(raw) > 40
                    or not re.fullmatch(r"-?[0-9]+(?:\.[0-9]+)?(?:[eE][+-]?[0-9]+)?", raw)
                    or json.loads(raw) != value):
                return None
        return stamp
    except (KeyError, TypeError, ValueError, OverflowError, RecursionError):
        return None


def command(topic):
    return COMMAND_ROOT + topic[9:] + "/on"


def valid_action(topic, value, relative=False):
    mid, tag = split(topic)
    if not writable(mid, tag):
        return False
    if tag == "power":
        return type(value) in (bool, int) and value in (0, 1) and relative is False
    return (tag == "brightness" and type(value) in (int, float) and type(relative) is bool
            and (-100 if relative else 0) <= value <= 100 and int(value) == value)
