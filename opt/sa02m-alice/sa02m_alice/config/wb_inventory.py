"""A bus-free projection of the bridge's WB maps for Smart Home bindings."""

from __future__ import annotations

from collections import Counter
from functools import partial
import json
import os
import re
import sys
import time
from pathlib import Path
from weakref import WeakSet

from . import wb_dali
from .wb_dali import device_error, gear_of as dali_gear
from .bridge_roster import PRODUCER, picker_id, read_regular, yaml_devices

_BRIDGE = PRODUCER.parent
_WEB = (Path("/var/www") if _BRIDGE.parent == Path("/opt") else _BRIDGE.parents[1] / "www")
_WRITE_POLICY = _WEB / "network_config/cgi-bin/lib_mqtt_write_controls.sh"
_WB = re.compile(r"^(?:config-)?wb(?:io|e2)?-", re.I)
_DIAGNOSTIC = {"wb-mr6c-diag", "wb-led-diag", "wb-dali3-diag"}
_MAX_AGE = 30
_WATCHES = WeakSet()


def is_wb(dev):
    return (str(dev.get("type")).strip().lower() == "template"
            and bool(_WB.match(str(dev.get("template", "")).strip())))


def _bridge():
    # Only pure, stdlib-only modules in the installed bridge tree. Neither
    # the YAML nor the template names participate in Python module resolution.
    directory = str(_BRIDGE)
    if directory not in sys.path:
        sys.path.insert(0, directory)
    import bridge_bus
    import bridge_template_channels
    import wb_profile
    return bridge_bus, bridge_template_channels, wb_profile


def _web_pattern():
    # Use the same root-owned declaration as mqtt_templates.cgi. Never source
    # a shell file inside a helper that may run with elevated privileges.
    try:
        data = read_regular(_WRITE_POLICY)[0].decode()
        patterns = re.findall(r"^MQTT_WEB_WRITE_PATTERN='([^'\n]+)'$", data, re.M)
        if len(patterns) == 1:
            return re.compile(patterns[0])
    except (OSError, ValueError, re.error, RecursionError):
        pass
    return None


def _com(port):
    name = str(port or "").removeprefix("/dev/")
    if re.fullmatch(r"RS-485-[0-4]", name):
        return "COM%d" % (int(name[-1]) + 1)
    return name


def _keys(dev):
    yield "id", picker_id(dev)
    if dev.get("wb_serial") is not None:
        yield "serial", str(dev["wb_serial"])
    addr = str(dev.get("address", dev.get("addr", 1))).strip()
    if addr.isascii() and addr.isdigit():
        addr = addr.lstrip("0")
    if dev.get("host"):
        default_port = 4001 if dev.get("transport") == "rtu_tcp" else 502
        yield "net", str(dev["host"]).strip().lower(), str(dev.get("tcp_port", default_port)).lstrip("0"), addr
    elif dev.get("port"):
        yield "com", _com(dev["port"]), addr


def _recent(row):
    observed = row.get("observed_at")
    return type(observed) in (int, float) and -1 <= time.time() - observed <= _MAX_AGE


def _fresh(dev, row, bus):
    loc = row.get("poll_location")
    if type(dev.get("address")) is not int or not 1 <= dev["address"] <= 247:
        return False
    if not isinstance(loc, dict) or type(loc.get("addr")) is not int or loc["addr"] != dev["address"]:
        return False
    if bus.host:
        if loc.get("host") != bus.host:
            return False
    elif not re.fullmatch(r"/dev/(?:COM[1-5]|RS-485-[0-4])", bus.port or "") or loc.get("com") != _com(bus.port):
        return False
    return (row.get("ok") is True and row.get("source") == "cache"
            and str(row.get("device", "")) == picker_id(dev)
            and _recent(row)
            and isinstance(row.get("controls"), dict) and isinstance(row.get("errors"), dict))


def _group(ch):
    """Exclude settings, service commands and buffers, including optional ones."""
    raw = ch.wb or {}
    group = raw.get("group") or ""
    tag = ch.name
    if (raw.get("hidden") or group in ("ir_commands", "opentherm_commands", "gg_timer_channels")
            or "_auto_" in tag or tag.startswith(("scene_", "led_period_", "led_glow_"))
            or ch.wb_type in ("w1-id", "local_time")):
        return None
    if ch.reg_type == "holding":
        if group == "gg_encoder_channels":
            return "ai"
        if group == "gg_out_channels" or re.fullmatch(
                r"channel_\d+(?:_level|_current|_dimming_level)?", tag):
            return "ao"
        if tag not in ("outdoor_temperature", "room_temperature", "heating_status"):
            return None
    if ch.reg_type == "coil" and tag.startswith(("th_sensor_heater_", "load_control_")):
        return None
    if (group.endswith("hw_info") or "debug" in group or tag.startswith(("bus_", "mcu_"))
            or tag in ("serial", "fw_version", "uptime", "overcurrent", "error_code")):
        return "diag"
    if ch.wb_type == "switch":
        return "do" if ch.reg_type == "coil" else "di"
    if "counter" in tag or tag.startswith(("count_", "status_")) or ch.wb_type == "text":
        return "other"
    return "ai"


def _command(ch, value, pattern, profiles):
    if not ch.writable or not pattern or not pattern.fullmatch(ch.name):
        return False
    if ch.reg_type == "coil" and ch.wb_type != "switch":
        return False
    try:
        profiles.output_word(ch, value)
    except (AttributeError, ValueError):
        return False
    return True


def _units(ch):
    if ch.units:
        return ch.units
    if ch.wb_type == "range" and (ch.wb or {}).get("max") == 100:
        return "%"
    if ch.wb_type == "concentration" and ch.name == "co2":
        return "ppm"
    return ""


def _populate(entry, dev, row, api, pattern, allow_commands):
    from .inventory import _channel
    buses, schema, profiles = api
    key = entry["template"]
    info = profiles.index().get(key)
    diagnostic = key in _DIAGNOSTIC
    if not info and not diagnostic:
        return "unavailable"
    doc = json.loads(read_regular(schema.resolve_template_path(key))[0])
    device = doc["device"]
    if device.get("device_type") != key:
        return "unavailable"
    if not diagnostic:
        if device.get("wb_profile") is not True or info["hw"] != doc["wb"]["hw"]:
            return "unavailable"
        profiles.Profile(key, doc, dev)  # Validate the same SN and virtual selector grammar.
    entry["model_ru"] = device.get("title", key)
    entry["wb_model"] = entry["model_ru"].split(" · ")[0]
    entry["model"] = entry["wb_model"]
    extra = dev.get("wb_extra", [])
    if not isinstance(extra, list) or any(not isinstance(tag, str) for tag in extra):
        return "unavailable"
    channels = schema.parse_channels(device, lambda *_: None, entry["id"],
                                     extra=set(extra), slot=dev.get("wb_slot", 1))
    bus = buses.device_bus(dev)
    fresh = "address" in dev and _fresh(dev, row, bus)
    controls, errors = row.get("controls", {}), row.get("errors", {})
    if not isinstance(controls, dict) or not isinstance(errors, dict):
        return "unavailable"
    serial = dev.get("wb_serial")
    if (dev.get("identity_error") or errors.get("serial") or
            (serial is not None and "serial" in controls and str(serial) != controls["serial"])):
        return "identity_error"
    confirmed = (allow_commands and fresh and not diagnostic and info["hw"] and "id" in dev
                and dev.get("type", "").lower() == "template"
                and bus.transport in ("rtu", "rtu_tcp")
                and serial is not None and controls.get("serial") == str(serial)
                and re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", entry["id"]))
    model = dev.get("wb_model")
    fw = (controls.get("fw_version") if fresh and not errors.get("fw_version") else None) or dev.get("wb_fw")
    if not diagnostic:
        signatures = {hw["signature"] for hw in info["hw"]}
        if model and model not in signatures:
            return "identity_error"
        if fw and signatures:
            version = profiles.version(fw)
            candidates = {model} if model else signatures
            if not version or not any(profiles.select_profile(sig, version, profiles.index()) == key
                                      for sig in candidates):
                return "identity_error"
    names = Counter(ch.name for ch in channels)
    # The same coil can be a relay or part of a curtain. During a switch
    # the retiring variant stays in the cache with a read error.
    active = Counter((ch.reg_type, ch.address) for ch in channels
                     if ch.name in controls and not errors.get(ch.name))
    writes = (key == "wb-dali" and confirmed
              and wb_dali.project(entry, dev, controls, errors, pattern))
    for ch in channels:
        group = _group(ch)
        if not group or names[ch.name] != 1 or errors.get(ch.name):
            continue
        value = controls.get(ch.name)
        if not isinstance(value, str) or not value.strip():
            value = ""
        # A live entry is a projection of this poll plan only. With no cache
        # we can still name unconditional readings, never an output command.
        if (fresh and not value) or (not fresh and (ch.wb or {}).get("condition")):
            continue
        if not fresh and (ch.wb or {}).get("fw"):
            continue
        unique = confirmed and active[ch.reg_type, ch.address] == 1
        command = bool(unique and group in ("do", "ao") and _command(ch, value, pattern, profiles))
        writes |= command
        item = _channel(ch.name, entry["id"], ch.title, "rw" if command else "r")
        item.update(type=ch.wb_type, units=_units(ch), scale=ch.scale, command_supported=command)
        if unique and group == "di" and ch.reg_type == "discrete" and value in ("0", "1"):
            item["physical_input"] = True
        if command:
            item["wb_binding"] = {"serial": serial, "template": key}
        for field in ("min", "max"):
            if field in (ch.wb or {}):
                item[field] = ch.wb[field]
        entry["channels"][group].append(item)
    if not any(entry["channels"].values()):
        return "no_channels"
    if not fresh:
        return "offline"
    if writes:
        return "ready"
    if not diagnostic and info["hw"] and (serial is None or not controls.get("serial")):
        return "unbound"
    return "read_only"


def catalogue(rows, live, *, allow_commands=True, reserved=(), only=None):
    """Project configured WB entries only, reserving conflicted IDs even on errors."""
    from .inventory import _empty_groups
    if not any(is_wb(dev) and picker_id(dev) for dev in rows):
        return {}
    counts = Counter(k for dev in rows for k in _keys(dev))
    counts.update(("id", name) for name in reserved)
    pattern = _web_pattern()
    try:
        api = _bridge()
        refused = {e["index"] for e in api[0].validate_devices(rows)}
    except (ImportError, AttributeError, OSError, TypeError, ValueError, OverflowError):
        api, refused = None, set()
    result = {}
    for index, dev in enumerate(rows):
        mid = picker_id(dev)
        if not mid or not is_wb(dev) or mid in result or (only is not None and mid != only):
            continue
        key = str(dev.get("template", "")).strip()
        entry = dict(id=mid, type="template", template=key, model=key, model_ru="",
                     name=str(dev.get("name") or "").strip(), wb_model=key, model_source="yaml",
                     yaml_model=key, port=_com(dev.get("port")), address=dev.get("address"),
                     channels=_empty_groups())
        status = "unavailable"
        if index in refused or any(counts[k] > 1 for k in _keys(dev)):
            status = "conflict"
        elif api and dev.get("enabled", True) is True and re.fullmatch(r"[A-Za-z0-9_./-]+", mid):
            try:
                status = _populate(entry, dev, live.get(mid, {}), api, pattern, allow_commands)
            except (AttributeError, KeyError, IndexError, OSError, OverflowError, RuntimeError,
                    TypeError, ValueError):
                entry["channels"] = _empty_groups()
        entry["wb_status"] = status
        result[mid] = entry
    return result


def availability_revision():
    """Let the existing registry watcher notice mode changes and a late first poll.

    Only long-running consumers with a WB binding participate. A relay changing
    state, a sensor update or a new timestamp alone must never reload a home.
    """
    from .inventory import live_cache_rows
    watched = set().union(*(reader.watched for reader in list(_WATCHES)))
    if not watched:
        return ()
    result = []
    for mid, row in sorted(live_cache_rows(watched).items()):
        values, errors = row.get("controls"), row.get("errors")
        if (row.get("ok") is not True or row.get("source") != "cache" or not _recent(row)
                or not isinstance(values, dict) or not isinstance(errors, dict)):
            continue
        result.append((mid, row.get("poll_location"), values.get("serial"), values.get("fw_version"),
                       frozenset(tag for tag in values if not errors.get(tag)),
                       wb_dali.active(values, errors) if any(t.startswith("dali_da") for t in values) else ()))
    return tuple(result)


def binding_source(*, follow_changes=False):
    """Return None for other families, {} for a forbidden WB topic, or its channel.

    A request shares one snapshot. A running consumer can reuse the YAML while
    it is unchanged, but each WB action needs current evidence from the cache.
    """
    from . import inventory
    known = set()
    doc = source = None
    revision = None
    rows = ()
    loaded = False
    valid = False
    allow_commands = False
    channels = {}
    watched = set()

    def load_yaml(path):
        # The LED admission reader asks for the same document on overlapping
        # control names. Share a valid parse only within the same revision.
        from . import topics
        if (valid and source == os.path.abspath(path) and
                (not follow_changes or revision == inventory.bridge_config_fingerprint(include_live=False))):
            return doc
        return topics._load_yaml(path)

    def refresh():
        nonlocal rows, revision, loaded, valid, known, channels, allow_commands, doc, source
        current = inventory.bridge_config_fingerprint(include_live=False) if follow_changes else ()
        if not loaded or current != revision:
            doc, source = inventory._bridge_yaml()
            accepted = yaml_devices(doc)
            valid = accepted is not None
            allow_commands = valid and isinstance(doc.get("devices"), list)
            if valid:
                rows = accepted
                # A removed local alias must not turn into an unguarded
                # external topic. A new owner still has to match the stamp.
                configured = {picker_id(dev) for dev in rows}
                active = {picker_id(dev) for dev in rows if is_wb(dev)}
                known = known.difference(configured).union(active)
                watched.intersection_update(active)
            elif isinstance(doc, dict):
                for key in ("devices", "Devices"):
                    raw = doc.get(key)
                    if isinstance(raw, list):
                        known.update(picker_id(dev) for dev in raw if isinstance(dev, dict) and is_wb(dev))
            loaded = valid or not follow_changes
            revision = current
            channels = {}

    def lookup(topic, *, batch=False):
        name = str(topic or "").strip()
        if not name.startswith("/devices/"):
            return None
        mid, sep, _ = name[len("/devices/"):].partition("/controls/")
        if not sep or not mid:
            return None
        if not batch:
            refresh()
        if mid not in known:
            # Unregistered broker IDs, including external WB installations,
            # are not local templates. A stored stamp is checked separately.
            return {} if wb_dali.reserved(name) else None
        if not valid:
            return {}
        if follow_changes:
            watched.add(mid)
        if (follow_changes and not batch) or mid not in channels:
            live = inventory.live_cache_rows([mid])
            wb = catalogue(rows, live, only=mid, allow_commands=allow_commands,
                           reserved=(inventory._controller_entry()["id"], inventory.AUDIO_DEVICE_ID))
            groups = wb.get(mid, {}).get("channels", {})
            channels[mid] = {ch["topic"]: ch for group in groups.values() for ch in group}
        return channels[mid].get(name, {})

    def for_catalogue():
        # This reader lives for one synchronous catalogue construction under
        # the registry lock. Never re-use a previous build's live observations.
        refresh()
        channels.clear()
        return partial(lookup, batch=True)

    lookup.for_catalogue = for_catalogue
    lookup.load_yaml = load_yaml
    if follow_changes:
        lookup.watched = watched
        _WATCHES.add(lookup)
    return lookup


def binding_error(item, kind, channel):
    if not channel or item.get("mqtt") != channel["topic"]:
        return "unavailable WB channel"
    if wb_dali.reserved(item.get("mqtt")):
        suffix = channel["tag"].rsplit("_", 1)[-1]
        if kind != "capability" or not wb_dali.valid_capability(item, suffix):
            return "invalid WB DALI command"
    if kind == "property":
        return None
    params = item.get("parameters", {})
    if not isinstance(params, dict) or type(item.get("writable", True)) is not bool:
        return "invalid WB command"
    switch = (item.get("type") == "devices.capabilities.on_off" and channel["type"] == "switch"
              and params.get("instance", "on") == "on")
    if item.get("writable") is False:
        return None if switch else "invalid WB state binding"
    if not channel["command_supported"]:
        return "read-only source"
    if switch:
        return None
    bounds = params.get("range")
    if (item.get("type") == "devices.capabilities.range" and channel["type"] == "range"
            and isinstance(bounds, dict)
            and all(type(bounds.get(k)) in (int, float) for k in ("min", "max", "precision"))
            and params.get("instance") == "brightness" and "range_scale" not in item
            and not item.get("carel_family") and bounds["min"] == channel["min"]
            and bounds["max"] == channel["max"] and bounds["precision"] in (1, channel["scale"])):
        return None
    return "incompatible WB command"


def _same_receiver(saved, current):
    return (isinstance(saved, dict) and type(saved.get("serial")) is int
            and isinstance(saved.get("template"), str) and saved == current)


def command_error(item, channel):
    """Check a stored command. Missing hardware never downgrades to external MQTT."""
    if channel is None and "wb_binding" not in item:
        return ""
    if (not channel or not channel.get("command_supported") or item.get("writable") is False
            or not _same_receiver(item.get("wb_binding"), channel.get("wb_binding"))):
        return "WB binding unavailable or changed"
    return binding_error(item, "capability", channel) or ""


def prepare_item(item, kind, channel):
    """Validate the chosen snapshot and store only the authoritative receiver."""
    rebind = item.get("wb_rebind", False)
    if type(rebind) is not bool:
        return None, "invalid WB rebind"
    if channel is not None:
        error = binding_error(item, kind, channel)
        if error:
            return None, error
    if "wb_rebind" in item:
        item = dict(item)
        del item["wb_rebind"]
    if channel is not None and kind == "capability" and item.get("writable") is not False:
        stamp = channel["wb_binding"]
        if (rebind or "wb_binding" in item or "gear" in stamp) and not _same_receiver(item.get("wb_binding"), stamp):
            return None, "WB receiver changed since selection"
        return dict(item, wb_binding=dict(stamp)), None
    if "wb_binding" in item:
        return None, "WB binding unavailable or changed"
    return item, None


def replacement_error(stored, request, cleaned):
    """Enforce continuity under the devices lock, even if a client drops the stamp."""
    previous = stored.get("capabilities")
    previous = [cap for cap in previous if isinstance(cap, dict)] if isinstance(previous, list) else []
    for raw, new in zip(request.get("capabilities") or (), cleaned.get("capabilities") or ()):
        if new.get("writable") is False:
            continue
        same_topic = [cap for cap in previous if cap.get("mqtt") == new["mqtt"]]
        marked = [cap for cap in same_topic if "wb_binding" in cap]
        if "wb_binding" in new:
            if raw.get("wb_rebind") is True:
                continue
            if (len(same_topic) != 1 or len(marked) != 1
                    or not _same_receiver(marked[0]["wb_binding"], new["wb_binding"])):
                return "select the WB channel again"
        elif marked:
            return "WB binding unavailable or changed"
    return None


def scenario_sources(doc):
    """Only an explicit read-only switch can identify a button.

    A write temporarily masked by the receiver guard must not become a trigger.
    """
    sources = {}
    for dev in doc.get("devices") or ():
        if not isinstance(dev, dict) or not dev.get("id"):
            continue
        switches = [item for item in dev.get("capabilities") or () if isinstance(item, dict)
                    and item.get("type") == "devices.capabilities.on_off"]
        if len(switches) != 1:
            continue
        item = switches[0]
        params = item.get("parameters", {})
        if (item.get("writable") is False and "wb_binding" not in item
                and isinstance(params, dict) and params.get("instance", "on") == "on"
                and isinstance(item.get("mqtt"), str)):
            sources[str(dev["id"])] = item["mqtt"]
    return sources


def scenario_inputs(topic, lookup):
    """Export an active physical button name only in the Rules grammar."""
    channel = lookup(topic)
    if not channel or not channel.get("physical_input") or channel.get("topic") != topic:
        return []
    directory = str(_BRIDGE.parent / "sa02m-rules")
    if directory not in sys.path:
        sys.path.insert(0, directory)
    try:
        from sa02m_rules.wb import button
    except ImportError:
        return []
    tag = channel["tag"]
    return [tag] if button(tag) == (tag, "") else []
