"""WB-DALI gears are paired live channels, never raw gateway registers."""

import re
import time


_TITLES = {"dali_da1_0": "DA1.0", "dali_da1_1": "DA1.1", "dali_da3_u": "DA3 (без адреса)"}
_TOPIC = re.compile(r"/devices/([^/]+)/controls/(dali_da[0-9]+_(?:[0-9]+|u))_(power|level)")
_RANGE = {"min": 0, "max": 100, "precision": 0.1}
_ON = "devices.capabilities.on_off"
_BRIGHTNESS = "devices.capabilities.range"


def _driver():
    # A saved document can be read before the first inventory request.
    from .wb_inventory import _bridge
    try:
        _bridge()
        import bridge_wb_dali
        return bridge_wb_dali
    except ImportError:
        return None


def reserved(topic):
    """Do not reinterpret retired gear controls as unguarded external MQTT."""
    return "/controls/dali_da" in str(topic or "")


def command_topic(topic):
    match = _TOPIC.fullmatch(topic[:-3]) if topic.endswith("/on") else None
    return bool(match and match[2] in _TITLES)


def publish_command(client, topic, payload):
    """Never let Paho keep a failed command for a later connection."""
    if not command_topic(topic) or not client.is_connected():
        raise ConnectionError("DALI MQTT command unavailable")
    info = client.publish(topic, payload, qos=0, retain=False)
    if getattr(info, "rc", None) != 0:
        raise ConnectionError("DALI MQTT publish refused")


def _observed(gear, values, errors, driver):
    power, level, code, timestamp = (gear + suffix for suffix in ("_power", "_level", "_code", "_observed_at"))
    if any(errors.get(tag, "") != "" for tag in (power, level, code, timestamp)):
        return False
    stamp, raw = values.get(timestamp), values.get(code)
    return (isinstance(stamp, str) and re.fullmatch(r"[0-9]{1,12}(?:[.][0-9]+)?", stamp)
            and -1 <= time.time() - float(stamp) <= driver.MAX_AGE
            and isinstance(raw, str) and re.fullmatch(r"0|[1-9][0-9]{0,2}", raw) and int(raw) <= 254
            and values.get(level) == driver.level_percent(int(raw))
            and values.get(power) == ("0" if raw == "0" else "1"))


def active(values, errors):
    """The normal template poll also updates observed_at while a gear is offline."""
    driver = _driver()
    if not driver:
        return ()
    return tuple(gear for gear in driver.GEARS if gear in _TITLES
                 and _observed(gear, values, errors, driver))


def project(entry, dev, values, errors, pattern):
    from .inventory import _channel
    driver = _driver()
    if not pattern or not driver or not driver.configured(dev):
        return False
    for gear in active(values, errors):
        power, level = gear + "_power", gear + "_level"
        if not (pattern.fullmatch(power) and pattern.fullmatch(level)):
            continue
        stamp = dict(serial=dev["wb_serial"], template=entry["template"], gear=gear)
        for tag, group, suffix in ((power, "do", "Питание"), (level, "ao", "Яркость")):
            item = _channel(tag, entry["id"], _TITLES[gear] + " · " + suffix, "rw")
            item.update(command_supported=True, web_write=True, readonly=False,
                        wb_binding=dict(stamp), value=values[tag], observed_at=float(values[gear + "_observed_at"]))
            if tag == level:
                item.update(type="range", units="%", scale=_RANGE["precision"], **_RANGE)
            else:
                item.update(type="switch", units="", scale=1)
            entry["channels"][group].append(item)
        entry["wb_dali_gears"] = True
    return bool(entry.get("wb_dali_gears"))


def _marked(item):
    stamp = item.get("wb_binding")
    return reserved(item.get("mqtt")) or (isinstance(stamp, dict) and "gear" in stamp)


def valid_capability(cap, suffix):
    if any(cap.get(key, True) is not True for key in ("retrievable", "reportable", "writable")):
        return False
    if (cap.get("cloud_only") or cap.get("inverted")
            or any(key in cap for key in ("scale", "range_scale", "mode_map", "carel_family"))):
        return False
    params = cap.get("parameters", {})
    if not isinstance(params, dict):
        return False
    if suffix == "power":
        return cap.get("type") == _ON and params in ({}, {"instance": "on"})
    bounds = params.get("range")
    return (suffix == "level" and cap.get("type") == _BRIGHTNESS and params.get("instance") == "brightness"
            and params.get("unit", "unit.percent") == "unit.percent"
            and set(params) <= {"instance", "unit", "range"}
            and bounds == _RANGE and all(type(v) in (int, float) for v in bounds.values()))


def device_error(device):
    """Validate a complete light, including persisted rows read outside the save API."""
    caps = device.get("capabilities") or []
    props = device.get("properties") or []
    if not any(_marked(c) for group in (caps, props) if isinstance(group, list)
               for c in group if isinstance(c, dict)):
        return None
    error = "WB DALI requires one light with matching power and brightness"
    if (device.get("type") != "devices.types.light" or props or not isinstance(caps, list)
            or len(caps) != 2 or not all(isinstance(c, dict) for c in caps)):
        return error
    driver = _driver()
    if not driver:
        return error
    sources = set()
    for cap in caps:
        topic = _TOPIC.fullmatch(str(cap.get("mqtt") or ""))
        stamp = cap.get("wb_binding")
        if not topic or not isinstance(stamp, dict) or type(stamp.get("serial")) is not int:
            return error
        mid, gear, suffix = topic.groups()
        if (gear not in driver.GEARS or stamp != dict(template="wb-dali", gear=gear, serial=driver.SERIAL)
                or not valid_capability(cap, suffix)):
            return error
        sources.add((mid, gear, stamp["serial"]))
    if len(sources) != 1 or caps[0]["mqtt"] == caps[1]["mqtt"]:
        return error
    return None


def gear_of(device):
    if device_error(device):
        return None
    for cap in device.get("capabilities") or ():
        if isinstance(cap, dict) and _marked(cap):
            return cap["wb_binding"]["gear"]
    return None


def duplicate(devices, candidate):
    gear = gear_of(candidate)
    if not gear:
        return False
    topics = {c["mqtt"] for c in candidate["capabilities"]}
    serial = candidate["capabilities"][0]["wb_binding"]["serial"]
    for other in devices:
        if not isinstance(other, dict) or other.get("id") == candidate["id"]:
            continue
        for group in ("capabilities", "properties"):
            for cap in other.get(group) or ():
                if isinstance(cap, dict):
                    stamp = cap.get("wb_binding")
                    if str(cap.get("mqtt")) in topics or (isinstance(stamp, dict)
                            and stamp.get("serial") == serial and stamp.get("gear") == gear):
                        return True
    return False


def valid_level(value):
    return type(value) in (int, float) and 0 <= value <= 100 and (value * 10) % 1 == 0


def expected_level(payload):
    """Compare a receipt against the actual DALI arc step, with no tolerance band."""
    driver = _driver()
    return float(driver.level_percent(driver.level_code(payload)))
