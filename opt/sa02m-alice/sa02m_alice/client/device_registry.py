"""Device registry: Alice device map ↔ MQTT topics."""

from __future__ import annotations

import copy
import logging
import re
import threading
import time
from typing import Any, Callable, Dict, Iterable, List, Optional, Set, Tuple

from ..common import constants as C
from ..common.config_store import load_devices
from ..config import ahu_status, device_types, inventory, models, scene_devices, topics, wb_dali, wb_inventory, zigbee
from . import converters, capability_values

log = logging.getLogger("sa02m_alice.registry")

_DEVICES_PREFIX = "/devices/"
_CONTROL_ERROR_SUFFIX = "/meta/error"
_UPTIME_SUFFIX = "/controls/uptime_s"


def _item_scale(item: Dict[str, Any]) -> float:
    """Item-level unit conversion factor; absent or unusable ⇒ identity.

    `scale` is stored beside `mqtt`, never inside `parameters` — discovery
    copies `parameters` verbatim to Yandex and must not leak a local field.
    """
    scale = item.get("scale")
    if isinstance(scale, bool) or not isinstance(scale, (int, float)):
        return 1.0
    return float(scale)


def _item_inverted(item: Dict[str, Any]) -> bool:
    """Item-level active-low flag; absent or non-bool ⇒ False (as-is).

    Beside `mqtt` for the same reason `scale` is: discovery copies `parameters`
    verbatim to Yandex and must not leak a local field. The flag is only read
    here and handed to converters.apply_on_off_inversion, which owns the rule.
    """
    inverted = item.get("inverted")
    return inverted is True


def _item_carel_family(item: Dict[str, Any]) -> Optional[str]:
    """Item-level Carel family (`crst` / `uaria`); absent or non-str ⇒ None.

    Beside `mqtt` for the same reason `scale` and `inverted` are: discovery
    copies `parameters` verbatim to Yandex and must not leak a local field.
    Read here and handed to the converters, which own the mapping. It must
    reach EVERY capability converter call site — a family passed at two of
    the three gives a uAria that reads right and writes a percent.
    """
    family = item.get("carel_family")
    return family if isinstance(family, str) and family else None


def _mqtt_device_id(topic: str) -> Optional[str]:
    """Wiren Board `/devices/<id>/…` → `<id>`, or None when the topic is not one."""
    if not topic.startswith(_DEVICES_PREFIX):
        return None
    rest = topic[len(_DEVICES_PREFIX):]
    mid, _sep, _tail = rest.partition("/")
    return mid or None


def _device_meta_error_id(topic: str) -> Optional[str]:
    """`/devices/<id>/meta/error` → `<id>`. Control-level `/meta/error` is not this."""
    parts = topic.split("/")
    if (
        len(parts) == 5
        and parts[1] == "devices"
        and parts[3] == "meta"
        and parts[4] == "error"
        and parts[2]
    ):
        return parts[2]
    return None


def _control_error_target(topic: str) -> Optional[str]:
    """`/devices/<id>/controls/<name>/meta/error` → the control topic, else None."""
    if _device_meta_error_id(topic) is not None:
        return None
    if not topic.endswith(_CONTROL_ERROR_SUFFIX):
        return None
    base = topic[: -len(_CONTROL_ERROR_SUFFIX)]
    if "/controls/" not in base:
        return None
    return base


def is_availability_topic(topic: str) -> bool:
    """True for the poller flags that can change a device's reachability:
    `/devices/<id>/meta/error` (slave offline) or `<control>/meta/error`
    (channel dead). Only these can move a `query_devices()` answer between
    reachable and DEVICE_UNREACHABLE, so only these earn a sweep."""
    return (
        _device_meta_error_id(topic) is not None
        or _control_error_target(topic) is not None
    )


def _unreachable_stub(did: str) -> Dict[str, Any]:
    """The device_state entry that tells the hub a device is down: no
    capabilities, no properties, the error code alone."""
    return {
        "id": did,
        "capabilities": [],
        "properties": [],
        "error_code": C.ERR_DEVICE_UNREACHABLE,
    }


def _availability_topics_for(control_topic: str) -> Set[str]:
    """Poller availability topics that decide whether `control_topic` is live."""
    extra: Set[str] = set()
    if not control_topic:
        return extra
    extra.add(control_topic.rstrip("/") + _CONTROL_ERROR_SUFFIX)
    mid = _mqtt_device_id(control_topic)
    if mid:
        extra.add("%s%s/meta/error" % (_DEVICES_PREFIX, mid))
        if zigbee.device_id(mid):
            extra.add(zigbee.HEARTBEAT)
        if "-COM" in mid:
            extra.add("%s%s%s" % (_DEVICES_PREFIX, mid, _UPTIME_SUFFIX))
    if scene_devices.is_virtual_scene_topic(control_topic):
        # The executor of a scene command is the engine, whose one LWT flag
        # is not keyed by scene.
        extra.add(scene_devices.ENGINE_AVAILABILITY_TOPIC)
    return extra


def _onboard_controller_topic(topic: str, controller_id: str) -> bool:
    """True for the board's own telemetry (`/devices/<controller-id>/…`).

    Not a Modbus slave: there is no poller `/meta/error` per coil. The
    telemetry daemon's Last Will is the offline flag. A live republish must
    not start the 90 s age-out — a quiet beeper would otherwise be announced
    DEVICE_UNREACHABLE while the controller is still up.
    """
    mid = _mqtt_device_id(topic)
    return bool(mid and controller_id and mid == controller_id)


def _modbus_slave_topic(topic: str) -> bool:
    """True when the topic is a poller slave (`/devices/<driver>-COM<n>-<addr>/…`).

    GPIO and board telemetry live under `/devices/SA-02m/…` and have no
    poller `/meta/error`. A Modbus coil or register is dead only when that
    flag is set or the cache never saw a successful poll — not when the
    last value is merely retained or unchanged (the poller skips a quiet
    republish).
    """
    mid = _mqtt_device_id(topic)
    return bool(mid and "-COM" in mid)



def action_instance(ctype: str, state: Any) -> str:
    """The capability instance an action addresses: the state's own, else the
    single instance on_off / color_setting imply."""
    requested = state if isinstance(state, dict) else {}
    return str(requested.get("instance") or (
        "on" if ctype == "devices.capabilities.on_off"
        else "rgb" if ctype == "devices.capabilities.color_setting" else ""))

class DeviceRegistry:
    """In-memory registry backed by sa02m-alice-devices.conf."""

    def __init__(
        self,
        devices_doc: Optional[Dict[str, Any]] = None,
        *,
        profile: str = C.PROFILE_YANDEX,
        clock: Optional[Callable[[], float]] = None,
    ) -> None:
        self._lock = threading.RLock()
        self._profile = profile
        self._clock = clock or time.monotonic
        # Onboard telemetry id (beeper, do, alarm_led). Read once: the hot
        # query path must not reopen /etc/sa02m_telemetry.conf per device.
        self._controller_id = topics._controller_device_id()
        # Every catalogue build passes through ahu_status: a Carel binding
        # gains its cloud-only status rows and keeps only the LIVE optional
        # probes (bridge live cache) — in memory, the stored document is
        # never rewritten. Same call in reload(): the two sites must agree.
        self._led_readonly = inventory.led_readonly_source(follow_changes=True)
        self._doc = self._catalogue_doc(devices_doc)
        self._mqtt_cache: Dict[str, str] = {}  # topic -> last value seen (retained included)
        self._mqtt_ts: Dict[str, float] = {}
        self._mqtt_live: Dict[str, bool] = {}
        self._device_error: Dict[str, str] = {}
        self._control_error: Dict[str, str] = {}
        # Last live (non-retained) MQTT on a Modbus slave. Per-channel
        # `controls/<name>/meta/error=r` flickers while the poller still
        # publishes `uptime_s` / other coils — that is a busy bus, not a
        # dead module. Device-level `/devices/<id>/meta/error` is the
        # slave-offline flag.
        self._slave_live_ts: Dict[str, float] = {}
        # Down-edges announced to the CURRENT Socket.IO session, per device
        # id: the per-message sweep (take_unreachable_transitions) emits a
        # DEVICE_UNREACHABLE stub once per edge, not per MQTT message; the
        # snapshot path (unreachable_stubs) repeats the stub of every device
        # still down whenever a snapshot runs — connect, reload, the
        # re-subscribe push, and the cadence (30 s cloud / 60 s Yandex);
        # reset_announced_down() clears the map at every (re)connect.
        self._announced_down: Dict[str, bool] = {}
        self._rebuild_indexes()
        self._log_catalogue()

    def _catalogue_doc(
        self, devices_doc: Optional[Dict[str, Any]]
    ) -> Dict[str, Any]:
        """The document the catalogue is built from — the two build sites
        (`__init__`, `reload`) MUST agree, hence one helper.

        Both passes are IN MEMORY over a copy: `ahu_status` adds the Carel
        cloud-only status rows, `scene_devices` the scenes marked «в Алису»
        (Yandex profile only). The stored document is never rewritten — what
        the operator saved stays what the operator saved.
        """
        saved = devices_doc if devices_doc is not None else load_devices()
        catalogue = scene_devices.attach_exposed_scenes(
            ahu_status.prepare_catalogue_doc(models.protect_led_readings(saved, self._led_readonly.for_catalogue())),
            self._profile,
        )
        self._scenario_sources = wb_inventory.scenario_sources(saved)
        return catalogue

    def _items(self, dev: Dict[str, Any], key: str) -> List[Dict[str, Any]]:
        """Items of a device visible to THIS profile.

        An item flagged `cloud_only` carries a reading Yandex has no instance
        for (a ventilation unit's return-water temperature, its status text, its
        alarm flag). On the Yandex profile it is dropped here, which is the one
        place every path reads from — so it never reaches discovery, query,
        state or a topic subscription. The cloud profile sees everything.
        """
        out = []
        cloud = self._profile == C.PROFILE_CLOUD
        for item in dev.get(key, []) or []:
            if not isinstance(item, dict):
                continue
            if not cloud and item.get("cloud_only") is True:
                continue
            out.append(item)
        return out

    def _forget_wb_reading(self, topic):
        self._mqtt_cache.pop(topic, None)
        self._mqtt_ts.pop(topic, None)
        self._mqtt_live.pop(topic, None)
        self._control_error.pop(topic, None)

    def dali_evidence(self, topic):
        """Return a fresh bridge observation for this exact registered receiver."""
        with self._lock:
            cap = self._wb_receivers.get(topic)
            if cap and "gear" in cap["wb_binding"]:
                channel = self._led_readonly.wb_channel(topic)
                if not wb_inventory.command_error(cap, channel):
                    return channel
            return None

    def _wb_read_blocked(self, topic, incoming=None):
        if topic in self._blocked_wb_topics:
            return True
        cap = self._wb_receivers.get(topic)
        if cap is None:
            return wb_dali.reserved(topic)
        if "gear" in cap["wb_binding"]:
            # The bridge commits the pair before publishing either reading.
            # Rehydrate on a late subscription without synthesizing an event.
            channel = self.dali_evidence(topic)
            if not channel:
                self._forget_wb_reading(topic)
                return True
            if incoming is not None:
                return incoming != channel["value"]
            if self._mqtt_cache.get(topic) != channel["value"]:
                self._mqtt_cache[topic] = channel["value"]
                self._mqtt_live.pop(topic, None)
                self._mqtt_ts.pop(topic, None)
            return False
        # Catch a replacement between a YAML change and the next watcher
        # tick. The normal message path does not parse a register map.
        mid = _mqtt_device_id(topic)
        row = inventory.live_cache_rows([mid]).get(mid, {})
        values = row.get("controls")
        if (isinstance(values, dict) and values.get("serial") == str(cap["wb_binding"]["serial"])
                and (inventory.bridge_config_fingerprint(include_live=False) == self._wb_revision
                     or not self._led_readonly.wb_command_error(cap))):
            return False
        self._forget_wb_reading(topic)
        return True

    def _rebuild_indexes(self) -> None:
        previous = getattr(self, "_wb_receivers", {})
        self._wb_receivers = {}
        self._blocked_wb_topics = set()
        self._blocked_wb_devices = set()
        self._devices_by_id: Dict[str, Dict[str, Any]] = {}
        self._topic_map: Dict[str, List[Tuple[str, str, Dict[str, Any]]]] = {}
        # topic -> list of (device_id, kind, item) where kind is capability|property
        rooms = {r.get("id"): r for r in self._doc.get("rooms", []) if isinstance(r, dict)}
        self._rooms = rooms
        groups = {g.get("id"): g for g in self._doc.get("groups", []) if isinstance(g, dict)}
        self._groups = groups
        for dev in self._doc.get("devices", []):
            if not isinstance(dev, dict) or not dev.get("id"):
                continue
            if self._profile == C.PROFILE_YANDEX and dev.get("alice_visible") is not True and zigbee.bound(dev):
                # A private radio sensor must not reach callbacks, queries or
                # commands via a previously cached Yandex discovery document.
                continue
            did = str(dev["id"])
            self._devices_by_id[did] = dev
            # Only commands carry receiver stamps. The protection pass masks
            # a mismatched receiver in memory. Do not turn it into a sensor
            # for the new hardware now publishing under the same MQTT ID.
            stamped = [cap for cap in self._items(dev, "capabilities") if "wb_binding" in cap]
            if wb_dali.device_error(dev) or any(cap.get("writable") is False for cap in stamped):
                self._blocked_wb_devices.add(did)
                self._blocked_wb_topics.update(str(cap.get("mqtt") or "") for cap in stamped)
                continue
            for cap in stamped:
                self._wb_receivers[cap["mqtt"]] = cap
            for kind, key in (("capability", "capabilities"), ("property", "properties")):
                for item in self._items(dev, key):
                    topic = str(item.get("mqtt") or "").strip()
                    if not topic:
                        continue
                    self._topic_map.setdefault(topic, []).append((did, kind, item))
        self._wb_revision = inventory.bridge_config_fingerprint(include_live=False) if self._wb_receivers else None
        # A separate valid alias can still consume that topic. The blocked
        # device has no entry in the fan-out map and remains unreachable.
        self._blocked_wb_topics.difference_update(self._topic_map)
        for topic in self._blocked_wb_topics | previous.keys() | self._wb_receivers.keys():
            if (topic in self._blocked_wb_topics or
                    previous.get(topic, {}).get("wb_binding") != self._wb_receivers.get(topic, {}).get("wb_binding")):
                self._forget_wb_reading(topic)

    def reload(self, devices_doc: Optional[Dict[str, Any]] = None) -> None:
        with self._lock:
            # Load, then the AHU pass, then assign: a load that raises leaves
            # the previous document and indexes untouched (reload_watch relies
            # on that), and the live-cache read happens per reload so a probe
            # that came alive since the last build is picked up.
            self._doc = self._catalogue_doc(devices_doc)
            self._rebuild_indexes()
            self._log_catalogue()

    def _log_catalogue(self) -> None:
        """One INFO line per catalogue build: what THIS profile will serve —
        device ids in document order with their capability types (short
        form), as `_items` filters them. The positive after-install evidence
        that the client picked the document up."""
        parts = []
        for did, dev in self._devices_by_id.items():
            kinds = [str(item.get("type") or "?").rsplit(".", 1)[-1]
                     for item in self._items(dev, "capabilities")]
            parts.append("%s[%s]" % (did, ",".join(kinds)))
        log.info("catalogue built (%s): %d devices — %s",
                 self._profile, len(parts), " ".join(parts))

    def mqtt_topics(self) -> Set[str]:
        with self._lock:
            return set(self._topic_map.keys())

    def subscribe_topics(self) -> Set[str]:
        """Catalog MQTT topics plus the poller's availability `/meta/error` topics.

        Device-level `/devices/<id>/meta/error` is the slave-offline flag
        (`device_online(False)`). Control-level `<mqtt>/meta/error` is a
        per-channel read fail. A disconnected slave may assert only the
        control flag; a live slave (`uptime_s` or another coil still
        publishing) may leave a sticky `r` on one DO after a write — that
        is not offline. COM slaves also subscribe `controls/uptime_s`.
        """
        with self._lock:
            catalog = set(self._topic_map.keys())
            extra: Set[str] = set()
            for topic in catalog:
                extra.update(_availability_topics_for(topic))
            return catalog | extra

    def _slave_down(self, topic: str) -> bool:
        """The device-level `/meta/error` flag behind `topic` is set. For a
        scene command topic that is ALSO the engine's own flag: with
        `sa02m-rules` down nobody consumes `run/on`, and a DONE would be a lie
        (docs/contracts/alice-mqtt-mapping.md §Scene devices)."""
        mid = _mqtt_device_id(topic)
        if zigbee.device_id(mid) and (self._device_error.get("zb_coordinator") or not zigbee.online(topic)):
            return True
        if mid and (self._device_error.get(mid) or "").strip():
            return True
        return bool(
            scene_devices.is_virtual_scene_topic(topic)
            and (self._device_error.get(scene_devices.ENGINE_DEVICE_ID) or "").strip()
        )

    def _scene_only(self, did: str) -> bool:
        """Every capability of `did` is a scenario command topic (a scene
        switch from `scene_devices`). Caller holds the lock."""
        dev = self._devices_by_id.get(did)
        topics = [str(i.get("mqtt") or "") for i in self._items(dev, "capabilities")] if dev else []
        return bool(topics) and all(scene_devices.is_virtual_scene_topic(t) for t in topics)

    def _note_slave_live(self, topic: str) -> None:
        mid = _mqtt_device_id(topic)
        if mid and "-COM" in mid:
            self._slave_live_ts[mid] = self._clock()

    def _slave_recently_live(self, topic: str) -> bool:
        mid = _mqtt_device_id(topic)
        if not mid:
            return False
        ts = self._slave_live_ts.get(mid)
        return ts is not None and (self._clock() - ts) <= C.STATUS_STALE_S

    def _control_dead(self, topic: str) -> bool:
        """True when this control's `/meta/error` means the channel is down.

        A Modbus slave that still publishes live (`uptime_s` or any coil)
        can leave a sticky per-channel `r` after a write or a skipped
        poll — query/action must not treat that as DEVICE_UNREACHABLE.
        GPIO / a quiet slave with only retained `r` still counts as down.
        """
        if not (self._control_error.get(topic) or "").strip():
            return False
        if _modbus_slave_topic(topic) and self._slave_recently_live(topic):
            return False
        return True

    def _fresh_payload(self, topic: str, *, age_retained: bool = False) -> Optional[str]:
        """Cached control payload if the poller still stands behind it, else None.

        A Modbus slave (`-COM` in the device id) answers from the last
        successful poll — retained or unchanged — until the slave itself
        is down (`/devices/<id>/meta/error`) or this control is dead
        (`<mqtt>/meta/error` with no live poll on that slave). The poller
        often skips republishing an unchanged coil, so a quiet cache is
        not a dead slave. The controller's own channels (beeper, DO, alarm
        LED) are the same: the value stays until `/meta/error`. Any other
        non-slave topic still ages a live entry past `STATUS_STALE_S` and
        may answer from retained when `age_retained` is false.
        """
        if scene_devices.is_virtual_scene_topic(topic):
            # A scenario `run` topic is a COMMAND: no poller stands behind it
            # and nothing ever republishes it, so it neither ages nor carries
            # a `/meta/error` flag. Answer from the cache as-is.
            return self._mqtt_cache.get(topic)
        if self._slave_down(topic):
            return None
        if self._control_dead(topic):
            return None
        raw = self._mqtt_cache.get(topic)
        if raw is None:
            return None
        if zigbee.split(topic)[0]:
            # Sleepy battery devices may be silent well beyond STATUS_STALE_S.
            return raw if zigbee.observed(topic, raw) else None
        if _modbus_slave_topic(topic) or _onboard_controller_topic(
            topic, self._controller_id
        ):
            return raw
        if self._mqtt_live.get(topic):
            ts = self._mqtt_ts.get(topic)
            if ts is None or (self._clock() - ts) > C.STATUS_STALE_S:
                return None
            return raw
        if age_retained:
            return None
        return raw

    def note_mqtt(self, topic: str, payload: str, *, retained: bool = False) -> bool:
        """Cache an MQTT value; return True when it should also be REPORTED.

        Retained messages are cached like any other — they are the only state
        a freshly (re)started client has, and Yandex reads state through the
        query fan-out, which serves this cache. What retained must NOT do is
        emit a state event: the retained burst on subscribe would otherwise
        flood the gateway with hundreds of "changes" that never happened.
        Dropping them from the cache instead (the pre-1.0.6.16 behaviour) left
        every sensor value empty in the Alice app until the bridge happened to
        republish — up to a minute, or never for a steady reading.

        Availability `/meta/error` topics are cached as flags, never reported.
        """
        with self._lock:
            mid = _device_meta_error_id(topic)
            if mid is not None:
                self._device_error[mid] = payload.strip()
                return False
            ctrl = _control_error_target(topic)
            if ctrl is not None:
                self._control_error[ctrl] = payload.strip()
                return False
            radio, tag = zigbee.split(topic)
            if radio and tag != "uptime_s" and not zigbee.observed(topic, payload):
                return False
            if self._wb_read_blocked(topic, payload):
                return False
            self._mqtt_cache[topic] = payload
            self._mqtt_ts[topic] = self._clock()
            if not retained:
                self._mqtt_live[topic] = True
                self._note_slave_live(topic)
            if retained:
                return False
            return topic in self._topic_map

    def get_cached(self, topic: str) -> Optional[str]:
        with self._lock:
            if zigbee.split(topic)[0]:
                return self._fresh_payload(topic)
            return None if self._wb_read_blocked(topic) else self._mqtt_cache.get(topic)

    def room_name(self, room_id: Optional[str]) -> str:
        if not room_id:
            return ""
        with self._lock:
            room = self._rooms.get(room_id) or {}
            return str(room.get("name") or "")

    def listed_rooms(self) -> List[Dict[str, str]]:
        with self._lock:
            out: List[Dict[str, str]] = []
            for rid, room in self._rooms.items():
                if not rid:
                    continue
                out.append({"id": str(rid), "name": str((room or {}).get("name") or "")})
            return out

    def listed_groups(self) -> List[Dict[str, Any]]:
        with self._lock:
            out: List[Dict[str, Any]] = []
            for gid, group in self._groups.items():
                if not gid:
                    continue
                ids = []
                raw = (group or {}).get("device_ids")
                if isinstance(raw, list):
                    ids = [str(x) for x in raw if x]
                row: Dict[str, Any] = {"id": str(gid), "name": str((group or {}).get("name") or ""),
                                       "device_ids": ids}
                if (group or {}).get("icon") in C.GROUP_ICONS:
                    row["icon"] = str(group["icon"])
                out.append(row)
            return out

    def catalogue_items(
        self,
    ) -> List[Tuple[str, Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]]:
        """The catalogue as THIS profile sees it, for a non-Yandex consumer:
        `[(device_id, device, capability_items, property_items)]` in document
        order, deep copies.

        Items pass the same `_items` filter every other path reads (so a
        `cloud_only` item is dropped on any profile but cloud) and the scene
        rows are whatever `_catalogue_doc` attached for this profile (none
        outside yandex). Unlike `discovery_devices()` nothing is filtered on
        `alice_visible` and nothing is stripped — that is Yandex policy. The
        HomeKit bridge projects this list (docs/contracts/homekit-bridge.md);
        the copies keep a consumer from mutating the registry's document.
        """
        out: List[Tuple[str, Dict[str, Any], List[Dict[str, Any]], List[Dict[str, Any]]]] = []
        with self._lock:
            for did, dev in self._devices_by_id.items():
                out.append(
                    (
                        did,
                        copy.deepcopy(dev),
                        copy.deepcopy(self._items(dev, "capabilities")),
                        copy.deepcopy(self._items(dev, "properties")),
                    )
                )
        return out

    def discovery_devices(self, profile: str = C.PROFILE_YANDEX) -> List[Dict[str, Any]]:
        """Discovery device list (no live state), shaped per profile.

        The Yandex profile drops devices with `alice_visible: false` (absent ⇒
        visible) and carries nothing but the Yandex fields. The cloud profile
        lists EVERY device and adds the local tile fields (`icon`,
        `alice_visible`) — additive, its own consumer. Query / action / state
        stay unfiltered on both: a stale Yandex list is harmless and self-heals
        on «Обновить список устройств» (docs/contracts/alice-mqtt-mapping.md).
        """
        cloud = profile == C.PROFILE_CLOUD
        lookup = wb_inventory.binding_source() if cloud else None
        out: List[Dict[str, Any]] = []
        with self._lock:
            for did, dev in self._devices_by_id.items():
                visible = dev.get("alice_visible", True) is not False
                if not cloud and not visible:
                    continue
                caps = []
                for item in self._items(dev, "capabilities"):
                    block = {
                        "type": item.get("type"),
                        "retrievable": bool(item.get("retrievable", True)),
                        "reportable": bool(item.get("reportable", True)),
                    }
                    params = item.get("parameters")
                    if (not cloud and params
                            and item.get("type") == "devices.capabilities.on_off"):
                        # Yandex documents one on_off parameter, bool `split`;
                        # the window stores `instance: on` too — never sent
                        # (docs/contracts/alice-mqtt-mapping.md, Discovery).
                        split = params.get("split") if isinstance(params, dict) else None
                        params = {"split": split} if isinstance(split, bool) else None
                    elif (not cloud
                          and item.get("type") == "devices.capabilities.range"):
                        params = converters.yandex_range_parameters(
                            params if isinstance(params, dict) else None
                        )
                    elif (not cloud
                          and item.get("type") == "devices.capabilities.color_setting"):
                        # Yandex color_setting has no instance. The window
                        # stores `instance: rgb`; discovery sends color_model.
                        params = converters.yandex_color_setting_parameters(
                            params if isinstance(params, dict) else None
                        )
                    if params:
                        block["parameters"] = params
                    # Cloud catalogue only: Yandex has no `writable`. Absent
                    # stays omitted (fleet treats missing as True). Explicit
                    # false is a latching DI — the fleet 400s on_off.
                    if cloud and item.get("writable") is False:
                        block["writable"] = False
                    caps.append(block)
                props = []
                for item in self._items(dev, "properties"):
                    if not cloud and item.get("cloud_only") is True:
                        continue
                    block = {
                        "type": item.get("type"),
                        "retrievable": bool(item.get("retrievable", True)),
                        "reportable": bool(item.get("reportable", True)),
                    }
                    if item.get("parameters"):
                        block["parameters"] = item["parameters"]
                    if cloud:
                        topic = str(item.get("mqtt") or "")
                        mid = _mqtt_device_id(topic) or ""
                        instance = (item.get("parameters") or {}).get("instance")
                        if (instance == "co2_level" and topic.endswith(
                                ("/controls/eco2_bme680", "/controls/eco2_zmod"))):
                            block["estimated"] = True
                        if (instance in ("open", "contact") and inventory.HC_DEVICE_ID_RE.fullmatch(mid)
                                and topic == "/devices/%s/controls/door_open" % mid):
                            block["appliance_door"] = True
                    props.append(block)
                stored_type = dev.get("type") or "devices.types.other"
                # Cloud keeps the catalog id. Yandex discovery only documents
                # the official set, so an extended type is sent as its mapped id.
                wire_type = (
                    stored_type if cloud
                    else device_types.yandex_type_for(str(stored_type))
                )
                entry: Dict[str, Any] = {
                    "id": did,
                    "name": dev.get("name") or did,
                    "room": self.room_name(dev.get("room_id")),
                    "type": wire_type,
                    "capabilities": caps,
                    "properties": props,
                }
                if cloud:
                    entry["alice_visible"] = visible
                    if did in self._scenario_sources:
                        inputs = wb_inventory.scenario_inputs(self._scenario_sources[did], lookup)
                        if inputs:
                            entry["scenario_inputs"] = inputs
                    if dev.get("icon"):
                        entry["icon"] = str(dev["icon"])
                    rid = dev.get("room_id")
                    if isinstance(rid, str) and rid:
                        entry["room_id"] = rid
                out.append(entry)
        return out

    def query_devices(self, device_ids: Optional[Iterable[str]] = None) -> List[Dict[str, Any]]:
        wanted = set(device_ids) if device_ids is not None else None
        out: List[Dict[str, Any]] = []
        with self._lock:
            ids = list(self._devices_by_id.keys()) if wanted is None else [i for i in wanted]
            for did in ids:
                dev = self._devices_by_id.get(did)
                if not dev:
                    out.append(
                        {
                            "id": did,
                            "error_code": C.ERR_DEVICE_UNREACHABLE,
                        }
                    )
                    continue
                cap_items = self._items(dev, "capabilities")
                if did in self._blocked_wb_devices or any(
                        "wb_binding" in item and self._wb_read_blocked(item["mqtt"]) for item in cap_items):
                    out.append(_unreachable_stub(did))
                    continue
                prop_items = self._items(dev, "properties")
                slave_down = False
                for item in cap_items + prop_items:
                    topic = str(item.get("mqtt") or "")
                    if topic and self._slave_down(topic):
                        slave_down = True
                        break
                if slave_down:
                    out.append(
                        {
                            "id": did,
                            "capabilities": [],
                            "properties": [],
                            "error_code": C.ERR_DEVICE_UNREACHABLE,
                        }
                    )
                    continue
                caps = []
                props = []
                reachable = True
                for item in cap_items:
                    topic = str(item.get("mqtt") or "")
                    if scene_devices.is_virtual_scene_topic(topic):
                        # `retrievable: false` — the board cannot know whether
                        # a scene is «on». Report nothing AND do not let the
                        # silence mark the device unreachable: a topic that was
                        # never published is dead for a Modbus coil and normal
                        # for a command, and the 60 s snapshot would otherwise
                        # announce every scene switch DOWN in the Alice app.
                        continue
                    raw = self._fresh_payload(
                        topic, age_retained=_modbus_slave_topic(topic)
                    )
                    if raw is None:
                        reachable = False
                        continue
                    block = converters.capability_mqtt_to_yandex(
                        str(item.get("type") or ""), raw, item.get("parameters"),
                        _item_inverted(item),
                        family=_item_carel_family(item),
                        mode_map=item.get("mode_map"),
                        range_scale=item.get("range_scale", 1.0),
                        yandex=self._profile == C.PROFILE_YANDEX,
                    )
                    if block:
                        caps.append(block)
                for item in prop_items:
                    topic = str(item.get("mqtt") or "")
                    # A live slave can leave sticky per-channel `r` on an
                    # unfitted analogue (Carel outdoor/room: retained 0.0).
                    # That must not become a reported °C. Capabilities still
                    # use `_fresh_payload` / `_control_dead` so a busy coil
                    # does not mark the whole device unreachable.
                    if (self._control_error.get(topic) or "").strip():
                        continue
                    raw = self._fresh_payload(
                        topic, age_retained=_modbus_slave_topic(topic)
                    )
                    if raw is None:
                        continue
                    block = converters.property_mqtt_to_yandex(
                        str(item.get("type") or ""),
                        raw,
                        item.get("parameters"),
                        _item_scale(item),
                    )
                    if block:
                        props.append(block)
                entry: Dict[str, Any] = {"id": did, "capabilities": caps, "properties": props}
                if not reachable and not caps and not props:
                    entry["error_code"] = C.ERR_DEVICE_UNREACHABLE
                elif not cap_items and prop_items and not props:
                    if all(
                        self._fresh_payload(
                            str(item.get("mqtt") or ""),
                            age_retained=_modbus_slave_topic(
                                str(item.get("mqtt") or "")
                            ),
                        )
                        is None
                        for item in prop_items
                    ):
                        entry["error_code"] = C.ERR_DEVICE_UNREACHABLE
                out.append(entry)
        return out

    def take_unreachable_transitions(
        self, topic: Optional[str] = None
    ) -> List[Dict[str, Any]]:
        """One DEVICE_UNREACHABLE stub per device that just went down.

        Query already returns the stub when the poller raised `/meta/error`
        or the cache never saw a successful poll. Compact/list surfaces never query, so
        this down-edge is what the 30 s snapshot and the MQTT error path
        push once — not every cadence tick, not a retained flood.

        `topic` is the MQTT message that prompted the call: the sweep below
        is a full `query_devices()` (every device × item) and ran on EVERY
        message before 1.0.6.39 — a catalogue walk per retained value on the
        shared ARM SoC. Only an availability topic (`is_availability_topic`)
        can change the answer, so any other topic returns at once. `None`
        (the snapshot/reload path) always sweeps.
        """
        if topic is not None and not is_availability_topic(topic):
            return []
        entries = self.query_devices()
        out: List[Dict[str, Any]] = []
        with self._lock:
            for entry in entries:
                did = str(entry.get("id") or "")
                if not did or self._scene_only(did):
                    # A scene switch is never pushed a state (contract §Scene
                    # devices): it never reports, so nothing would ever clear
                    # a pushed DOWN. Its action and query answer the engine's
                    # flag on demand instead.
                    continue
                down = str(entry.get("error_code") or "") == C.ERR_DEVICE_UNREACHABLE
                was = self._announced_down.get(did, False)
                if down and not was:
                    self._announced_down[did] = True
                    out.append(_unreachable_stub(did))
                elif not down:
                    self._announced_down[did] = False
        return out

    def unreachable_stubs(
        self, entries: Optional[List[Dict[str, Any]]] = None
    ) -> List[Dict[str, Any]]:
        """One DEVICE_UNREACHABLE stub per device down RIGHT NOW — every
        call, not once per down-edge. The snapshot path (connect, reload, the
        30/60 s cadence) carries these because the hub's flag is not durable:
        it survives our reconnects but is lost on a hub restart, after 24 h
        without contact or on a re-binding, and ANY value for the device —
        a snapshot or a query answer carrying cached values of a down device
        — clears it (cloud repo state_cache.py / hub.py, verified
        2026-10-29; a repeat is idempotent there). And a stub the per-message
        sweep marked announced while the sender was still stopped (the
        retained burst lands before `sender.start()`) never left the board at
        all — a device already down at client start was never announced
        (bench 1.135, 2026-10-29). `entries` is the caller's own
        `query_devices()` when it already has one (one catalogue walk per
        snapshot, not two). Marks the devices announced, so the sweep does
        not repeat them.
        """
        if entries is None:
            entries = self.query_devices()
        out: List[Dict[str, Any]] = []
        with self._lock:
            for entry in entries:
                did = str(entry.get("id") or "")
                if not did or self._scene_only(did):
                    continue
                down = str(entry.get("error_code") or "") == C.ERR_DEVICE_UNREACHABLE
                self._announced_down[did] = down
                if down:
                    out.append(_unreachable_stub(did))
        return out

    def reset_announced_down(self) -> None:
        """Forget which down-edges this process announced: called at every
        Socket.IO (re)connect, because the announcement went to the session
        that just died — the new one must hear a still-down device again,
        from the per-message sweep as well as from the connect snapshot."""
        with self._lock:
            self._announced_down.clear()

    def apply_actions(
        self, devices_payload: List[Dict[str, Any]]
    ) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str]]]:
        """Apply Yandex action payload → (results, mqtt_publishes)."""
        results, tracked = self.apply_actions_tracked(devices_payload)
        return results, [(topic, payload) for topic, payload, _key in tracked]

    def apply_actions_tracked(
        self, devices_payload: List[Dict[str, Any]], *, update_cache: bool = True
    ) -> Tuple[List[Dict[str, Any]], List[Tuple[str, str, Tuple[str, str, str]]]]:
        """apply_actions, each publish carrying the capability it serves as
        (device_id, capability type, instance) -- so a failed publish marks
        only that capability (alice-mqtt-mapping.md, «for this capability»).
        The key matches action_instance() over the result's own state."""
        results: List[Dict[str, Any]] = []
        publishes: List[Tuple[str, str, Tuple[str, str, str]]] = []
        with self._lock:
            for d in devices_payload or []:
                if not isinstance(d, dict):
                    continue
                did = str(d.get("id") or "")
                dev = self._devices_by_id.get(did)
                cap_results = []
                if not dev:
                    for cap in d.get("capabilities") or []:
                        if not isinstance(cap, dict):
                            continue
                        cap_results.append(
                            {
                                "type": cap.get("type"),
                                "state": cap.get("state") or {},
                                "status": C.STATUS_ERROR,
                                "error_code": C.ERR_DEVICE_UNREACHABLE,
                            }
                        )
                    results.append({"id": did, "capabilities": cap_results})
                    continue
                for cap in d.get("capabilities") or []:
                    if not isinstance(cap, dict):
                        continue
                    ctype = str(cap.get("type") or "")
                    requested = cap.get("state") if isinstance(cap.get("state"), dict) else {}
                    instance = action_instance(ctype, requested)
                    local = capability_values.select(dev.get("capabilities") or [], ctype, instance)
                    if not local:
                        cap_results.append(
                            {
                                "type": ctype,
                                "state": cap.get("state") or {},
                                "status": C.STATUS_ERROR,
                                "error_code": C.ERR_INVALID_ACTION,
                            }
                        )
                        continue
                    topic = str(local.get("mqtt") or "")
                    if local.get("writable") is False or self._led_readonly(topic, capability=local):
                        # Latching DI / report-only capability: query and
                        # report stay, a command must not publish `/on`.
                        cap_results.append(
                            {
                                "type": ctype,
                                "state": cap.get("state") or {},
                                "status": C.STATUS_ERROR,
                                "error_code": C.ERR_INVALID_ACTION,
                            }
                        )
                        continue
                    polled = _modbus_slave_topic(topic)
                    # A Modbus write goes out unless the slave itself is
                    # down. Sticky per-channel `r` (busy bus / scenario
                    # burst) must not refuse the command.
                    #
                    # A scenario `run` topic is exempt from the freshness half
                    # entirely: the FIRST action marks it live, nothing ever
                    # republishes a command topic, so every «включи» past
                    # STATUS_STALE_S would be refused DEVICE_UNREACHABLE. The
                    # slave-offline flag still applies — that is the hook a
                    # future LWT availability signal hangs on.
                    virtual = scene_devices.is_virtual_scene_topic(topic)
                    if self._slave_down(topic) or (
                        not polled
                        and not virtual
                        and self._fresh_payload(topic, age_retained=False) is None
                        and (
                            self._control_dead(topic)
                            or self._mqtt_live.get(topic)
                        )
                    ):
                        cap_results.append(
                            {
                                "type": ctype,
                                "state": cap.get("state") or {},
                                "status": C.STATUS_ERROR,
                                "error_code": C.ERR_DEVICE_UNREACHABLE,
                            }
                        )
                        continue
                    current = self._mqtt_cache.get(topic)
                    radio = zigbee.split(topic)[0]
                    if radio:
                        if not current or not zigbee.observed(topic, current):
                            cap_results.append(dict(type=ctype, state=requested, status=C.STATUS_ERROR,
                                                    error_code=C.ERR_DEVICE_UNREACHABLE))
                            continue
                        if (not zigbee.valid_binding(local) or not zigbee.valid_action(
                                topic, requested.get("value"), requested.get("relative", False))):
                            cap_results.append(dict(type=ctype, state=requested, status=C.STATUS_ERROR,
                                                    error_code=C.ERR_INVALID_VALUE))
                            continue
                    if wb_dali.reserved(topic) and ctype == "devices.capabilities.range":
                        relative = requested.get("relative", False)
                        level = requested.get("value")
                        if relative is True and type(level) in (float, int):
                            self._wb_read_blocked(topic)
                            current = self._mqtt_cache.get(topic)
                            level = abs(level)
                        if (type(relative) is not bool or not wb_dali.valid_level(level)
                                or (relative and current is None)):
                            cap_results.append(dict(type=ctype, state=requested, status=C.STATUS_ERROR,
                                                    error_code=C.ERR_INVALID_VALUE))
                            continue
                    payload, err = converters.capability_yandex_to_mqtt(
                        ctype,
                        cap.get("state") or {},
                        current_raw=current,
                        parameters=local.get("parameters"),
                        inverted=_item_inverted(local),
                        family=_item_carel_family(local),
                        mode_map=local.get("mode_map"),
                        range_scale=local.get("range_scale", 1.0),
                        strict=("range_scale" in local or "wb_binding" in local) and not requested.get("relative"),
                        yandex=self._profile == C.PROFILE_YANDEX,
                    )
                    if (not err and payload is not None and "wb_binding" in local
                            and ctype == "devices.capabilities.range"):
                        precision = local["parameters"]["range"]["precision"]
                        pattern = r"[0-9]{1,3}(?:[.][0-9])?" if precision == 0.1 else r"[0-9]{1,3}"
                        if not re.fullmatch(pattern, payload) or float(payload) > 100:
                            err = C.ERR_INVALID_VALUE
                    if err or payload is None:
                        cap_results.append(
                            {
                                "type": ctype,
                                "state": cap.get("state") or {},
                                "status": C.STATUS_ERROR,
                                "error_code": err or C.ERR_INTERNAL_ERROR,
                            }
                        )
                        continue
                    command = zigbee.command(topic) if radio else topic + "/on"
                    publishes.append((command, payload, (did, ctype, instance)))
                    # WB and Zigbee publish the observed value after readback.
                    # Queuing a request cannot refresh either value or liveness.
                    if update_cache and not radio and "wb_binding" not in local:
                        self._mqtt_cache[topic] = payload
                        self._mqtt_ts[topic] = self._clock()
                        self._mqtt_live[topic] = True
                        self._note_slave_live(topic)
                    cap_results.append(
                        {
                            "type": ctype,
                            "state": cap.get("state") or {},
                            "status": C.STATUS_DONE,
                        }
                    )
                results.append({"id": did, "capabilities": cap_results})
        return results, publishes

    def state_blocks_for_topic(self, topic: str) -> List[Dict[str, Any]]:
        """Build partial device_state devices[] for a topic change."""
        out: List[Dict[str, Any]] = []
        with self._lock:
            # Retained fills the query cache; only a live MQTT echo is a
            # reportable change (callback_state). A quiet Modbus coil must
            # not emit here or Yandex gets a retained-burst flood.
            if scene_devices.is_virtual_scene_topic(topic):
                # `reportable: false` — a stray publish on a scenario command
                # topic must not become a device_state event for a switch
                # whose position we do not know.
                return out
            if self._wb_read_blocked(topic) or (_modbus_slave_topic(topic) and not self._mqtt_live.get(topic)):
                return out
            raw = self._fresh_payload(topic, age_retained=_modbus_slave_topic(topic))
            if raw is None:
                return out
            for did, kind, item in self._topic_map.get(topic, []):
                if kind == "capability":
                    block = converters.capability_mqtt_to_yandex(
                        str(item.get("type") or ""), raw, item.get("parameters"),
                        _item_inverted(item),
                        family=_item_carel_family(item),
                        mode_map=item.get("mode_map"),
                        range_scale=item.get("range_scale", 1.0),
                        yandex=self._profile == C.PROFILE_YANDEX,
                    )
                    if block:
                        out.append({"id": did, "capabilities": [block], "properties": []})
                else:
                    block = converters.property_mqtt_to_yandex(
                        str(item.get("type") or ""),
                        raw,
                        item.get("parameters"),
                        _item_scale(item),
                    )
                    if block:
                        out.append({"id": did, "capabilities": [], "properties": [block]})
        return out
