"""MQTT-driven append of DTV / CE-02m-3 / MTDx62-MB devices into the Alice document.

One home — the same `sa02m-alice-devices.conf` the UI and both client
profiles already read. Discovery watches Wiren-style `/devices/+/meta/name`
(or `/meta/driver`); a prefix `dtv-` / `ce02m3-` that no existing binding
already maps is turned into the same property set as the live stand
(«ДТВ цех», «Анализатор фаза А/В/С»). Persist is `save_devices` — atomic,
mode/owner preserved. A second pass is a no-op.

A meta/name (or meta/driver) alone is not enough: the MQTT id must be
listed in `/etc/sa02m-modbus-mqtt.yaml`, or at least one live
`/controls/<name>` value must have arrived (not `…/meta/*`). A
`meta/name` containing `test` is ignored.
"""

from __future__ import annotations

import copy
import logging
import math
import os
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from ..common import constants as C
from ..common.config_store import devices_lock, load_devices, save_devices
from ..config import models
from ..config.topics import YAML_CANDIDATES

log = logging.getLogger("sa02m_alice.provision")

WATCH_TOPICS = (
    "/devices/+/meta/name",
    "/devices/+/meta/driver",
)

_DEVICES_PREFIX = "/devices/"
_META_RE = re.compile(r"^/devices/([^/]+)/meta/(name|driver)$")
_CONTROL_RE = re.compile(r"^/devices/([^/]+)/controls/([^/]+)$")
_ID_TAIL_RE = re.compile(r"^(?:dtv|ce02m3|spodes|mtdx62-mb)-([A-Za-z0-9]+)-(\d+)$")
_ID_ADDR_RE = re.compile(r"-(\d+)$")
_SPODES_TCP_RE = re.compile(r"^spodes-tcp-(?:[0-9]+_){3}([0-9]+)-(\d+)$")

DTV_PREFIX = "dtv-"
CE_PREFIX = "ce02m3-"
SPODES_PREFIX = "spodes-"
# The id the MQTT tab mints for the MTDx62-MB template entry (mqtt.js
# makeDeviceId / makeRtuTcpDeviceId: the template name is the prefix).
MTD_PREFIX = "mtdx62-mb-"
# Its template channels (opt/sa02m-modbus-mqtt/templates/config-mtdx62-mb.json).
_MTD_MOTION = "presence_status"
_MTD_LUX = "illuminance"

# First existing control wins per instance — live «ДТВ цех» uses BME280
# for T/RH/P and BME680 for eCO₂; a newer slave may publish BME680 for all.
_DTV_FLOAT = (
    (
        "temperature",
        "unit.temperature.celsius",
        None,
        ("temp_bme680", "temp_bme280", "temp_hdc1080", "temp_mcp9808", "temp_ds18b20", "temp_ext"),
    ),
    (
        "humidity",
        "unit.percent",
        None,
        ("humidity_bme680", "humidity_bme280", "humidity_hdc1080"),
    ),
    (
        "pressure",
        "unit.pressure.mmhg",
        7.50062,
        ("pressure_bme680_kpa", "pressure_bme280_kpa"),
    ),
    (
        "co2_level",
        "unit.ppm",
        None,
        ("eco2_bme680", "eco2_zmod"),
    ),
    (
        "tvoc",
        "unit.density.mcg_m3",
        1000.0,
        ("tvoc_zmod",),
    ),
)
_DTV_MOTION = ("presence",)
_DTV_DISTANCE = ("detect_distance", "moving_distance")

_CE_PHASES = (
    ("a", "А"),
    ("b", "В"),
    ("c", "С"),
)
_CE_ENERGY_SCALE = 0.001
_SETTLE_S = 1.0


def mqtt_id_from_meta_topic(topic: str) -> Optional[str]:
    """`/devices/<id>/meta/name|driver` → `<id>`, else None."""
    m = _META_RE.match(topic or "")
    return m.group(1) if m else None


def is_dtv_id(mqtt_id: str) -> bool:
    return bool(mqtt_id) and mqtt_id.startswith(DTV_PREFIX)


def is_ce_id(mqtt_id: str) -> bool:
    return bool(mqtt_id) and mqtt_id.startswith(CE_PREFIX)


def is_spodes_id(mqtt_id: str) -> bool:
    return bool(mqtt_id) and mqtt_id.startswith(SPODES_PREFIX)


def is_mtd_id(mqtt_id: str) -> bool:
    return bool(mqtt_id) and mqtt_id.startswith(MTD_PREFIX)


def mapped_mqtt_ids(doc: Dict[str, Any]) -> Set[str]:
    """MQTT device ids already referenced by any capability or property."""
    out: Set[str] = set()
    for dev in doc.get("devices") or []:
        if not isinstance(dev, dict):
            continue
        for key in ("properties", "capabilities"):
            for item in dev.get(key) or []:
                if not isinstance(item, dict):
                    continue
                mqtt = str(item.get("mqtt") or "")
                if not mqtt.startswith(_DEVICES_PREFIX):
                    continue
                rest = mqtt[len(_DEVICES_PREFIX) :]
                mid, _sep, _tail = rest.partition("/")
                if mid:
                    out.add(mid)
    return out


def already_mapped(doc: Dict[str, Any], mqtt_id: str) -> bool:
    return mqtt_id in mapped_mqtt_ids(doc)


def is_test_meta_name(payload: Optional[str]) -> bool:
    """True when `meta/name` contains `test` (case-insensitive). Extra belt."""
    return "test" in (payload or "").lower()


def mqtt_ids_from_yaml_doc(doc: Any) -> Set[str]:
    """Explicit `id` keys from a parsed bridge yaml document."""
    out: Set[str] = set()
    if not isinstance(doc, dict):
        return out
    devices = doc.get("devices") or doc.get("Devices") or []
    if isinstance(devices, dict):
        for key, raw in devices.items():
            if key:
                out.add(str(key))
            if isinstance(raw, dict):
                did = str(raw.get("id") or "").strip()
                if did:
                    out.add(did)
        return out
    if not isinstance(devices, list):
        return out
    for dev in devices:
        if not isinstance(dev, dict):
            continue
        did = str(dev.get("id") or "").strip()
        if did:
            out.add(did)
    return out


def yaml_mqtt_ids(path: Optional[str] = None) -> Set[str]:
    """MQTT device ids listed in the bridge yaml. Empty if unreadable."""
    paths: Tuple[str, ...]
    if path:
        paths = (path,)
    else:
        paths = tuple(p for p in YAML_CANDIDATES if p)
    try:
        import yaml  # type: ignore
    except ImportError:
        return set()
    for raw in paths:
        ap = os.path.abspath(raw)
        if not os.path.isfile(ap):
            continue
        try:
            with open(ap, encoding="utf-8") as fh:
                doc = yaml.safe_load(fh)
        except (OSError, Exception):
            continue
        ids = mqtt_ids_from_yaml_doc(doc)
        if ids:
            return ids
    return set()


def live_control_names(mqtt_id: str, present: Optional[Iterable[str]]) -> Set[str]:
    """Control names from live `/controls/<name>` topics; empty if unknown.

    `present is None` means no live evidence (the old meta-only path).
    Names that look like `meta` are dropped so a `/meta/*` topic cannot pass.
    """
    if present is None:
        return set()
    names = _present_names(mqtt_id, present) or set()
    return {n for n in names if n and n != "meta" and not n.startswith("meta/")}


def may_provision(
    mqtt_id: str,
    present_topics: Optional[Iterable[str]] = None,
    *,
    meta_name: Optional[str] = None,
    yaml_ids: Optional[Iterable[str]] = None,
) -> bool:
    """Yaml row or at least one live control; `test` in meta/name vetoes."""
    if not mqtt_id or is_test_meta_name(meta_name):
        return False
    in_yaml = mqtt_id in set(yaml_ids or ())
    return in_yaml or bool(live_control_names(mqtt_id, present_topics))


def _control_name(topic_or_name: str, mqtt_id: str) -> str:
    prefix = "/devices/%s/controls/" % mqtt_id
    if topic_or_name.startswith(prefix):
        rest = topic_or_name[len(prefix) :]
        return rest.split("/", 1)[0]
    if "/" not in topic_or_name:
        return topic_or_name
    return ""


def _present_names(mqtt_id: str, present: Optional[Iterable[str]]) -> Optional[Set[str]]:
    if present is None:
        return None
    return {_control_name(t, mqtt_id) for t in present if _control_name(t, mqtt_id)}


def _has(names: Optional[Set[str]], control: str) -> bool:
    return names is None or control in names


def _float_prop(
    mqtt_id: str, control: str, instance: str, unit: str, scale: Optional[float]
) -> Dict[str, Any]:
    item: Dict[str, Any] = {
        "type": "devices.properties.float",
        "mqtt": "/devices/%s/controls/%s" % (mqtt_id, control),
        "retrievable": True,
        "reportable": True,
        "parameters": {"instance": instance, "unit": unit},
    }
    if scale is not None:
        item["scale"] = scale
    return item


def _motion_prop(mqtt_id: str, control: str) -> Dict[str, Any]:
    return {
        "type": "devices.properties.event",
        "mqtt": "/devices/%s/controls/%s" % (mqtt_id, control),
        "retrievable": True,
        "reportable": True,
        "parameters": {
            "instance": "motion",
            "events": [{"value": "detected"}, {"value": "not_detected"}],
        },
    }


def _id_label(mqtt_id: str) -> str:
    m = _ID_TAIL_RE.match(mqtt_id or "")
    if not m:
        return mqtt_id.replace("-", " ")
    return "%s %s" % (m.group(1), m.group(2))


def dtv_name(mqtt_id: str) -> str:
    """Yandex-web-safe (≤25, no punctuation): «ДТВ COM9 99»."""
    return "ДТВ %s" % _id_label(mqtt_id)


def ce_name(mqtt_id: str, phase_letter: str) -> str:
    """Yandex-web-safe: «Анализатор COM9 99 А»."""
    return "Анализатор %s %s" % (_id_label(mqtt_id), phase_letter)


def mtd_name(mqtt_id: str) -> str:
    """Yandex-web-safe (≤25): «Присутствие COM3 20» from an RS-485 id,
    «Присутствие 20» from any other form (Modbus TCP: host and port would
    not fit)."""
    m = _ID_TAIL_RE.match(mqtt_id or "")
    if m:
        name = "Присутствие %s %s" % (m.group(1), m.group(2))
        if len(name) <= 25:
            return name
    tail = _ID_ADDR_RE.search(mqtt_id or "")
    return "Присутствие %s" % (tail.group(1) if tail else "MTD")


def spodes_name(mqtt_id: str, phase_letter: str) -> str:
    """Yandex-web-safe (≤25): «Меркурий COM2 17 А»."""
    tcp = _SPODES_TCP_RE.match(mqtt_id or "")
    label = "%s %s" % (tcp.group(1), tcp.group(2)) if tcp else _id_label(mqtt_id)
    return "Меркурий %s %s" % (label, phase_letter)


def dtv_properties(mqtt_id: str, present: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    names = _present_names(mqtt_id, present)
    props: List[Dict[str, Any]] = []
    for instance, unit, scale, candidates in _DTV_FLOAT:
        for control in candidates:
            if _has(names, control):
                props.append(_float_prop(mqtt_id, control, instance, unit, scale))
                break
    for control in _DTV_MOTION:
        if _has(names, control):
            props.append(_motion_prop(mqtt_id, control))
            distance = _distance_prop(mqtt_id, present)
            if distance is not None:
                props.append(distance)
            break
    return props


def ce_devices(
    mqtt_id: str,
    present: Optional[Iterable[str]] = None,
    name_fn: Optional[Callable[[str, str], str]] = None,
) -> List[Dict[str, Any]]:
    namer = name_fn or ce_name
    names = _present_names(mqtt_id, present)
    per_phase = all(_has(names, "energy_active_import_%s" % ph) for ph, _letter in _CE_PHASES)
    total = _has(names, "energy_active_import")
    out: List[Dict[str, Any]] = []
    for ph, letter in _CE_PHASES:
        props: List[Dict[str, Any]] = []
        # Official float order on the live phase-C tile: amperage, power, voltage, meter.
        for instance, unit, control in (
            ("amperage", "unit.ampere", "current_%s" % ph),
            ("power", "unit.watt", "power_%s" % ph),
            ("voltage", "unit.volt", "voltage_%s" % ph),
        ):
            if _has(names, control):
                props.append(_float_prop(mqtt_id, control, instance, unit, None))
        energy_ctrl = None
        if per_phase:
            energy_ctrl = "energy_active_import_%s" % ph
        elif total and ph == "c":
            energy_ctrl = "energy_active_import"
        if energy_ctrl:
            props.append(
                _float_prop(
                    mqtt_id,
                    energy_ctrl,
                    "electricity_meter",
                    "unit.kilowatt_hour",
                    _CE_ENERGY_SCALE,
                )
            )
        if not props:
            continue
        out.append(
            {
                "id": models.new_id(),
                "name": namer(mqtt_id, letter),
                "type": "devices.types.smart_meter.electricity",
                "capabilities": [],
                "properties": props,
            }
        )
    return out


def spodes_devices(mqtt_id: str, present: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
    """Three electricity phases, same controls as a СЭ. No load disconnect."""
    return ce_devices(mqtt_id, present, name_fn=spodes_name)


def build_dtv(mqtt_id: str, present: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    props = dtv_properties(mqtt_id, present)
    if not props:
        return None
    return {
        "id": models.new_id(),
        "name": dtv_name(mqtt_id),
        "type": "devices.types.sensor.climate",
        "capabilities": [],
        "properties": props,
    }


def build_mtd(mqtt_id: str, present: Optional[Iterable[str]] = None) -> Optional[Dict[str, Any]]:
    """ONE presence sensor: motion from presence_status, illumination from
    illuminance when published. No presence channel → no device (a lux-only
    tile would be a light sensor, not this one)."""
    names = _present_names(mqtt_id, present)
    if not _has(names, _MTD_MOTION):
        return None
    props: List[Dict[str, Any]] = [_motion_prop(mqtt_id, _MTD_MOTION)]
    if _has(names, _MTD_LUX):
        props.append(_float_prop(mqtt_id, _MTD_LUX, "illumination", "unit.illumination.lux", None))
    if _has_mtd_distance(mqtt_id, present):
        props.append(_mtd_distance_prop(mqtt_id))
    return {
        "id": models.new_id(),
        "name": mtd_name(mqtt_id),
        "type": "devices.types.sensor.motion",
        "capabilities": [],
        "properties": props,
    }


def _has_mtd_distance(mid: str, present: Optional[Iterable[str]]) -> bool:
    # Control metadata alone is not evidence of a published distance value.
    return present is not None and any(
        topic in ("target_distance", "/devices/%s/controls/target_distance" % mid)
        for topic in present)


def _mtd_distance_prop(mid: str) -> Dict[str, Any]:
    prop = _float_prop(mid, "target_distance", "target_distance", "unit.length.meter", None)
    prop["cloud_only"] = True
    return prop


def _distance_prop(mid: str, present: Optional[Iterable[str]]) -> Optional[Dict[str, Any]]:
    if is_mtd_id(mid) and _has_mtd_distance(mid, present):
        return _mtd_distance_prop(mid)
    if is_dtv_id(mid) and present is not None:
        topics = set(present)
        for control in _DTV_DISTANCE:
            if control in topics or "/devices/%s/controls/%s" % (mid, control) in topics:
                # The DTV LD2412 publishes centimetres. The cloud reads metres.
                prop = _float_prop(mid, control, "target_distance", "unit.length.meter", 0.01)
                prop["cloud_only"] = True
                return prop
    return None


def _distance_target(doc: Dict[str, Any], mid: str) -> Optional[Dict[str, Any]]:
    """Identify one existing presence binding without replacing operator settings."""
    dtv = is_dtv_id(mid)
    if not (is_mtd_id(mid) or dtv):
        return None
    base = "/devices/%s/controls/" % mid
    controls = ("target_distance",) + (_DTV_DISTANCE if dtv else ())
    distance_topics = {base + key for key in controls}
    motion_topic = base + ("presence" if dtv else _MTD_MOTION)
    matches = []
    for dev in doc.get("devices") or []:
        if mid not in mapped_mqtt_ids({"devices": [dev]}):
            continue
        props = dev.get("properties") or []
        items = props + (dev.get("capabilities") or [])
        if any((item.get("parameters") or {}).get("instance") in controls
               or item.get("mqtt") in distance_topics for item in items):
            return None
        # One DTV may also provide a separate thermometer or buzzer. Only
        # a second presence binding makes the motion card ambiguous.
        presence = [item for item in (items if dtv else props)
                    if (item.get("parameters") or {}).get("instance") in ("motion", "presence")
                    or (dtv and item.get("mqtt") == motion_topic)]
        if presence or not dtv:
            matches.append((dev, presence))
    if len(matches) != 1:
        return None
    dev, presence = matches[0]
    types = {"devices.types.sensor.motion"}
    if dtv:
        types.update(("devices.types.sensor.climate", "devices.types.sensor"))
    if dev.get("type") not in types or mapped_mqtt_ids({"devices": [dev]}) != {mid}:
        return None
    if (len(presence) == 1 and presence[0] in (dev.get("properties") or [])
            and presence[0].get("type") == "devices.properties.event"
            and (presence[0].get("parameters") or {}).get("instance") in ("motion", "presence")
            and presence[0].get("mqtt") == motion_topic):
        return dev
    return None


def provision(
    doc: Dict[str, Any],
    mqtt_id: str,
    present_topics: Optional[Iterable[str]] = None,
    *,
    yaml_ids: Optional[Iterable[str]] = None,
    meta_name: Optional[str] = None,
) -> Tuple[Dict[str, Any], List[Dict[str, Any]]]:
    """Append devices for `mqtt_id` if that prefix is not already mapped.

    `present_topics` None is the old meta-only path and now adds nothing
    unless `mqtt_id` is in `yaml_ids` (then the full candidate set is
    used). A set/list filters to controls that exist on that slave.
    Returns (doc, changed) — `doc` is mutated; the list is empty on a no-op.
    An existing unambiguous MTD or DTV presence binding may gain its cloud distance property.
    """
    if not mqtt_id:
        return doc, []
    yids = set(yaml_ids or ())
    if not may_provision(mqtt_id, present_topics, meta_name=meta_name, yaml_ids=yids):
        return doc, []
    if already_mapped(doc, mqtt_id):
        target = _distance_target(doc, mqtt_id)
        prop = _distance_prop(mqtt_id, present_topics)
        if target is None or prop is None:
            return doc, []
        candidate = copy.deepcopy(target)
        candidate["properties"].append(prop)
        out, err = models.validate_device(candidate)
        if err or out is None:
            log.error("auto-provision rejected distance for %s: %s", mqtt_id, err)
            return doc, []
        target["properties"].append(prop)
        return doc, [target]
    present = present_topics
    if mqtt_id in yids and not live_control_names(mqtt_id, present_topics):
        present = None
    added: List[Dict[str, Any]] = []
    if is_dtv_id(mqtt_id):
        dev = build_dtv(mqtt_id, present)
        if dev:
            added.append(dev)
    elif is_ce_id(mqtt_id):
        added.extend(ce_devices(mqtt_id, present))
    elif is_spodes_id(mqtt_id):
        added.extend(spodes_devices(mqtt_id, present))
    elif is_mtd_id(mqtt_id):
        dev = build_mtd(mqtt_id, present)
        if dev:
            added.append(dev)
    if not added:
        return doc, []
    cleaned: List[Dict[str, Any]] = []
    for raw in added:
        out, err = models.validate_device(raw)
        if err or out is None:
            log.error("auto-provision rejected %s: %s", mqtt_id, err)
            return doc, []
        cleaned.append(out)
    devices = doc.setdefault("devices", [])
    if not isinstance(devices, list):
        return doc, []
    devices.extend(cleaned)
    return doc, cleaned


def commit_provision(
    mqtt_id: str,
    present_topics: Optional[Iterable[str]] = None,
    *,
    path: Optional[str] = None,
    yaml_ids: Optional[Iterable[str]] = None,
    meta_name: Optional[str] = None,
) -> List[Dict[str, Any]]:
    """Load, append if needed, persist via `save_devices`. Empty = no-op."""
    ids = set(yaml_ids) if yaml_ids is not None else yaml_mqtt_ids()
    with devices_lock(path):
        doc = load_devices(path)
        _doc, added = provision(
            doc, mqtt_id, present_topics, yaml_ids=ids, meta_name=meta_name
        )
        if not added:
            return []
        save_devices(doc, path)
    return added


class AutoProvisioner:
    """Collect meta + retained controls, then persist and ask the caller to reload.

    `note` is safe on the MQTT thread (records only). `tick` (main loop)
    commits after a 1 s settle and returns True when the document changed.
    """

    def __init__(
        self,
        *,
        load: Callable[[], Dict[str, Any]] = load_devices,
        save: Callable[[Dict[str, Any]], None] = save_devices,
        clock: Callable[[], float] = time.monotonic,
        settle_s: float = _SETTLE_S,
        yaml_ids: Optional[Callable[[], Set[str]]] = None,
        path: Optional[str] = None,
    ) -> None:
        self._load = load
        self._save = save
        self._clock = clock
        self._settle_s = float(settle_s)
        self._yaml_ids = yaml_ids if yaml_ids is not None else yaml_mqtt_ids
        # The document `load` reads, for the mtime-keyed cache below; with no
        # file behind an injected loader there is no key and no cache.
        self._path = path or C.DEVICES_CONF
        self._pending: Dict[str, Dict[str, Any]] = {}
        self._done: Set[str] = set()
        self._awaiting_distance: Set[str] = set()
        self._handoff = threading.Lock()
        self._mapped_cache: Optional[Tuple[Tuple[int, int], Set[str]]] = None

    def dtv_discovery_topics(self) -> Set[str]:
        """Restore unfinished DTV discovery when the broker lost the session."""
        # A CONNACK must not see a gap between settling a card and waiting
        # for its first distance. Repeated metadata is already gated by _done.
        with self._handoff:
            pending = self._pending.copy()
            waiting = self._awaiting_distance.copy()
        topics = {"/devices/%s/controls/+" % mid for mid in pending
                  if is_dtv_id(mid) and mid not in waiting}
        topics.update("/devices/%s/controls/%s" % (mid, control)
                      for mid in waiting for control in _DTV_DISTANCE)
        return topics

    def _document_stamp(self) -> Optional[Tuple[int, int]]:
        try:
            st = os.stat(self._path)
        except OSError:
            return None
        return (st.st_mtime_ns, st.st_size)

    def _is_mapped(self, mid: str) -> bool:
        """`already_mapped` against a cached id set keyed on the file's
        (mtime, size): `note` runs per MQTT message, and a `/etc` JSON read
        per retained `/meta/name` was the cost the audit measured. A save
        (ours or the CGI's) changes the stamp and drops the cache."""
        stamp = self._document_stamp()
        if (
            stamp is not None
            and self._mapped_cache is not None
            and self._mapped_cache[0] == stamp
        ):
            return mid in self._mapped_cache[1]
        doc = self._load()
        ids = {mid for mid in mapped_mqtt_ids(doc) if _distance_target(doc, mid) is None}
        self._mapped_cache = (stamp, ids) if stamp is not None else None
        return mid in ids

    def _record_control(self, mid: str, control: str) -> bool:
        rec = self._pending.get(mid)
        if rec is None:
            return False
        rec["last"] = self._clock()
        expired_empty = not rec["controls"] and rec["last"] - rec["first"] >= self._settle_s
        if is_dtv_id(mid) and control not in rec["controls"] and ("settled_controls" in rec or expired_empty):
            # Collect the new retained burst before selecting the card's properties.
            rec["first"] = rec["last"]
            rec.pop("settled_controls", None)
        rec["controls"].add(control)
        return True

    def note(self, topic: str, payload: str) -> Optional[str]:
        """Record a discovery message. Returns an extra topic to subscribe, or None."""
        mid = mqtt_id_from_meta_topic(topic)
        if mid:
            if not (is_dtv_id(mid) or is_ce_id(mid) or is_mtd_id(mid)):
                return None
            if mid in self._done:
                return None
            if topic.endswith("/meta/name") and is_test_meta_name(payload):
                self._done.add(mid)
                self._pending.pop(mid, None)
                return None
            # An id already pending was checked on its first message; tick()
            # re-checks against the freshly loaded document before it commits.
            if mid not in self._pending and self._is_mapped(mid):
                self._done.add(mid)
                return None
            rec = self._pending.setdefault(
                mid,
                {
                    "controls": set(),
                    "first": self._clock(),
                    "last": self._clock(),
                    "name": "",
                },
            )
            rec["last"] = self._clock()
            # New metadata may accompany a newly installed YAML row.
            if "settled_controls" in rec:
                rec["first"] = rec["last"]
                rec.pop("settled_controls", None)
            if topic.endswith("/meta/name"):
                rec["name"] = payload
            return "/devices/%s/controls/+" % mid
        m = _CONTROL_RE.match(topic or "")
        if not m:
            return None
        mid = m.group(1)
        if is_dtv_id(mid) and m.group(2) in _DTV_DISTANCE:
            try:
                cm = float(payload)
            except (TypeError, ValueError, OverflowError):
                return None
            if not math.isfinite(cm) or cm < 0:
                return None
        if is_dtv_id(mid):
            # The first control can restart settling while tick reads YAML.
            # A late distance can also arrive while tick saves the card.
            with self._handoff:
                if self._record_control(mid, m.group(2)):
                    return None
        # A retained distance may arrive after the initial settle window.
        if (mid not in self._pending and (mid in self._awaiting_distance or mid not in self._done)
                and ((is_mtd_id(mid) and m.group(2) == "target_distance")
                     or (is_dtv_id(mid) and m.group(2) in _DTV_DISTANCE))
                and not self._is_mapped(mid)):
            self._pending[mid] = {"controls": set(), "first": self._clock(),
                                  "last": self._clock(), "name": ""}
        self._record_control(mid, m.group(2))
        return None

    def tick(self) -> bool:
        """Commit any pending device whose settle window has elapsed. True if saved."""
        if not self._pending:
            return False
        now = self._clock()
        ready = [
            mid
            for mid, rec in self._pending.copy().items()
            if (now - rec["first"]) >= self._settle_s
            and rec.get("settled_controls") != rec["controls"]
        ]
        if not ready:
            return False
        # One critical section per commit: load, append, save — the CGI
        # and the Socket.IO handlers write the same file (config_store).
        with devices_lock(self._path):
            # Keep the current document and pending work intact if persistence fails.
            doc = copy.deepcopy(self._load())
            yids = set(self._yaml_ids() or ())
            changed = False
            dtv_seen = {}
            for mid in ready:
                rec = self._pending.get(mid)
                if rec is None:
                    continue
                controls = rec["controls"]
                if is_dtv_id(mid):
                    with self._handoff:
                        # The ready list predates document and YAML I/O. Check
                        # the window again in the same section as the snapshot.
                        if self._clock() - rec["first"] < self._settle_s:
                            continue
                        controls = rec["controls"].copy()
                    dtv_seen[mid] = controls
                name = rec.get("name") or None
                if not may_provision(
                    mid, controls or None, meta_name=name, yaml_ids=yids
                ):
                    continue
                present: Optional[Set[str]]
                if mid in yids and not controls:
                    present = None
                else:
                    present = controls
                _doc, added = provision(
                    doc, mid, present, yaml_ids=yids, meta_name=name
                )
                if added:
                    changed = True
                    log.info(
                        "auto-provisioned %s → %d device(s)",
                        mid,
                        len(added),
                    )
            if changed:
                self._save(doc)
            for mid in ready:
                if is_dtv_id(mid) and mid not in dtv_seen:
                    continue  # A restarted window still owns the pending record.
                if mid in dtv_seen and mid not in self._done and not already_mapped(doc, mid):
                    # Settling metadata (or distance alone) does not finish discovery.
                    # Keep the wildcard across CONNACK. Park only the snapshot we
                    # processed, so new controls arriving during save remain eligible.
                    with self._handoff:
                        rec = self._pending.get(mid)
                        if rec is not None:
                            rec["settled_controls"] = dtv_seen[mid]
                    continue
                needs_distance = _distance_target(doc, mid) is not None
                with self._handoff:
                    rec = self._pending.pop(mid, None)
                    if not needs_distance:
                        self._awaiting_distance.discard(mid)
                        self._done.add(mid)
                    elif is_dtv_id(mid):
                        self._awaiting_distance.add(mid)
                        self._done.add(mid)
                        # A single publication during save may be the only
                        # distance reading. Retry just that new evidence.
                        if rec is not None and mid in dtv_seen:
                            late = (rec["controls"] - dtv_seen[mid]).intersection(_DTV_DISTANCE)
                            if late:
                                rec["controls"] = late
                                self._pending[mid] = rec
        return changed
