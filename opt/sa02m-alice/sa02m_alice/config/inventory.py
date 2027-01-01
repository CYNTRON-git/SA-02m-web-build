"""Structured MQTT inventory for the Alice binding picker (offline-capable).

`topics.py` answers "which topic strings may be bound"; this module answers
"which device is that, and which of its channels is this" — the shape the
picker needs to group by COM port → module → DI/DO/AI/AO.

Two facts a flat topic list could not carry, both found on bench 1.135:

1. A `type: mr02m` yaml entry may carry no `channels` block at all
   (`mr02m-COM3-10`), so the yaml expansion offered ONE topic (`mcu_temp`) for
   a module with 6 DO and 8 DI. The module's channel counts are a property of
   its `module_type`, not of the yaml author's diligence — so the counts come
   from the type table here.
2. The yaml `module_type` can be plain wrong (`mr02m-COM3-10` says 2 / 16DO;
   the module answers 6DO8DI at register 0). The bridge's autodetect is the
   authority — it is what the module itself reports — so a detected type
   overrides the yaml one and the answer says which of the two it used
   (`model_source`). Never written back to yaml: never-widen.

`list_mqtt_topics()` in topics.py is a projection of this inventory, so the two
can not disagree about what is bindable.
"""

from __future__ import annotations

from functools import cache, partial
import json
import os
import re
import stat
from typing import Any, Dict, List, Optional, Tuple

from ..common.config_store import file_fingerprint
from . import bridge_families, wb_inventory, zigbee
from .bridge_roster import picker_id

# Channel groups, in the order the picker renders them. `other` holds the
# named controls of the non-modular device families (DTV sensors, Carel unit
# controls, an LED driver): real channels with no DI/DO/AI/AO number.
CHANNEL_GROUPS = ("di", "do", "ai", "ao", "other", "diag")

# MR-02m module type → (do, di, ao, ai) channel counts, and the count-first
# product signature. Conscious duplication of MR02M_MODULE_TYPES /
# MR02M_TYPE_NAMES in opt/sa02m-modbus-mqtt/bridge_mr02m_map.py — the alice
# package is deployed as its own root-owned tree and cannot import the bridge
# at runtime (the same constraint as topics.CAREL_CONTROLS). Drift is not
# cheap here (a wrong count hides real channels from the picker), so the copy
# is pinned equal to that home by tests/test_inventory.py, which reads the
# bridge file as text.
MR02M_MODULE_TYPES: Dict[int, Tuple[int, int, int, int]] = {
    1:  (6,  8,  0,  0),
    2:  (16, 0,  0,  0),
    3:  (0,  0,  12, 0),
    4:  (6,  0,  0,  0),
    5:  (0,  14, 0,  0),
    6:  (0,  0,  6,  6),
    7:  (0,  0,  0,  12),
    8:  (4,  6,  0,  0),
    9:  (0,  0,  0,  0),
    10: (0,  10, 0,  0),
    11: (6,  5,  2,  0),
    12: (0,  0,  2,  6),
    15: (4,  6,  4,  0),
}
MR02M_TYPE_NAMES: Dict[int, str] = {
    1: "6DO8DI", 2: "16DO", 3: "12AO", 4: "6DO", 5: "14DI",
    6: "6AI6AO", 7: "12AI", 8: "4DO6DI", 9: "TENZO2",
    10: "10DIcon", 11: "6DO5DI2AO", 12: "6AI2AO", 15: "4TO6DI",
}
# Russian signature shown next to the latin one (as in the MQTT tab's
# mr02mTypeLabelRu — one wording for both tabs).
MR02M_TYPE_LABELS_RU: Dict[int, str] = {
    1: "6ДО 8ДИ", 2: "16ДО", 3: "12АО", 4: "6ДО", 5: "14ДИ",
    6: "6АИ 6АО", 7: "12АИ", 8: "4ДО 6ДИ", 9: "Тензо 2",
    10: "10ДИ", 11: "6ДО 5ДИ 2АО", 12: "6АИ 2АО", 15: "4ТО 6ДИ",
}

# Per-module diagnostics every MR-02m publishes (bridge MR02M_SYS_CONTROLS).
# Collapsed in the picker: bindable, but never what the operator came for.
MR02M_DIAG: Tuple[Tuple[str, str], ...] = (
    ("mcu_temp", "Температура МК"),
    ("uptime_s", "Время работы"),
    ("op_days", "Наработка"),
    ("mcu_vdd", "Питание МК"),
    ("mcu_ram_free", "ОЗУ свободно"),
    ("mcu_ram_used", "ОЗУ занято"),
    ("reset_reason", "Причина перезагрузки"),
    ("serial", "Серийный номер"),
    ("fw_updates", "Счётчик обновлений FW"),
)

# DI sub-channels: the pulse counter every DI carries, plus the press counters
# a DI in «Кнопка» mode carries (bridge _PRESS_CONTROLS). The press ones exist
# only in that mode, so they are offered only when the live cache shows them.
DI_COUNT_SUFFIX = "count"
DI_PRESS_SUFFIXES = ("short", "long", "double")
DI_SUB_TITLES = {
    "count": "счётчик импульсов",
    "short": "короткие нажатия",
    "long": "длинные нажатия",
    "double": "двойные нажатия",
}

# Writable controls of the named-control families. `rw` only drives a badge
# and the «recommended» hint — a wrong entry costs a hint, not a binding.
# The board's own four controls, named as the operator knows them (the other
# families' controls keep their published names — there is no offline source
# of Russian titles for them, and inventing one would drift from the tab).
CONTROLLER_TITLES = {
    "do": "Дискретный выход",
    "beeper": "Пищалка контроллера",
    "alarm_led": "Светодиод «Авария»",
    "temp_c": "Температура платы",
}

CAREL_WRITABLE = frozenset({
    "unit_on", "setpoint", "setpoint_summer", "net_enable", "sys_mode",
    "fan_supply", "fan_exhaust", "fan_step", "alarm_reset",
})
DTV_WRITABLE = frozenset({"buzzer", "leds"})
CONTROLLER_WRITABLE = frozenset({"do", "beeper", "alarm_led"})

# The LED driver's controls (bridge `type: led`), in the order sa02m_led
# publishes them, and the writable subset (`readonly=False` there — the names
# the bridge subscribes to `<control>/on`). Same conscious duplication as the
# MR-02m tables: the one home is opt/sa02m-led/sa02m_led/controls.py, which
# this package cannot import at runtime, so the copy is pinned equal to it by
# tests/test_inventory.py. The picker also offers these channels when an LED
# has no live cache and its YAML entry omits the `controls` block.
LED_CONTROLS = (
    "power", "play_state", "brightness", "effect", "effect_group", "speed",
    "scene_source", "color", "white", "pwm_mode", "text", "led_count",
    "led_type", "line_mode", "text_lines", "vled", "temperature", "temperature_source",
    "di_1", "di_2", "di_3", "di_4", "ocp_r", "ocp_g", "ocp_b", "ocp_w",
)
LED_WRITABLE = frozenset({
    "power", "brightness", "effect", "speed", "scene_source", "color",
    "white", "text",
})
LED_READONLY = frozenset(LED_CONTROLS) - LED_WRITABLE

# Home Connect appliances (docs/contracts/home-connect.md §6, inventory.json):
# the file is written by another uid (`sa02m-homeconnect`), so it is read
# bounded and validated at this boundary — topic strings are built only from a
# validated `hc-` id and a name from the table below, never from other file
# strings. Absent/unreadable/oversize ⇒ no HC entries, never an error.
HC_INVENTORY_ENV = "SA02M_HOMECONNECT_INVENTORY"
HC_INVENTORY_DEFAULT = "/run/sa02m-homeconnect/inventory.json"
HC_INVENTORY_MAX_BYTES = 65536
# Conscious copy of sa02m_homeconnect.constants.MAX_APPLIANCES (the alice tree
# cannot import that package); pinned equal by tests/test_inventory_homeconnect.py.
HC_MAX_APPLIANCES = 32
HC_DEVICE_ID_RE = re.compile(r"^hc-[a-z0-9-]{1,61}$")
HC_NAME_MAX = 64
HC_LABEL_RE = re.compile(r"^[A-Za-z0-9 ]{1,32}$")
# The controls a consumer can carry honestly: yes/no values only. Text and
# epoch controls (`operation_state`, `active_program`, `last_event`,
# `last_event_ts`) have no Yandex or HAP type; the numeric `remaining_s` /
# `progress_pct` have no numeric binding kind in the picker yet — none of them
# is offered. Every name is
# pinned ⊆ sa02m_homeconnect.mapping.MAPPING by the test above. All read-only
# (the Home Connect client publishes no `/on`, home-connect.md «RO»).
HC_BINDABLE_CONTROLS: Tuple[Tuple[str, str, str], ...] = (
    ("door_open", "Дверь открыта", "other"),
    ("running", "Работает", "other"),
    ("finished", "Программа завершена", "other"),
    ("power_on", "Включён", "other"),
    ("remote_start_allowed", "Разрешён удалённый старт", "other"),
    ("remote_control_active", "Удалённое управление", "other"),
    ("local_control_active", "Местное управление", "other"),
    ("connected", "На связи", "diag"),
)
HC_CONTROL_TITLES: Dict[str, str] = {name: title for name, title, _g in HC_BINDABLE_CONTROLS}

# The on-board audio recorder (docs/contracts/audio-recorder.md §2, §22): its
# one bindable control is the light-music switch — `light_music/on` takes
# `1`/`0`, the state is retained `0`/`1`, so an `on_off` binding carries it
# honestly. Nothing else of the recorder is offered (`record` stays reachable
# from scenarios, not the picker). Conscious copy of sa02m_audio.constants (DEVICE_ID,
# the switch row, the conf path — this tree cannot import that package),
# pinned equal by tests/test_inventory_audio.py.
AUDIO_DEVICE_ID = "sa02m-audio"
AUDIO_CONTROLS: Tuple[Tuple[str, str], ...] = (
    ("light_music", "Светомузыка"),
)
AUDIO_WRITABLE = frozenset({"light_music"})
# Installed ⇔ the package's seeded conf exists (scripts/15-audio.sh seeds it on
# every install, enabled or not). Presence only — the file is never opened.
AUDIO_ETC_ENV = "SA02M_AUDIO_ETC"
AUDIO_ETC_DEFAULT = "/etc/sa02m-audio"
AUDIO_CONF_BASENAME = "sa02m-audio.conf"

LIVE_CACHE_DIR_ENV = "SA02M_MQTT_LIVE_CACHE"
LIVE_CACHE_DIR_DEFAULT = "/run/sa02m-modbus-mqtt"
ROSTER_BASENAME = "_roster.json"

_CH_TAG_RE = re.compile(r"^(di|do|ai|ao)_(\d+)$")


def _live_dir() -> str:
    return os.environ.get(LIVE_CACHE_DIR_ENV) or LIVE_CACHE_DIR_DEFAULT


def _read_json(path: str) -> Any:
    def open_regular(name, flags):
        return os.open(name, flags | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0))

    try:
        with open(path, encoding="utf-8", opener=open_regular) as fh:
            if not stat.S_ISREG(os.fstat(fh.fileno()).st_mode):
                return None
            return json.load(fh)
    except (OSError, ValueError):
        return None


def live_cache_rows(device_ids, directory=None) -> dict:
    """Find the selected live records by producer identity, using only direct children."""
    wanted = {mid for mid in device_ids if mid}
    rows = {}
    if not wanted:
        return rows
    try:
        with os.scandir(directory or _live_dir()) as entries:
            for entry in entries:
                name = entry.name
                if (not name.endswith(".json") or name == ROSTER_BASENAME
                        or name.endswith((".profile.json", ".events.json"))
                        or not entry.is_file(follow_symlinks=False)):
                    continue
                stem = name[:-5]
                encoded = bool(re.fullmatch(r"@[0-9a-f]{64}", stem))
                if not encoded and stem not in wanted:
                    continue
                data = _read_json(entry.path)
                if isinstance(data, dict):
                    mid = data.get("device", None if encoded else stem)
                    if type(mid) in (str, int) and str(mid) in wanted and (encoded or str(mid) == stem):
                        rows[str(mid)] = data
    except OSError:
        pass
    return rows


def _live_controls(device_id: str, rows=None) -> Dict[str, str]:
    """`{control: value}` from the bridge's live cache, or empty when absent."""
    if rows is None:
        rows = live_cache_rows([device_id])
    data = rows.get(device_id, {})
    controls = data.get("controls")
    if not isinstance(controls, dict):
        return {}
    return {str(k): ("" if v is None else str(v)) for k, v in controls.items()}


def mr02m_type_code(value: Any) -> Optional[int]:
    """A module type code from a code, a signature (`6DO8DI`) or a digit string."""
    if value is None or isinstance(value, bool):
        return None
    if isinstance(value, int):
        return value if value in MR02M_MODULE_TYPES else None
    text = str(value).strip()
    if not text:
        return None
    if text.isdigit():
        code = int(text)
        return code if code in MR02M_MODULE_TYPES else None
    key = text.upper().replace(" ", "").replace("-", "").replace("_", "")
    for code, name in MR02M_TYPE_NAMES.items():
        if name.upper() == key:
            return code
    return None


def _roster_rows() -> List[Dict[str, Any]]:
    data = _read_json(os.path.join(_live_dir(), ROSTER_BASENAME))
    if not isinstance(data, dict):
        return []
    rows = data.get("devices")
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def _com_key(port: Any) -> str:
    """`/dev/COM3` → `COM3` (the label every tab shows)."""
    text = str(port or "").rstrip("/")
    return os.path.basename(text) or text


def _roster_type_code(port: str, address: Any) -> Optional[int]:
    for row in _roster_rows():
        if _com_key(row.get("port")) != port:
            continue
        try:
            if int(row.get("addr", -1)) != int(address):
                continue
        except (TypeError, ValueError):
            continue
        code = mr02m_type_code(row.get("module_type"))
        if code is None:
            code = mr02m_type_code(row.get("model"))
        return code
    return None


def _channel(tag: str, device_id: str, title: str, rw: str,
             enabled: bool = True) -> Dict[str, Any]:
    return {
        "tag": tag,
        "topic": "/devices/%s/controls/%s" % (device_id, tag),
        "title": title,
        "rw": rw,
        "enabled": bool(enabled),
        "sub": [],
    }


def _empty_groups() -> Dict[str, List[Dict[str, Any]]]:
    return {group: [] for group in CHANNEL_GROUPS}


def _yaml_channel_cfg(dev: Dict[str, Any], kind: str) -> Dict[int, Dict[str, Any]]:
    """`{ch: entry}` for one kind of the yaml `channels` block."""
    out: Dict[int, Dict[str, Any]] = {}
    channels = dev.get("channels")
    if not isinstance(channels, dict):
        return out
    for key, chans in channels.items():
        if str(key).strip().lower() != kind or not isinstance(chans, list):
            continue
        for entry in chans:
            if not isinstance(entry, dict):
                continue
            try:
                num = int(entry.get("ch"))
            except (TypeError, ValueError):
                continue
            out[num] = entry
    return out


def _ch_title(entry: Optional[Dict[str, Any]], default: str) -> str:
    if isinstance(entry, dict):
        for key in ("label", "title", "name"):
            text = str(entry.get(key) or "").strip()
            if text:
                return text
    return default


def _mr02m_channels(dev: Dict[str, Any], device_id: str, code: Optional[int],
                    live: Dict[str, str]) -> Dict[str, List[Dict[str, Any]]]:
    groups = _empty_groups()
    counts = MR02M_MODULE_TYPES.get(code or 0, (0, 0, 0, 0))
    per_kind = {"do": counts[0], "di": counts[1], "ao": counts[2], "ai": counts[3]}
    for kind in ("di", "do", "ai", "ao"):
        cfg = _yaml_channel_cfg(dev, kind)
        # The union of "what the module has" and "what the yaml names": a yaml
        # entry beyond the type's count is the author's own claim and is kept
        # (a mistyped module_type must not hide a configured channel either).
        numbers = sorted(set(range(1, per_kind[kind] + 1)) | set(cfg.keys()))
        rw = "rw" if kind in ("do", "ao") else "r"
        for num in numbers:
            entry = cfg.get(num)
            tag = "%s_%d" % (kind, num)
            ch = _channel(
                tag, device_id,
                _ch_title(entry, "%s%d" % (kind.upper(), num)), rw,
                enabled=not (isinstance(entry, dict) and entry.get("enabled") is False),
            )
            if kind == "di":
                ch["sub"] = _di_sub_channels(device_id, num, ch["title"], live)
            groups[kind].append(ch)
    for tag, title in MR02M_DIAG:
        groups["diag"].append(_channel(tag, device_id, title, "r"))
    return groups


def _di_sub_channels(device_id: str, num: int, di_title: str,
                     live: Dict[str, str]) -> List[Dict[str, Any]]:
    subs = [_channel("di_%d_%s" % (num, DI_COUNT_SUFFIX), device_id,
                     "%s: %s" % (di_title, DI_SUB_TITLES[DI_COUNT_SUFFIX]), "r")]
    for suffix in DI_PRESS_SUFFIXES:
        tag = "di_%d_%s" % (num, suffix)
        # Published only while the channel is in «Кнопка» mode — offering it
        # otherwise would bind a topic the module never serves.
        if tag in live:
            subs.append(_channel(tag, device_id,
                                 "%s: %s" % (di_title, DI_SUB_TITLES[suffix]), "r"))
    return subs


def _named_channels(device_id: str, names: List[str], writable: frozenset,
                    titles: Optional[Dict[str, str]] = None
                    ) -> Dict[str, List[Dict[str, Any]]]:
    """Group a family's named controls, keeping `<kind>_<n>` tags in their group."""
    groups = _empty_groups()
    for name in names:
        match = _CH_TAG_RE.match(name)
        if match:
            kind, num = match.group(1), int(match.group(2))
            rw = "rw" if kind in ("do", "ao") else "r"
            groups[kind].append(
                _channel(name, device_id, "%s%d" % (kind.upper(), num), rw))
            continue
        group = "diag" if name in ("mcu_temp", "uptime_s", "asic_temp") else "other"
        groups[group].append(_channel(
            name, device_id, (titles or {}).get(name, name),
            "rw" if name in writable else "r"))
    for kind in ("di", "do", "ai", "ao"):
        groups[kind].sort(key=lambda ch: int(_CH_TAG_RE.match(ch["tag"]).group(2)))
    return groups


def _yaml_controls(dev: Dict[str, Any]) -> List[str]:
    """The explicit `controls` / `Channels` names of a yaml entry, if any."""
    controls = dev.get("controls") or dev.get("Channels") or []
    out: List[str] = []
    if isinstance(controls, dict):
        out = [str(k) for k in controls.keys()]
    elif isinstance(controls, list):
        for item in controls:
            if isinstance(item, str) and item:
                out.append(item)
            elif isinstance(item, dict):
                name = item.get("name") or item.get("id")
                if name:
                    out.append(str(name))
    return out


def _bridge_yaml():
    from . import topics
    for path in topics.YAML_CANDIDATES:
        path = os.path.abspath(path)
        if os.path.isfile(path):
            doc = topics._load_yaml(path)
            return (doc, path) if isinstance(doc, dict) else (None, None)
    return None, None


def bridge_config_fingerprint(*, include_live=True):
    from . import topics
    paths = (*topics.YAML_CANDIDATES, bridge_families.INDEX, bridge_families.PRODUCER)
    files = tuple(file_fingerprint(p) for p in paths)
    return files + (wb_inventory.availability_revision(),) if include_live else files


def led_readonly_source(*, follow_changes=False):
    """Protect LED telemetry and verify WB receiver identity on every command."""
    from . import topics
    families = {}
    wb_channel = wb_inventory.binding_source(follow_changes=follow_changes)
    unavailable = False
    previous_files = None
    retry = False

    def refresh():
        nonlocal families, unavailable, previous_files, retry
        files = bridge_config_fingerprint(include_live=False) if follow_changes else ()
        if files != previous_files or retry:
            updated, unavailable = bridge_families.load_families(topics.YAML_CANDIDATES, wb_channel.load_yaml)
            families = bridge_families.merge_families(families, updated)
            # A failed live read can be repaired in place with identical stat fields.
            retry = follow_changes and updated is None
            previous_files = files
        return files, retry, unavailable

    def wb_command_error(capability):
        return wb_inventory.command_error(capability, wb_channel(capability.get("mqtt")))

    def readonly(topic, *, capability=None, _channel=wb_channel, _refresh=refresh):
        path = str(topic or "").strip()
        mid, tag = zigbee.split(path)
        if mid:
            return not zigbee.writable(mid, tag)
        # A WB control can share a name with an LED reading (e.g. di_1).
        # Classify by the registered owner before looking at control names.
        channel = _channel(path)
        if capability is not None and (channel is not None or "wb_binding" in capability):
            return bool(wb_inventory.command_error(capability, channel))
        if channel is not None:
            return not channel.get("command_supported")
        if not path.startswith("/devices/"):
            return False
        # A legacy manual binding may name the command address itself. The
        # driver still has no setter for that reading, including under an alias.
        device_id, _, control = path[len("/devices/"):].rpartition("/controls/")
        if not device_id or control.removesuffix("/on") not in LED_READONLY:
            return False
        _refresh()
        # A restricted consumer may briefly see the new YAML before its
        # sanitized index. Do not acknowledge a diagnostic write in that gap.
        if unavailable:
            return True
        if device_id in families:
            return families[device_id]
        match = re.fullmatch(r"led-COM[1-5]-([1-9][0-9]{0,2})", device_id)
        return bool(match and int(match[1]) <= 247)

    def for_catalogue():
        # Share the family decision only across this catalogue. Commands keep
        # using the live guard, including retries after an unreadable roster.
        return partial(readonly, _channel=wb_channel.for_catalogue(), _refresh=cache(refresh))

    readonly.for_catalogue = for_catalogue
    readonly.wb_channel = wb_channel
    readonly.wb_command_error = wb_command_error
    readonly.refresh = refresh
    return readonly


def _mr02m_model(dev: Dict[str, Any], device_id: str,
                 live: Dict[str, str]) -> Tuple[Optional[int], str]:
    """(effective type code, `detected` | `yaml` | ``) — detected wins."""
    yaml_code = mr02m_type_code(dev.get("module_type"))
    detected = mr02m_type_code(live.get("module_type"))
    if detected is None:
        detected = _roster_type_code(_com_key(dev.get("port")), dev.get("address"))
        # The roster is written FROM the yaml, so it only carries news when it
        # disagrees with it; equal values say nothing about the real module.
        if detected is not None and detected == yaml_code:
            detected = None
    if detected is not None:
        return detected, "detected"
    if yaml_code is not None:
        return yaml_code, "yaml"
    return None, ""


def _device_entry(dev: Dict[str, Any], live_rows=None) -> Optional[Dict[str, Any]]:
    device_id = picker_id(dev)
    if not device_id:
        return None
    dtype = str(dev.get("type") or "").strip().lower()
    port = _com_key(dev.get("port"))
    address = dev.get("address")
    if address is None:
        address = dev.get("addr")
    live = _live_controls(device_id, live_rows)
    explicit = _yaml_controls(dev)
    entry: Dict[str, Any] = {
        "id": device_id,
        "name": str(dev.get("name") or "").strip(),
        "type": dtype,
        "model": "",
        "model_ru": "",
        "model_source": "",
        "yaml_model": "",
        "port": port,
        "address": address,
        "channels": _empty_groups(),
    }
    if dtype == "led":
        entry["model"] = "LED"
        entry["channels"] = _named_channels(device_id, explicit or list(LED_CONTROLS), LED_WRITABLE)
        for channels in entry["channels"].values():
            for channel in channels:
                if channel["tag"] in LED_READONLY:
                    channel["command_supported"] = False
        return entry
    if explicit:
        # An explicit `controls` list is the author's own inventory and is
        # never second-guessed — the same rule the flat expansion follows.
        entry["channels"] = _named_channels(device_id, explicit, DTV_WRITABLE | CAREL_WRITABLE)
        if dtype == "mr02m":
            code = mr02m_type_code(dev.get("module_type"))
            entry["model"] = MR02M_TYPE_NAMES.get(code or 0, "")
            entry["model_ru"] = MR02M_TYPE_LABELS_RU.get(code or 0, "")
        return entry
    if dtype == "mr02m":
        code, source = _mr02m_model(dev, device_id, live)
        yaml_code = mr02m_type_code(dev.get("module_type"))
        entry["model"] = MR02M_TYPE_NAMES.get(code or 0, "")
        entry["model_ru"] = MR02M_TYPE_LABELS_RU.get(code or 0, "")
        entry["model_source"] = source
        entry["yaml_model"] = MR02M_TYPE_NAMES.get(yaml_code or 0, "")
        entry["channels"] = _mr02m_channels(dev, device_id, code, live)
        return entry
    if dtype == "dtv":
        # Import here, not at module import: topics.py imports this module for
        # its projection, so a top-level import would be a cycle.
        from . import topics
        sensors = dev.get("sensors_present")
        names = ([s for s in sensors if isinstance(s, str) and s]
                 if isinstance(sensors, list) else list(topics.DTV_DEFAULT_CONTROLS))
        names += list(topics.DTV_ACTUATOR_CONTROLS)
        entry["model"] = "ДТВ-RS-485"
        entry["channels"] = _named_channels(device_id, names, DTV_WRITABLE)
        return entry
    if dtype == "ce02m3":
        from . import topics
        entry["model"] = "СЭ-02м-3"
        entry["channels"] = _named_channels(
            device_id, list(topics.CE02M3_CONTROLS), frozenset())
        return entry
    if dtype == "spodes":
        from . import topics
        entry["model"] = "Меркурий"
        entry["channels"] = _named_channels(
            device_id, list(topics.SPODES_CONTROLS), frozenset())
        return entry
    if dtype == "carel":
        from . import topics
        entry["model"] = "Carel"
        entry["channels"] = _named_channels(
            device_id, list(topics.CAREL_CONTROLS), CAREL_WRITABLE)
        return entry
    if live:
        # A family with no offline table (a `type: template` entry without a
        # `controls` block) is still a device the bridge polls: what it
        # publishes is the truth, so its live controls are the channel list.
        # Writability is unknown offline — `r` costs a badge, not a binding.
        names = [name for name in live if name != "module_type"]
        entry["channels"] = _named_channels(device_id, names, frozenset())
        return entry
    return None


def _controller_entry() -> Dict[str, Any]:
    from . import topics
    device_id = topics._controller_device_id()
    return {
        "id": device_id,
        "name": "Контроллер SA-02m",
        "type": "controller",
        "model": "SA-02m",
        "model_ru": "",
        "model_source": "",
        "yaml_model": "",
        "port": "",
        "address": None,
        "channels": _named_channels(
            device_id, list(topics.CONTROLLER_CONTROLS), CONTROLLER_WRITABLE,
            CONTROLLER_TITLES),
    }


def _audio_installed() -> bool:
    etc = os.environ.get(AUDIO_ETC_ENV) or AUDIO_ETC_DEFAULT
    return os.path.isfile(os.path.join(etc, AUDIO_CONF_BASENAME))


def _audio_entry() -> Optional[Dict[str, Any]]:
    """The recorder's light-music switch, or None while sa02m-audio is not
    installed (offering a topic no daemon serves binds a dead switch)."""
    if not _audio_installed():
        return None
    return {
        "id": AUDIO_DEVICE_ID,
        "name": "Запись звука",
        "type": "audio",
        "model": "",
        "model_ru": "",
        "model_source": "",
        "yaml_model": "",
        "port": "",
        "address": None,
        "channels": _named_channels(
            AUDIO_DEVICE_ID, [name for name, _t in AUDIO_CONTROLS], AUDIO_WRITABLE,
            dict(AUDIO_CONTROLS)),
    }


def _hc_inventory_path() -> str:
    return os.environ.get(HC_INVENTORY_ENV) or HC_INVENTORY_DEFAULT


def _read_hc_inventory() -> Any:
    """The parsed Home Connect inventory, or None (absent, too big, not JSON)."""
    path = _hc_inventory_path()
    try:
        if os.stat(path).st_size > HC_INVENTORY_MAX_BYTES:
            return None
        with open(path, "rb") as fh:
            # cap+1: a file growing between stat and read is still bounded.
            raw = fh.read(HC_INVENTORY_MAX_BYTES + 1)
    except OSError:
        return None
    if len(raw) > HC_INVENTORY_MAX_BYTES:
        return None
    try:
        return json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, ValueError):
        return None


def _hc_label(value: Any) -> str:
    return value if isinstance(value, str) and HC_LABEL_RE.match(value) else ""


def _homeconnect_entries() -> List[Dict[str, Any]]:
    """Picker entries for the Home Connect appliances (read-only controls).

    An appliance that is not connected is still offered: bindability is not
    liveness — the device registry shows it unreachable.
    """
    data = _read_hc_inventory()
    if not isinstance(data, dict):
        return []
    appliances = data.get("appliances")
    if not isinstance(appliances, list):
        return []
    out: List[Dict[str, Any]] = []
    seen = set()
    for app in appliances[:HC_MAX_APPLIANCES]:
        if not isinstance(app, dict):
            continue
        device_id = app.get("device_id")
        if not isinstance(device_id, str) or not HC_DEVICE_ID_RE.match(device_id) \
                or device_id in seen:
            continue
        seen.add(device_id)
        name = app.get("name")
        name = " ".join(name.split())[:HC_NAME_MAX] if isinstance(name, str) else ""
        published = app.get("controls")
        published = set(c for c in published if isinstance(c, str)) \
            if isinstance(published, list) else set()
        groups = _empty_groups()
        for control, title, group in HC_BINDABLE_CONTROLS:
            if control in published:
                groups[group].append(_channel(control, device_id, title, "r"))
        if not any(groups.values()):
            # Nothing bindable published yet (a text-only appliance, or one
            # still loading): an empty group in the picker is noise.
            continue
        brand = _hc_label(app.get("brand"))
        out.append({
            "id": device_id,
            "name": name or device_id,
            "type": "homeconnect",
            "model": "Home Connect",
            "model_ru": "",
            "model_source": "",
            "yaml_model": "",
            "brand": brand,
            "appliance_type": _hc_label(app.get("type")),
            "port": "",
            "address": None,
            "channels": groups,
        })
    return out


def _device_sort_key(entry: Dict[str, Any]) -> Tuple[int, str, int, str]:
    """Controller last, the audio recorder just before it, Home Connect
    appliances before that; the rest by COM port then address, as on the MQTT
    tab."""
    if entry.get("type") == "controller":
        return (3, "", 0, entry.get("id") or "")
    if entry.get("type") == "audio":
        return (2, "", 0, entry.get("id") or "")
    if entry.get("type") == "homeconnect":
        return (1, "", 0, entry.get("id") or "")
    try:
        address = int(entry.get("address"))
    except (TypeError, ValueError):
        address = 0
    return (0, entry.get("port") or "", address, entry.get("id") or "")


def build_mqtt_inventory() -> Dict[str, Any]:
    """Structured device/channel inventory for the picker (no gateway, no bus)."""
    doc, source = _bridge_yaml()
    devices: List[Dict[str, Any]] = []
    configured = bridge_families.yaml_devices(doc) or ()
    live_rows = live_cache_rows(picker_id(dev) for dev in configured)
    builtin = list(_homeconnect_entries())
    audio = _audio_entry()
    if audio:
        builtin.append(audio)
    builtin.append(_controller_entry())
    reserved = {picker_id(dev) for dev in configured} | {dev["id"] for dev in builtin}
    builtin.extend(zigbee.entries(reserved))
    wb = wb_inventory.catalogue(
        configured, live_rows, allow_commands=isinstance((doc or {}).get("devices"), list),
        reserved=(dev["id"] for dev in builtin))
    devices.extend(wb.values())
    for dev in configured:
        if picker_id(dev) in wb or wb_inventory.is_wb(dev):
            continue
        entry = _device_entry(dev, live_rows)
        if entry:
            devices.append(entry)
    # The board's own controls are always offered, so the picker is never empty
    # on a fresh board (the guarantee list_mqtt_topics has carried since
    # 1.0.6.22 — the topics are DERIVED from the live device id).
    devices.extend(builtin)
    devices.sort(key=_device_sort_key)
    return {
        "ok": True,
        "source": source,
        "devices": devices,
        "count": len(devices),
    }


def inventory_topics(inventory: Dict[str, Any]) -> List[str]:
    """Flat sorted topic list — every ENABLED channel and sub-channel."""
    out = set()
    for dev in inventory.get("devices") or []:
        groups = dev.get("channels") or {}
        for group in CHANNEL_GROUPS:
            for ch in groups.get(group) or []:
                if not ch.get("enabled"):
                    continue
                out.add(ch["topic"])
                for sub in ch.get("sub") or []:
                    if sub.get("enabled"):
                        out.add(sub["topic"])
    return sorted(out)
