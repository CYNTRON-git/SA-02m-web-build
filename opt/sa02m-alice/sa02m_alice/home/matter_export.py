"""Private projection from the current Home catalogue, never from MQTT wildcards."""
from collections import Counter
import hashlib
from math import isfinite
from .contract import APIError, encoded, validate_command

ACTORS = {"devices.types.light": "light", "devices.types.socket": "outlet",
          "devices.types.switch": "outlet"}
PROPERTIES = {
    ("float", "temperature"): ("temperature", -273.15, 327.67),
    ("float", "humidity"): ("humidity", 0, 100),
    ("float", "illumination"): ("illuminance", 0, 3576000),
    ("event", "open"): ("contact", "closed", "opened"),
    ("event", "motion"): ("motion", "not_detected", "detected"),
    ("event", "water_leak"): ("leak", "dry", "leak"),
}
POWER = ("devices.capabilities.on_off", "on")
LEVEL = ("devices.capabilities.range", "brightness")


def name(raw):
    clean = "".join(c if c.isprintable() else " " for c in str(raw or ""))
    return clean.encode("utf-8", "ignore")[:32].decode("utf-8", "ignore").strip() or "SA-02m"


def items(entries, raw=False):
    result = {}
    for item in entries:
        typ = item.get("type")
        inst = (item.get("parameters") or {}).get("instance") if raw else item.get("instance")
        key = typ, inst or ("on" if typ == POWER[0] else "")
        if key in result:
            result[key] = None
        elif not raw or (str(item.get("mqtt", "")).startswith("/devices/") and
                         not item["mqtt"].startswith("/devices/mt_")):
            result[key] = item
    return result


def signal(definition, value):
    _, low, high = definition
    if isinstance(low, str):
        if value in (low, high):
            return value == high
        return value if type(value) is bool else None
    if type(value) in (int, float) and low <= value <= high and isfinite(value):
        return value
    return None


def project(snapshot, raw):
    docs = {d["id"]: d for d in raw}
    counts = Counter(d["id"] for d in raw)
    result = {}
    for dev in snapshot["devices"]:
        did = dev["id"]
        if counts[did] != 1 or dev["type"] != docs[did].get("type"):
            continue
        binding = docs[did]
        if str(did).startswith("mt_") or any(str(p.get("mqtt","")).startswith("/devices/mt_")
                for field in ("capabilities","properties") for p in binding.get(field, [])):
            continue
        live = dev.get("online") is True and snapshot.get("online") is True

        def entry(kind, sources, values, online):
            # Exclude names/rooms. Include conversion, channel identity and write policy.
            target = [snapshot["controller_id"], did, kind, sources]
            key = hashlib.sha256(encoded(target)).hexdigest()[:24]
            result[key] = (did, dict(key=key, name=name(dev.get("name")), kind=kind,
                                     online=bool(online), values=values if online else {}))

        caps = items(dev.get("capabilities", []))
        cfg = items(binding.get("capabilities", []), True)
        actuator = ACTORS.get(dev["type"])
        if actuator and caps.get(POWER) and cfg.get(POWER) and caps[POWER].get("writable") is True:
            controls = [POWER]
            if (actuator == "light" and caps.get(LEVEL) and cfg.get(LEVEL)
                    and caps[LEVEL].get("writable") is True):
                actuator = "dimmer"
                controls.append(LEVEL)
            online = live and all(caps[c].get("can_control") is True and caps[c].get("quality") == "live"
                                  for c in controls)
            values = {"power": caps[POWER].get("value")}
            online &= type(values["power"]) is bool
            if LEVEL in controls:
                level = caps[LEVEL].get("value")
                if type(level) in (float, int) and 0 <= level <= 100:
                    values["brightness"] = round(level)
                else:
                    online = False
            entry(actuator, [cfg[c] for c in controls], values, online)
        props = items(dev.get("properties", []))
        sources = items(binding.get("properties", []), True)
        for (category, instance), definition in PROPERTIES.items():
            target = ("devices.properties." + category, instance)
            prop, source = props.get(target), sources.get(target)
            if not (prop and source):
                continue
            value = signal(definition, prop.get("value"))
            entry(definition[0], [source], {"value": value},
                  live and prop.get("quality") == "live" and value is not None)
    return result


def handle(dispatcher, data):
    if not isinstance(data, dict):
        raise APIError(400, "invalid_request")
    reading = data == {"op": "snapshot"}
    if not reading and (data.keys() != {"op","key","values","command_id","lease_id","revision"}
                        or data["op"] != "write" or type(data["key"]) is not str):
        raise APIError(400, "invalid_request")
    with dispatcher.lock, dispatcher.adapter.consistent_read():
        dispatcher._expire_pending()
        snapshot = dispatcher._snapshot_locked()
        points = project(snapshot, dispatcher.adapter.catalog("devices"))
        if reading:
            response = {"ok":True,"revision":snapshot["catalog_revision"],
                        "devices":[p for _,p in points.values()]}
            if len(encoded(response)) > 524288:
                raise APIError(413,"catalog_too_large")
            return 200, response
        if data["revision"] != snapshot["catalog_revision"] or data["key"] not in points:
            raise APIError(409, "binding_changed")
        did, row = points[data["key"]]
        values = data["values"]
        if not row["online"] or row["kind"] not in ("light","dimmer","outlet") or type(values) is not dict:
            raise APIError(403, "device_unavailable")
        if set(values)=={"power"} and type(values["power"]) is bool:
            cap, value = POWER, values["power"]
        elif (row["kind"]=="dimmer" and set(values)=={"brightness"}
              and type(values["brightness"]) is int and 0 <= values["brightness"] <= 100):
            cap, value = LEVEL, values["brightness"]
        else:
            raise APIError(422, "invalid_control")
        command = dict(command_id=data["command_id"],lease_id=data["lease_id"],operation="device.control",
                       target={"device_id":did},capability={"type":cap[0],"instance":cap[1]},value=value)
        return dispatcher.command(validate_command(command))
