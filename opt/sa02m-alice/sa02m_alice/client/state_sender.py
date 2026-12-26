"""Two-stage rate-limited device_state sender (clean-room algorithm)."""

from __future__ import annotations

import json
import logging
import os
import threading
import time
from collections import deque
from typing import Any, Callable, Dict, List, Optional, Set, Tuple

from ..common import constants as C

log = logging.getLogger("sa02m_alice.sender")

_CLOUD_AIR = frozenset(("temperature", "room_temperature", "outdoor_temperature", "co2_level", "co2",
                        "eco2", "eco2_level", "e_co2", "co2_equivalent",
                        "voc", "tvoc", "voc_level", "tvoc_level"))
_CLOUD_DISTANCE = frozenset(("target_distance", "detect_distance"))
_TARGET_DISTANCE = ("devices.properties.float", "target_distance")
_CLOUD_FLOATS = _CLOUD_AIR | _CLOUD_DISTANCE
_CLOUD_EVENTS = frozenset(("motion", "presence", "open", "contact", "gas", "smoke",
                           "fire", "water_leak", "flood", "flooding"))
_CLOUD_EDGE_LIMIT = 32

# Absent device = unchanged, None = outage, set = live instances accepted
# while reading the cache. A suppressed repeat leaves the set empty.
_SnapshotChanges = Dict[str, Optional[Set[Tuple[str, str]]]]


def _load_rates() -> Dict[str, Any]:
    path = os.path.join(os.path.dirname(__file__), "..", "common", "event_rates.json")
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except OSError:
        return {
            "capabilities": {"on_off": {"time_rate_s": 0.75}},
            "properties": {"float": {"time_rate_s": 300.0}, "event": {"time_rate_s": 0.01, "fast_batch_s": 0.1}},
            "batch": {"flush_normal_s": 1.0, "flush_fast_s": 0.1},
        }


def _norm_state(item: Dict[str, Any]) -> str:
    """The block's `state` as a canonical string — the value the batch carries,
    used to tell a changed capability from a repeat of the last sent one."""
    state = item.get("state") if isinstance(item, dict) else None
    try:
        return json.dumps(state, sort_keys=True, ensure_ascii=False, default=str)
    except (TypeError, ValueError):
        return repr(state)


def _cap_key(did: str, cap: Dict[str, Any]) -> str:
    """Budget key of a capability block: (device, type, instance)."""
    return "c:%s:%s:%s" % (did, str(cap.get("type") or ""), _instance_of(cap))


def _instance_of(item: Dict[str, Any]) -> str:
    """The Yandex instance of a converted block, read from `state`.

    `state.instance` is emitted by every converter; `parameters` is not — a
    float block omits it when the unit is falsy. Keying on `parameters` would
    therefore collapse exactly the multi-property devices this key exists for.
    """
    if not isinstance(item, dict):
        return ""
    state = item.get("state")
    if not isinstance(state, dict):
        return ""
    return str(state.get("instance") or "")


def _item_key(item: Dict[str, Any]) -> Tuple[str, str]:
    return str(item.get("type")), _instance_of(item)


class StateSender:
    """Stage1 per-topic rate → Stage2 batch flush → emit callback."""

    def __init__(
        self,
        emit: Callable[[Dict[str, Any]], None],
        rates: Optional[Dict[str, Any]] = None,
        *,
        clock: Optional[Callable[[], float]] = None,
        cloud: bool = False,
    ) -> None:
        self._cloud = cloud
        self._prior_edges = deque(maxlen=_CLOUD_EDGE_LIMIT)
        self._emit = emit
        self._rates = rates or _load_rates()
        self._clock = clock or time.monotonic
        self._lock = threading.RLock()
        self._last_sent: Dict[str, float] = {}
        # Last SENT capability value per (device, type, instance), normalised
        # exactly as it goes into the batch. A live change whose value differs
        # from it bypasses the per-instance budget (B4, 1.0.6.26): a snapshot
        # stamps the budget too, so without this the MQTT echo of a tap that
        # lands inside on_off.time_rate_s after a cadence tick was dropped and
        # no `live` frame ever left the board.
        self._last_value: Dict[str, str] = {}
        # One pending batch PER ORIGIN (origin -> device_id -> merged block):
        # a live report and a cadence snapshot landing in the same flush window
        # go out as two payloads, so a tap-confirming `live` change is never
        # relabelled `snapshot` by a coincident cache push — the cloud side
        # reads the tag per its own contract (cloud-device-control.md).
        self._pending: Dict[str, Dict[str, Dict[str, Any]]] = {}
        self._snapshot_changes: Optional[_SnapshotChanges] = None
        self._snapshot_invalid_distances: Set[str] = set()
        self._fast = False
        # Capability keys admitted ONLY by the change-bypass (their rate window
        # had not elapsed). They wait for the NORMAL flush and never ride the
        # 0.1 s fast cadence an event property latches — that is what bounds
        # them, by construction, to one report per flush_normal_s per key
        # (B6, 1.0.6.26). `_last_normal_flush` is when the last FULL flush ran.
        self._hold_for_normal: Set[str] = set()
        self._last_normal_flush = self._clock()
        self._stopped = True
        self._thread: Optional[threading.Thread] = None

    def start(self) -> None:
        with self._lock:
            if not self._stopped:
                return
            self._stopped = False
            self._thread = threading.Thread(target=self._loop, name="alice-state-sender", daemon=True)
            self._thread.start()

    def stop(self) -> None:
        with self._lock:
            self._stopped = True
            self._pending.clear()
            self._prior_edges.clear()
            if self._cloud:
                self._last_value.clear()
                self._last_sent.clear()
            self._hold_for_normal.clear()
            self._fast = False

    def _rate_for(self, kind: str, type_name: str) -> float:
        section = self._rates.get("capabilities" if kind == "capability" else "properties", {})
        short = type_name.rsplit(".", 1)[-1]
        conf = section.get(short) or section.get(type_name) or {}
        try:
            return float(conf.get("time_rate_s", 0.75))
        except (TypeError, ValueError):
            return 0.75

    def _is_event(self, type_name: str) -> bool:
        return type_name.endswith("event") or type_name == "devices.properties.event"

    def offer(self, devices: List[Dict[str, Any]]) -> None:
        """Accept partial device_state devices[] from registry (origin `live`)."""
        self._ingest(devices, bypass_rate=False, origin=C.ORIGIN_LIVE)

    def offer_cache_snapshot(self, read: Callable[[], List[Dict[str, Any]]]) -> None:
        """Keep newer MQTT reports ahead of a concurrent cache read.

        The cloud watchdog is the sole snapshot reader. Do not hold the
        sender lock across the catalogue walk. Remember intervening offers
        even if a fast flush already removed them from the queue. Commit
        the unaffected entries under the lock, then flush outside the guard.
        """
        if not self._cloud:
            self.offer_snapshot(read())
            return
        changed: _SnapshotChanges = {}

        def current(row):
            did = row["id"]
            return did not in changed or (changed[did] is not None and not row.get("error_code"))

        with self._lock:
            self._snapshot_changes = changed
        try:
            rows = read()
            with self._lock:
                ready = []
                for row in rows:
                    if not current(row):
                        continue
                    keys = changed.get(row["id"])
                    if row["id"] in self._snapshot_invalid_distances:
                        # An invalid sample says nothing about reachability.
                        keys = (keys or set()) | {_TARGET_DISTANCE}
                    if keys:
                        # Keep the history cadence for the card's other readings.
                        row = dict(row)
                        for field in ("capabilities", "properties"):
                            row[field] = [v for v in row[field] if _item_key(v) not in keys]
                    ready.append(row)
                self._snapshot_changes = None
                self.offer_snapshot(ready)
        finally:
            with self._lock:
                self._snapshot_changes = None
                self._snapshot_invalid_distances.clear()

    def offer_snapshot(self, devices: List[Dict[str, Any]]) -> None:
        """Same merge as offer; skip the per-instance rate, still stamp last_sent.

        Cloud alarm inputs reserve their live budget for actual publications.
        Other properties still consume the rate window. See _ingest for
        capability change bypass.

        Used after the MQTT retained-settle window and on the history cadence
        (`STATE_SNAPSHOT_S`) so reconnect and graphs both report the cache
        even when floats sit inside the live 300 s window. No-op if stopped.
        Tagged origin `snapshot` on the wire.
        """
        self._ingest(devices, bypass_rate=True, origin=C.ORIGIN_SNAPSHOT)

    def _drop_cloud_pending(self, did: str) -> None:
        # A snapshot stub is delivered before live data. Earlier values from
        # the now-disconnected device must not immediately undo that stub.
        for bucket in self._pending.values():
            bucket.pop(did, None)
        self._prior_edges = deque((d for d in self._prior_edges if d["id"] != did),
                                  maxlen=_CLOUD_EDGE_LIMIT)
        for key in list(self._last_sent):
            if key[2:].rsplit(":", 2)[0] == did:
                self._last_sent.pop(key)
                self._last_value.pop(key, None)
                self._hold_for_normal.discard(key)

    def invalidate_distances(self, device_ids: Set[str]) -> None:
        """Withdraw an invalidated distance without losing earlier motion."""
        with self._lock:
            if self._stopped or not self._cloud:
                return
            if self._snapshot_changes is not None:
                self._snapshot_invalid_distances.update(device_ids)
            for did in device_ids:
                key = "p:%s:%s:%s" % (did, *_TARGET_DISTANCE)
                self._last_sent.pop(key, None)
                self._last_value.pop(key, None)
                for origin, bucket in self._pending.items():
                    row = bucket.get(did)
                    if not row or row.get("error_code"):
                        continue
                    props = row["properties"]
                    distances = [p for p in props if _item_key(p) == _TARGET_DISTANCE]
                    if not distances:
                        continue
                    # Freeze only events that predate this bad sample. A later
                    # edge must not inherit their distance, or overwrite them.
                    motion = [p for p in props if origin == C.ORIGIN_LIVE
                              and _instance_of(p) in ("motion", "presence")
                              and self._is_event(str(p.get("type")))]
                    if motion:
                        self._prior_edges.append({"id": did, "capabilities": [],
                                                  "properties": motion + distances})
                    row["properties"] = [p for p in props if p not in distances and p not in motion]
                    if not row["properties"] and not row["capabilities"]:
                        del bucket[did]

    def _ingest(
        self, devices: List[Dict[str, Any]], *, bypass_rate: bool, origin: str
    ) -> None:
        now = self._clock()
        with self._lock:
            if self._stopped:
                return
            pending = self._pending.setdefault(origin, {})
            for dev in devices or []:
                if not isinstance(dev, dict) or not dev.get("id"):
                    continue
                did = str(dev["id"])
                error = str(dev.get("error_code") or "").strip()
                if error == C.ERR_DEVICE_UNREACHABLE:
                    if self._snapshot_changes is not None:
                        self._snapshot_changes[did] = None
                    if self._cloud:
                        self._drop_cloud_pending(did)
                    # A down-edge stub has no caps/props; dropping it (the
                    # pre-fix path) left the hub painting last-known °C
                    # until someone opened the widget and queried.
                    pending[did] = {
                        "id": did,
                        "capabilities": [],
                        "properties": [],
                        "error_code": error,
                    }
                    continue
                allowed_caps = []
                for cap in dev.get("capabilities") or []:
                    if not isinstance(cap, dict):
                        continue
                    ctype = str(cap.get("type") or "")
                    # Keyed by (device, type, INSTANCE): the platform rate is a
                    # per-property limit, so two instances of one type on one
                    # device each get their own budget. Keyed by type alone,
                    # a multi-reading device refreshed one reading per window.
                    key = _cap_key(did, cap)
                    rate = self._rate_for("capability", ctype)
                    norm = _norm_state(cap)
                    # The budget suppresses a REPEAT of the value last sent; a
                    # value that changed goes out regardless (the tap's echo
                    # is exactly that) — but a report admitted by the bypass
                    # alone is scheduled on the NORMAL flush only (see _tick /
                    # _split_fast_lane), so the per-key ceiling is one such
                    # report per flush_normal_s (1.0 s) by construction, inside
                    # Yandex's 0.75 s on_off floor, even while an event
                    # property has the 0.1 s fast cadence latched.
                    changed = self._last_value.get(key) != norm
                    in_window = (now - self._last_sent.get(key, 0.0)) < rate
                    if not bypass_rate and in_window:
                        if not changed:
                            continue
                        self._hold_for_normal.add(key)
                    self._last_sent[key] = now
                    self._last_value[key] = norm
                    allowed_caps.append(cap)
                allowed_props = []
                for prop in dev.get("properties") or []:
                    if not isinstance(prop, dict):
                        continue
                    ptype = str(prop.get("type") or "")
                    inst = _instance_of(prop)
                    key = "p:%s:%s:%s" % (did, ptype, inst)
                    rate = self._rate_for("property", ptype)
                    event = self._is_event(ptype) and inst in _CLOUD_EVENTS
                    monitored = self._cloud and (event or (ptype == "devices.properties.float"
                                                          and inst in _CLOUD_FLOATS))
                    if monitored and not bypass_rate:
                        # Only an actual MQTT publication spends this cloud
                        # budget. Air readings coalesce at normal cadence.
                        norm = _norm_state(prop)
                        if inst in _CLOUD_DISTANCE:
                            rate = 0.1  # a new live target can be at the same distance
                        if (self._last_value.get(key) == norm
                                and now - self._last_sent.get(key, 0.0) < rate):
                            continue
                        self._last_value[key] = norm
                        if inst in _CLOUD_AIR:
                            self._hold_for_normal.add(key)
                    elif not bypass_rate and now - self._last_sent.get(key, 0.0) < rate:
                        continue
                    if not (monitored and bypass_rate):
                        self._last_sent[key] = now
                    allowed_props.append(prop)
                    if self._is_event(ptype):
                        self._fast = True
                if self._snapshot_changes is not None:
                    keys = self._snapshot_changes.setdefault(did, set())
                    if keys is not None:
                        keys.update(_item_key(item) for item in allowed_caps + allowed_props)
                if not allowed_caps and not allowed_props:
                    continue
                merged = pending.setdefault(
                    did, {"id": did, "capabilities": [], "properties": []}
                )
                # last_value wins per (type, instance) — keyed on type alone,
                # two float blocks of one device collapsed into one and the
                # earlier reading was silently lost from the batch.
                def _merge(dst_key: str, items: List[Dict[str, Any]]) -> None:
                    by_key = {
                        _item_key(x): x
                        for x in merged[dst_key]
                        if isinstance(x, dict)
                    }
                    for it in items:
                        by_key[_item_key(it)] = it
                    merged[dst_key] = list(by_key.values())

                _merge("capabilities", allowed_caps)
                if self._cloud and not bypass_rate:
                    # A contact can open and close before the next flush.
                    # Emit its preceding state separately, in arrival order.
                    for prop in allowed_props:
                        inst = _instance_of(prop)
                        if inst in _CLOUD_EVENTS and self._is_event(str(prop.get("type"))):
                            earlier = next((p for p in merged["properties"]
                                            if _instance_of(p) == inst and p.get("type") == prop.get("type")), None)
                            if earlier and _norm_state(earlier) != _norm_state(prop):
                                previous = [earlier]
                                if inst in ("motion", "presence"):
                                    distance = [p for p in merged["properties"] if _instance_of(p) in _CLOUD_DISTANCE]
                                    previous.extend(distance)
                                    merged["properties"] = [p for p in merged["properties"] if p not in distance]
                                self._prior_edges.append({"id": did, "capabilities": [], "properties": previous})
                        _merge("properties", [prop])
                else:
                    _merge("properties", allowed_props)

    def flush_now(self) -> None:
        with self._lock:
            self._flush_unlocked()

    def _has_pending(self) -> bool:
        return bool(self._prior_edges) or any(self._pending.values())

    def _split_fast_lane(self, bucket: Dict[str, Dict[str, Any]]) -> List[Dict[str, Any]]:
        """Fast-cadence flush of one origin bucket: take everything EXCEPT the
        capabilities admitted by the change-bypass, which stay pending (and
        keep merging) until the next full flush."""
        out: List[Dict[str, Any]] = []
        for did in list(bucket.keys()):
            block = bucket[did]
            if self._cloud and block.get("error_code") == C.ERR_DEVICE_UNREACHABLE:
                out.append(bucket.pop(did))
                continue
            held: List[Dict[str, Any]] = []
            free: List[Dict[str, Any]] = []
            for cap in block.get("capabilities") or []:
                (held if _cap_key(did, cap) in self._hold_for_normal else free).append(cap)
            held_props = []
            props = []
            for prop in block.get("properties") or []:
                key = "p:%s:%s:%s" % (did, prop.get("type"), _instance_of(prop))
                (held_props if key in self._hold_for_normal else props).append(prop)
            if free or props:
                out.append({"id": did, "capabilities": free, "properties": props})
            if held or held_props:
                bucket[did] = {"id": did, "capabilities": held, "properties": held_props}
            else:
                del bucket[did]
        return out

    def _flush_unlocked(self, *, fast_only: bool = False) -> None:
        """Emit what is due. `fast_only` (a 0.1 s step inside the normal
        window) leaves the bypass-admitted capabilities pending; a full flush
        (the normal cadence, or flush_now) emits everything."""
        if not self._has_pending():
            self._pending.clear()
            self._fast = False
            if not fast_only:
                self._hold_for_normal.clear()
                self._last_normal_flush = self._clock()
            return
        # Snapshot FIRST, live LAST — defence in depth, not a requirement:
        # the current cloud hub confirms a tap on the last `live` frame
        # (newer than the command, live value AND current value both equal
        # the commanded one), so push order does not affect confirmation
        # (the rule's one home: the cloud repo's
        # docs/contracts/cloud-device-control.md §Подтверждение). An older
        # hub kept only the last `origin` per device, and there a snapshot
        # carrying the tapped device (it is the whole cache) sent after the
        # live frame would have masked it. Only these two origins exist
        # (offer / offer_snapshot).
        order = [C.ORIGIN_SNAPSHOT, C.ORIGIN_LIVE]
        batches = []
        for origin in order:
            if origin == C.ORIGIN_LIVE and self._prior_edges:
                batches.extend((origin, [edge]) for edge in self._prior_edges)
                self._prior_edges.clear()
            bucket = self._pending.get(origin)
            if not bucket:
                continue
            if fast_only:
                devices = self._split_fast_lane(bucket)
            else:
                devices = list(bucket.values())
                bucket.clear()
            if devices:
                batches.append((origin, devices))
        if not fast_only:
            self._pending.clear()
            self._hold_for_normal.clear()
            self._last_normal_flush = self._clock()
        self._fast = False
        ts = int(time.time())
        for origin, devices in batches:
            payload = {"ts": ts, "origin": origin, "payload": {"devices": devices}}
            try:
                self._emit(payload)
            except Exception as exc:
                # The emit callback already reports a dead socket; anything
                # else here is a bug worth a line, never a silent drop.
                log.error("device_state (%s, %d device(s)) emit failed: %s", origin, len(devices), exc)

    def _tick(self) -> float:
        """One scheduler step (caller holds the lock): flush what is due and
        return the sleep before the next step. Split out of _loop so the
        cadence runs on the injectable clock — the ceiling test drives it.

        `_fast` is read BEFORE the flush clears it, so an event burst keeps
        the 0.1 s cadence as long as events keep arriving. A fast step inside
        the normal window flushes the fast lane only (events, floats, rate-
        passed capabilities); once flush_normal_s has elapsed since the last
        full flush the step is a full flush and the held capabilities leave.
        """
        batch = self._rates.get("batch") or {}
        normal = float(batch.get("flush_normal_s", 1.0))
        fast = float(batch.get("flush_fast_s", 0.1))
        use_fast = bool(self._fast)
        fast_only = use_fast and (self._clock() - self._last_normal_flush) < normal
        if self._has_pending():
            self._flush_unlocked(fast_only=fast_only)
        return fast if use_fast else normal

    def _loop(self) -> None:
        while True:
            with self._lock:
                # A fast reconnect can restart the sender while this worker sleeps.
                if self._stopped or self._thread is not threading.current_thread():
                    return
                delay = self._tick()
            time.sleep(max(0.05, delay))
