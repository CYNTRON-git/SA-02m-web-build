"""Validation helpers for Alice rooms/devices JSON."""

from __future__ import annotations

import ipaddress
import re
from urllib.parse import urlsplit
import uuid
from typing import Any, Callable, Dict, List, Optional, Tuple

from ..common import constants as C
from .device_types import CATALOG_DEVICE_TYPES
from .inventory import led_readonly_source

# Tile icon allow-list (docs/contracts/alice-mqtt-mapping.md §Device document).
DEVICE_ICONS = frozenset(C.DEVICE_ICONS)

# Widen these deliberately: nothing downstream re-checks them (why —
# docs/contracts/alice-mqtt-mapping.md, §Device document).
_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")
_NAME_RE = re.compile(r"^[\w \-./+]{1,64}$", re.UNICODE)
_MQTT_RE = re.compile(r"^/devices/[A-Za-z0-9_./+-]+$")

# These new instances have a single wire unit. The universal counter is unitless.
MEASUREMENT_UNITS = {
    "meter": None,
    "water_meter": "unit.cubic_meter",
    "gas_meter": "unit.cubic_meter",
    "heat_meter": "unit.gigacalorie",
    "pm1_density": "unit.density.mcg_m3",
    "pm2.5_density": "unit.density.mcg_m3",
    "pm10_density": "unit.density.mcg_m3",
    "food_level": "unit.percent",
}
LOCAL_MEASUREMENT_UNITS = {
    "carbon_monoxide": "unit.ppm",
    "flow_rate": "unit.cubic_meter_per_hour",
    "rainfall": "unit.millimeter",
}

VIDEO_STREAM = "devices.capabilities.video_stream"


def video_source(device: Dict[str, Any]) -> Optional[str]:
    """An operator-supplied, public HTTPS playlist. The board never fetches it."""
    url = device.get("video_stream_url")
    if device.get("type") != "devices.types.camera" or not isinstance(url, str) or not 0 < len(url) <= 2048:
        return None
    if not url.isascii() or any(ord(c) < 33 or ord(c) == 127 or c in "\\#" for c in url):
        return None
    try:
        parsed = urlsplit(url)
        host = (parsed.hostname or "").rstrip(".").lower()
        if "?" in url and not re.fullmatch(r"(?:v|version)=[0-9]{1,10}(?:\.[0-9]{1,10}){0,3}", parsed.query):
            return None
        if (parsed.scheme != "https" or parsed.username is not None or parsed.password is not None
                or not host or not parsed.path.strip("/") or parsed.port == 0):
            return None
        try:
            if not ipaddress.ip_address(host).is_global:
                return None
        except ValueError:
            labels = host.split(".")
            if (len(labels) < 2 or labels[-1] in {"local", "localhost", "internal", "lan", "home"}
                    or not re.fullmatch(r"[a-z][a-z0-9-]*", labels[-1])
                    or any(not re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label)
                           for label in labels)):
                return None
    except ValueError:
        return None
    return url


# Float-property instance allowlist (docs/contracts/alice-mqtt-mapping.md).
FLOAT_INSTANCES = {
    "temperature",
    "humidity",
    "voltage",
    "amperage",
    "power",
    "pressure",
    "co2_level",
    "tvoc",
    "illumination",
    "battery_level",
    "water_level",
    "electricity_meter",
    *MEASUREMENT_UNITS,
}

# Event-property instances → the values Yandex accepts for each
# (docs/contracts/alice-mqtt-mapping.md).
EVENT_INSTANCES = {
    "motion": frozenset(("detected", "not_detected")),
    "open": frozenset(("opened", "closed")),
    "button": frozenset(("click", "double_click", "long_press")),
    "vibration": frozenset(("tilt", "fall", "vibration")),
    "smoke": frozenset(("detected", "not_detected", "high")),
    "gas": frozenset(("detected", "not_detected", "high")),
    "water_leak": frozenset(("dry", "leak")),
    "battery_level": frozenset(("low", "normal")),
    "food_level": frozenset(("empty", "low", "normal")),
    "water_level": frozenset(("empty", "low", "normal")),
}

# Instances that exist for the CLOUD control page only and are never sent to
# Yandex. A ventilation unit reports readings Yandex has no instance for — the
# return-water temperature a service engineer needs, the room probe, the plant
# status text, the alarm flag. Modelling them as separate sensor devices would
# scatter one unit across several tiles; carrying them as extra items on the
# unit's own device keeps the tile whole. They are admitted ONLY on an item
# carrying `cloud_only: true`, and every path that feeds Yandex drops such an
# item (client/device_registry.py). Widen deliberately: nothing downstream
# re-checks these (docs/contracts/alice-mqtt-mapping.md).
CLOUD_ONLY_FLOAT_INSTANCES = {
    *LOCAL_MEASUREMENT_UNITS,
    "target_distance",
    "supply_temperature",
    "return_water_temperature",
    "room_temperature",
    "outdoor_temperature",
    "heat_valve",
    "fan_speed",
    "fan_step",
    # CE-02m-3 mains frequency (unit.hertz) on the «Фаза А/В/С» devices —
    # Yandex has no Hz instance. Documents on the bench boards carry it from
    # the unshipped 1.0.6.36 auto-provision; without this row they could not
    # be re-saved (1.0.6.58).
    "frequency",
}

# Mode-capability instances → the values Yandex accepts. Unlike the cloud-only
# rows above, a mode capability REACHES the platform, so a malformed one is
# refused HERE, where the document is written, rather than discovered on the
# account. What a malformed item costs once it is in a Discovery response —
# and which part of that is attributed rather than sourced — has one home:
# docs/contracts/carel-ahu.md §6. The guard does not depend on the answer: it
# costs one refused write we can fix, and Discovery is on demand, so nothing it
# lets through reaches an app before the user refreshes the list
# (docs/contracts/alice-mqtt-mapping.md § Device document).
#
# This is the platform's recommended set for `fan_speed`, verified at source
# 2026-09-20:
#   https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/mode-instance
#   https://yandex.ru/dev/dialogs/smart-home/doc/ru/concepts/mode-instance-modes
# The per-instance lists are ADVISORY — the docs state that any combination of
# modes may be used without restriction — so this allowlist is a guard of ours
# against a typo, not a transcription of a schema that would refuse us.
#
# `auto` is in that set and we still never DECLARE it: a c.pCOmini has no auto
# fan register, so declaring it would promise a mode we cannot honour. That is
# a PRODUCT choice, not a schema limit. `quiet` went the other way — it was in
# our own declared vocabulary until 1.0.6.50 and is the one value outside the
# recommended set, so we stopped declaring it but still accept it here.
#
# What we DECLARE is pinned in `sa02m_carel.carel_fan.MODES`; this list is
# deliberately wider, the same way FLOAT_INSTANCES and EVENT_INSTANCES are.
# The residual, stated rather than waved away: being wider costs nothing in
# what WE send, but for a HAND-EDITED document it is not free — we would be
# passing through a value whose acceptance we have not checked (what a
# rejected item costs: carel-ahu.md §6). The advisory-list rule is what makes
# that unlikely here, not the width of this set. Widen deliberately.
MODE_INSTANCES = {
    "thermostat": frozenset(("auto", "heat", "cool", "dry", "fan_only")),
    "swing": frozenset(("auto", "stationary", "vertical", "horizontal")),
    "program": frozenset(("auto", "eco", "normal", "turbo", "quiet")),
    "fan_speed": frozenset(
        ("auto", "quiet", "low", "medium", "high", "turbo")),
}

CLOUD_ONLY_EVENT_INSTANCES = {
    "rain": frozenset(("dry", "wet")),
    "plant_state": frozenset(("run", "stop", "alarm")),
    "unit_status": None,      # free text from the PLC status table
    "alarm": frozenset(("alarm", "normal")),
    "pump": frozenset(("on", "off")),
    "alarm_text": None,       # active alarm codes, free text
}

# Keeps the unit string forwarded to Yandex shell/JSON-safe by construction.
# The digit class is load-bearing: without it `unit.density.mcg_m3` (tvoc,
# PM densities) was rejected.
_UNIT_RE = re.compile(r"^unit\.[a-z0-9_.]{1,32}$")

# `co2_alarm_ppm` — the HomeKit CarbonDioxideDetected threshold, an item-level
# field beside `mqtt` (never inside `parameters`, which discovery copies to
# Yandex verbatim — the `scale` rule). Bounds are the integrator's sane range;
# the default when absent lives in sa02m_homekit.constants.CO2_ALARM_DEFAULT_PPM
# (docs/contracts/homekit-bridge.md §3, M15).
CO2_ALARM_MIN_PPM = 400
CO2_ALARM_MAX_PPM = 5000

# A scale outside this range is a typo, not a unit conversion (the real ones
# in use are 1000 mg→µg and 7.50062 kPa→mmHg). Zero would erase the reading.
_SCALE_MAX = 1e6


# `homekit_scenes` — the device document's list of scenario ids shown in Apple
# Home (docs/contracts/homekit-bridge.md §2). Capped at the scenario store's
# own maximum (sa02m_rules.store.SCENARIOS_MAX, pinned by tests): there cannot
# be more scenes to tick than scenarios.
HOMEKIT_SCENES_MAX = 64


def validate_homekit_scenes(value: Any) -> Tuple[Optional[List[str]], Optional[str]]:
    """Strict: a list of scenario ids (`_ID_RE`), de-duplicated in order,
    at most HOMEKIT_SCENES_MAX. Anything else is refused, never coerced."""
    if not isinstance(value, list):
        return None, "invalid homekit_scenes"
    out: List[str] = []
    for sid in value:
        if not isinstance(sid, str) or not _ID_RE.match(sid):
            return None, "invalid homekit_scenes"
        if sid not in out:
            out.append(sid)
    if len(out) > HOMEKIT_SCENES_MAX:
        return None, "too_many"
    return out, None


# One `set_homekit_visible` request (config/api.py): at most this many devices.
# Above the bridge's 149-accessory cap on purpose — unticking counts too.
HOMEKIT_VISIBLE_MAX = 256


def validate_homekit_visible(value: Any) -> Tuple[Optional[Dict[str, bool]], Optional[str]]:
    """Strict: a non-empty map of device id (`_ID_RE`) → bool, at most
    HOMEKIT_VISIBLE_MAX entries. Anything else is refused, never coerced
    (`1`, `"true"` and `null` are not bools)."""
    if not isinstance(value, dict) or not value:
        return None, "invalid_homekit_visible"
    if len(value) > HOMEKIT_VISIBLE_MAX:
        return None, "too_many"
    out: Dict[str, bool] = {}
    for did, flag in value.items():
        if not isinstance(did, str) or not _ID_RE.match(did) or not isinstance(flag, bool):
            return None, "invalid_homekit_visible"
        out[did] = flag
    return out, None


def new_id() -> str:
    return str(uuid.uuid4())


def id_ok(value: Any) -> bool:
    """Public read on `_ID_RE` for the config API (rename/rooms/groups)."""
    return isinstance(value, str) and bool(_ID_RE.match(value))


def name_ok(value: Any) -> bool:
    """Public read on `_NAME_RE` for the config API (rename/rooms/groups)."""
    return isinstance(value, str) and bool(_NAME_RE.match(value))


def validate_group(group: Dict[str, Any]) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Cloud lighting/ventilation group: {id, name, device_ids, icon?}.

    Membership lives ONLY on the group (never a field on each device) —
    docs/contracts/alice-gateway.md `/controllers/{id}/groups`. `icon` is
    `light` (default) or `ahu`.
    """
    if not isinstance(group, dict):
        return None, "group must be an object"
    gid = str(group.get("id") or new_id())
    if not _ID_RE.match(gid):
        return None, "invalid group id"
    name = str(group.get("name") or "").strip()
    if not name or not _NAME_RE.match(name):
        return None, "invalid group name"
    out: Dict[str, Any] = {"id": gid, "name": name, "device_ids": []}
    raw_ids = group.get("device_ids")
    if raw_ids is None:
        raw_ids = group.get("devices")
    if raw_ids is not None:
        if not isinstance(raw_ids, list):
            return None, "group.device_ids must be a list"
        ids = []
        for d in raw_ids:
            s = str(d)
            if not _ID_RE.match(s):
                return None, "invalid device id in group"
            if s not in ids:
                ids.append(s)
        out["device_ids"] = ids
    icon = group.get("icon")
    if icon in C.GROUP_ICONS:
        out["icon"] = icon
    return out, None


def validate_room(room: Dict[str, Any], *, partial: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(room, dict):
        return None, "room must be an object"
    out = dict(room)
    if not partial or "id" in out:
        rid = str(out.get("id") or new_id())
        if not _ID_RE.match(rid):
            return None, "invalid room id"
        out["id"] = rid
    if not partial or "name" in out:
        name = str(out.get("name") or "").strip()
        if not name or not _NAME_RE.match(name):
            return None, "invalid room name"
        out["name"] = name
    if "devices" in out and out["devices"] is not None:
        if not isinstance(out["devices"], list):
            return None, "room.devices must be a list"
        cleaned = []
        for d in out["devices"]:
            s = str(d)
            if not _ID_RE.match(s):
                return None, "invalid device id in room"
            cleaned.append(s)
        out["devices"] = cleaned
    else:
        out.setdefault("devices", [])
    return out, None


def _validate_event_item(item: Dict[str, Any]) -> Optional[str]:
    """Event property: instance + a non-empty `events` array of allowed values.

    Yandex requires `parameters.events` for discovery — a device advertising an
    event property without it is refused by the platform, not by us.
    """
    params = item.get("parameters")
    if not isinstance(params, dict):
        return "event property requires parameters"
    instance = str(params.get("instance") or "")
    cloud_only = item.get("cloud_only") is True
    if cloud_only and instance in CLOUD_ONLY_EVENT_INSTANCES:
        allowed = CLOUD_ONLY_EVENT_INSTANCES[instance]
        if allowed is None:
            # Free text (a PLC status line): no value list to declare, and the
            # cloud renders it verbatim. Yandex never sees it.
            return None
    else:
        allowed = EVENT_INSTANCES.get(instance)
    if allowed is None:
        return "invalid event property instance"
    events = params.get("events")
    if not isinstance(events, list) or not events:
        return "invalid event property events"
    seen = set()
    for ev in events:
        if not isinstance(ev, dict):
            return "invalid event property events"
        value = ev.get("value")
        if not isinstance(value, str) or value not in allowed or value in seen:
            return "invalid event property events"
        seen.add(value)
    return None


def _validate_scale(item: Dict[str, Any]) -> Tuple[Optional[float], Optional[str]]:
    """Optional item-level unit conversion factor. Absent ⇒ None (identity).

    Item level, NOT inside `parameters`: discovery copies `parameters` verbatim
    into the Yandex payload, so a `scale` key there would leak a non-Yandex
    field to the platform.
    """
    if "scale" not in item:
        return None, None
    scale = item.get("scale")
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        return None, "invalid property scale"
    value = float(scale)
    if value != value or value in (float("inf"), float("-inf")):
        return None, "invalid property scale"
    if value == 0.0 or abs(value) > _SCALE_MAX:
        return None, "invalid property scale"
    return value, None


def _validate_inverted(item: Dict[str, Any], kind: str) -> Optional[str]:
    """Optional active-low flag on an `on_off` capability. Absent ⇒ `False`.

    Item level, NOT inside `parameters`, for the same reason as `scale`:
    discovery copies `parameters` verbatim into the Yandex payload. Refused on
    anything but an `on_off` capability — a flag on a sensor or a range item
    would silently do nothing, which is a typo, not a configuration.
    """
    if "inverted" not in item:
        return None
    if not isinstance(item.get("inverted"), bool):
        return "invalid inverted"
    if kind != "capability" or str(item.get("type") or "") != "devices.capabilities.on_off":
        return "inverted is only valid on an on_off capability"
    return None


def _validate_co2_alarm(item: Dict[str, Any]) -> Optional[str]:
    """Optional HomeKit CO₂ threshold. Absent stays absent (default applies)."""
    if "co2_alarm_ppm" not in item:
        return None
    value = item.get("co2_alarm_ppm")
    if str(item.get("type") or "") != "devices.properties.float" \
            or _item_instance(item) != "co2_level":
        return "co2_alarm_ppm is only valid on a co2_level property"
    if isinstance(value, bool) or not isinstance(value, int):
        return "invalid co2_alarm_ppm"
    if not CO2_ALARM_MIN_PPM <= value <= CO2_ALARM_MAX_PPM:
        return "invalid co2_alarm_ppm"
    return None


def _item_instance(item: Dict[str, Any]) -> str:
    params = item.get("parameters")
    if not isinstance(params, dict):
        return ""
    return str(params.get("instance") or "")


def _validate_mqtt_item(item: Dict[str, Any], kind: str) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Return (normalised item, error). The item is copied, never mutated."""
    if not isinstance(item, dict):
        return None, "%s must be object" % kind
    t = str(item.get("type") or "")
    # A capability typed as a property (or vice versa) would be silently
    # discovered wrong — pin the namespace per kind.
    if t == VIDEO_STREAM:
        return None, "video streams require a camera URL"
    prefix = "devices.capabilities." if kind == "capability" else "devices.properties."
    if not t.startswith(prefix):
        return None, "invalid %s type" % kind
    mqtt = str(item.get("mqtt") or "").strip()
    if not mqtt or not _MQTT_RE.match(mqtt):
        return None, "invalid mqtt topic"
    if "parameters" in item and not isinstance(item["parameters"], dict):
        return None, "invalid parameters"
    if "cloud_only" in item and not isinstance(item["cloud_only"], bool):
        # Strict bool: a stray "false" string must never widen an allow-list.
        return None, "invalid %s cloud_only" % kind
    cloud_only = item.get("cloud_only") is True
    if t == "devices.properties.float":
        params = item.get("parameters")
        if not isinstance(params, dict):
            return None, "float property requires parameters"
        instance = str(params.get("instance") or "")
        allowed = instance in FLOAT_INSTANCES or (
            cloud_only and instance in CLOUD_ONLY_FLOAT_INSTANCES)
        if not allowed:
            return None, "invalid float property instance"
        unit = params.get("unit")
        unit_table = LOCAL_MEASUREMENT_UNITS if instance in LOCAL_MEASUREMENT_UNITS else MEASUREMENT_UNITS
        if instance in unit_table:
            if unit != unit_table[instance] or (unit is None and "unit" in params):
                return None, "invalid float property unit"
        elif not isinstance(unit, str) or not _UNIT_RE.match(unit):
            return None, "invalid float property unit"
    elif t == "devices.properties.event":
        err = _validate_event_item(item)
        if err:
            return None, err
    elif t == "devices.capabilities.range":
        # A range capability reaches Yandex verbatim; without min/max/precision
        # the app has no slider to draw and the platform rejects discovery. It
        # was unchecked here until a setpoint became the first real user.
        params = item.get("parameters")
        if not isinstance(params, dict):
            return None, "range capability requires parameters"
        if not str(params.get("instance") or ""):
            return None, "range capability requires an instance"
        rng = params.get("range")
        if not isinstance(rng, dict):
            return None, "range capability requires parameters.range"
        for key in ("min", "max", "precision"):
            value = rng.get(key)
            if isinstance(value, bool) or not isinstance(value, (int, float)):
                return None, "invalid range %s" % key
            if value != value or value in (float("inf"), float("-inf")):
                return None, "invalid range %s" % key
        if float(rng["min"]) >= float(rng["max"]) or float(rng["precision"]) <= 0:
            return None, "invalid range bounds"
    elif t == "devices.capabilities.color_setting":
        # Same strictness as mode: discovery copies parameters as-is, so a
        # foreign instance would reach Yandex and be refused there instead.
        params = item.get("parameters")
        if not isinstance(params, dict):
            return None, "color_setting capability requires parameters"
        instance = str(params.get("instance") or "")
        if instance not in ("rgb", "hsv", "temperature_k"):
            return None, "invalid color_setting instance"
    elif t == "devices.capabilities.toggle":
        params = item.get("parameters")
        if not isinstance(params, dict) or params.get("instance") not in ("backlight", "controls_locked", "ionization", "keep_warm", "mute", "oscillation", "pause"):
            return None, "invalid toggle capability instance"
    elif t == "devices.capabilities.mode":
        # Shaped like the range branch above, and for the same reason: the
        # parameters reach Yandex verbatim, so a mode with no values is a
        # control the app cannot draw and the platform refuses.
        params = item.get("parameters")
        if not isinstance(params, dict):
            return None, "mode capability requires parameters"
        instance = str(params.get("instance") or "")
        allowed = MODE_INSTANCES.get(instance)
        if allowed is None:
            return None, "invalid mode capability instance"
        if instance != "fan_speed" and "mode_map" not in item:
            return None, "mode capability requires mode_map"
        modes = params.get("modes")
        if not isinstance(modes, list) or not modes:
            return None, "mode capability requires a non-empty parameters.modes"
        seen_modes = set()
        for mode in modes:
            if not isinstance(mode, dict):
                return None, "invalid mode entry"
            value = mode.get("value")
            if not isinstance(value, str) or value not in allowed:
                return None, "invalid mode value"
            if value in seen_modes:
                return None, "duplicate mode value: %s" % value
            seen_modes.add(value)
    if "range_scale" in item:
        from ..client.capability_values import valid_range_scale
        if t != "devices.capabilities.range" or not valid_range_scale(item["range_scale"]):
            return None, "invalid range_scale"
        if item.get("carel_family"):
            return None, "range_scale conflicts with carel_family"
    if "mode_map" in item:
        from ..client.capability_values import valid_mode_map
        if t != "devices.capabilities.mode" or not valid_mode_map(item["mode_map"], (item.get("parameters") or {}).get("modes")):
            return None, "invalid mode_map"
        if item.get("carel_family"):
            return None, "mode_map conflicts with carel_family"
    err = _validate_inverted(item, kind)
    if err:
        return None, err
    err = _validate_co2_alarm(item)
    if err:
        return None, err
    scale, err = _validate_scale(item)
    if err:
        return None, err
    # `inverted: false` is the default — drop the key so a document the UI
    # saved with the box unchecked is byte-identical to one written before the
    # flag existed (the `icon: ""` rule).
    drop_inverted = item.get("inverted") is False
    if scale is None and not drop_inverted:
        return item, None
    out = dict(item)
    if scale is not None:
        out["scale"] = scale
    if drop_inverted:
        del out["inverted"]
    return out, None


# Topics published by the read-only Home Connect client (docs/contracts/
# home-connect.md «RO»): it subscribes to nothing, so a `/on` publish reaches
# no one. An `on_off` bound here is stamped `writable: false` (Alice answers
# INVALID_ACTION, HomeKit renders a sensor, the rules service skips it) and any
# other capability type is refused — otherwise a consumer would report a
# command to an appliance as DONE.
HOMECONNECT_TOPIC_PREFIX = "/devices/hc-"


def _readonly_source_item(item: Dict[str, Any], led_readonly: Callable[[str], bool]
                          ) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    """Capability bound to a read-only source: stamp or refuse. Copies."""
    topic = str(item.get("mqtt") or "").strip()
    if not (topic.startswith(HOMECONNECT_TOPIC_PREFIX) or led_readonly(topic)):
        return item, None
    if str(item.get("type") or "") != "devices.capabilities.on_off":
        return None, "read-only source"
    if item.get("writable") is False:
        return item, None
    out = dict(item)
    out["writable"] = False
    return out, None


def protect_led_readings(doc: Dict[str, Any], readonly=None) -> Dict[str, Any]:
    """Enforce read-only telemetry in older saved bindings without changing the store."""
    if readonly is None:
        readonly = led_readonly_source()
    devices = []
    changed = False
    for dev in doc.get("devices") or ():
        if isinstance(dev, dict) and isinstance(dev.get("capabilities"), list):
            guarded = None
            for index, cap in enumerate(dev["capabilities"]):
                if isinstance(cap, dict) and cap.get("writable") is not False and readonly(cap.get("mqtt")):
                    if guarded is None:
                        guarded = list(dev["capabilities"])
                    guarded[index] = dict(cap, writable=False)
            if guarded is not None:
                dev = dict(dev, capabilities=guarded)
                changed = True
        devices.append(dev)
    return dict(doc, devices=devices) if changed else doc


def _carel_mqtt_bound(dev: Dict[str, Any]) -> bool:
    """True when any binding topic is a Carel AHU control (carel-COM…)."""
    for key in ("capabilities", "properties"):
        items = dev.get(key) or []
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            mqtt = str(item.get("mqtt") or "")
            if mqtt.startswith("/devices/carel-"):
                return True
    return False


def _led_mqtt_bound(dev: Dict[str, Any]) -> bool:
    """True when any binding topic is an LED-strip control (led-COM…)."""
    for key in ("capabilities", "properties"):
        items = dev.get(key) or []
        if not isinstance(items, list):
            continue
        for item in items:
            if not isinstance(item, dict):
                continue
            mqtt = str(item.get("mqtt") or "")
            if mqtt.startswith("/devices/led-"):
                return True
    return False


def validate_device(dev: Dict[str, Any], *, partial: bool = False) -> Tuple[Optional[Dict[str, Any]], Optional[str]]:
    if not isinstance(dev, dict):
        return None, "device must be an object"
    out = dict(dev)
    led_readonly = led_readonly_source()
    if not partial or "id" in out:
        did = str(out.get("id") or new_id())
        if not _ID_RE.match(did):
            return None, "invalid device id"
        out["id"] = did
    if not partial or "name" in out:
        name = str(out.get("name") or "").strip()
        if not name or not _NAME_RE.match(name):
            return None, "invalid device name"
        out["name"] = name
    if "type" in out or not partial:
        dtype = str(out.get("type") or "devices.types.other")
        # Carel AHU bindings default to the ventilation tile (contract
        # carel-ahu.md §6). A live other/generic widget must not come back
        # after the next save — the board's type change is not in git.
        if _carel_mqtt_bound(out) and dtype == "devices.types.other":
            dtype = "devices.types.ventilation"
        if _led_mqtt_bound(out) and dtype in ("devices.types.other", "devices.types.generic"):
            dtype = "devices.types.light"
        # Whole catalog (Yandex set plus extended types). The Yandex wire id
        # is chosen in discovery, not stored in place of the catalog id.
        if dtype not in CATALOG_DEVICE_TYPES:
            return None, "invalid device type"
        out["type"] = dtype
    if "video_stream_url" in out:
        if out["video_stream_url"] == "":
            del out["video_stream_url"]
        elif not video_source(out):
            return None, "Use a public HTTPS playlist URL without credentials or a fragment. Only a numeric v or version query is supported."
    # `room_id` is checked for SHAPE only here: this validator is pure and
    # cannot know which rooms exist. `config/api.py::upsert_device` refuses a
    # shape-valid id that names no room.
    if "room_id" in out:
        if out["room_id"] in (None, ""):
            # "No room" DROPS the key, exactly like `icon` below: an empty
            # string would serialise into the stored document, and the room
            # editor already unassigns devices that way
            # (docs/contracts/alice-mqtt-mapping.md §Room membership).
            del out["room_id"]
        elif not _ID_RE.match(str(out["room_id"])):
            return None, "invalid room_id"
        else:
            out["room_id"] = str(out["room_id"])
    # `alice_visible`: absent ⇒ true (every pre-existing document is unchanged
    # and stays visible). Only the Yandex discovery list reads it — a strict
    # bool so a stray "false" string can never hide a device by accident.
    if "alice_visible" in out:
        if not isinstance(out["alice_visible"], bool):
            return None, "invalid alice_visible"
    # `homekit_visible`: absent ⇒ HIDDEN — the opposite default of
    # `alice_visible`, on purpose (docs/contracts/homekit-bridge.md §Что видно
    # в HomeKit): a device reaches Apple Home only once ticked, so a stale
    # writer that replaces the row without this key can only hide a device,
    # never expose one. Strict bool for the same reason as `alice_visible`.
    if "homekit_visible" in out:
        if not isinstance(out["homekit_visible"], bool):
            return None, "invalid homekit_visible"
    # `icon`: optional tile icon for the cloud control page. Empty/None is
    # "unset" and the key is dropped; anything else must be in the allow-list.
    if "icon" in out:
        icon = out["icon"]
        if icon in (None, ""):
            del out["icon"]
        elif not isinstance(icon, str) or icon not in DEVICE_ICONS:
            return None, "invalid icon"
    for key in ("capabilities", "properties"):
        if key in out and out[key] is not None:
            if not isinstance(out[key], list):
                return None, "%s must be a list" % key
            kind = "capability" if key == "capabilities" else "property"
            cleaned = []
            # A Yandex property/capability is addressed by (type, instance) and
            # nothing else — the state wire format carries no per-item id. Two
            # items sharing a pair means the second one is invisible in the app,
            # so refuse the document rather than store a reading nobody sees.
            seen = set()
            for item in out[key]:
                normalised, err = _validate_mqtt_item(item, kind)
                if err:
                    return None, err
                if kind == "capability":
                    normalised, err = _readonly_source_item(normalised, led_readonly)
                    if err:
                        return None, err
                pair = (str(normalised.get("type") or ""), _item_instance(normalised))
                if pair in seen:
                    return None, "duplicate %s instance: %s" % (kind, pair[1])
                seen.add(pair)
                cleaned.append(normalised)
            out[key] = cleaned
        else:
            out.setdefault(key, [])
    if _carel_mqtt_bound(out) and out.get("icon") in (None, "", "generic"):
        out["icon"] = "fan"
    if _led_mqtt_bound(out) and out.get("icon") in (None, "", "generic"):
        out["icon"] = "bulb"
    return out, None
