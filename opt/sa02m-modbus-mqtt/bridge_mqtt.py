"""MQTT publishing and the live value cache for the SA-02m bridge.

MQTTPublisher (Wiren Board conventions, availability tracking),
DeviceLiveCache (the /run snapshot mqtt_live.cgi reads), and the WB
precision/title helpers. Leaf module. Split out of modbus_mqtt_bridge.py
verbatim by the bridge decompose (backlog "Decompose worklist" — the entry
was the fastest-growing module across three audits).
"""

from __future__ import annotations

import json as _json
import os
import time
import threading
import logging
from collections import defaultdict
from contextlib import contextmanager
from contextvars import ContextVar
from pathlib import Path

import paho.mqtt.client as mqtt

from bridge_meta import DEVICE_BASE, control_meta_blob, device_meta_blob, live_cache_filename, start_live_cache_witness, valid_control_id, valid_device_id
from bridge_mqtt_session import PublicationSession, publication_metadata

log = logging.getLogger("bridge")

LIVE_CACHE_DIR = Path(os.environ.get("SA02M_MQTT_LIVE_CACHE", "/run/sa02m-modbus-mqtt"))


class DeviceLiveCache:
    """Снимок последних значений controls для быстрого mqtt_live.cgi (<10 ms)."""

    _lock = threading.Lock()
    _file_locks = defaultdict(threading.Lock)
    _changed = ContextVar('live_cache_changed', default=None)
    _controls: dict[str, dict[str, str]] = {}
    _units: dict[str, dict[str, str]] = {}
    _errors: dict[str, dict[str, str]] = {}
    _sensor_types: dict[str, dict[str, str]] = {}
    _sensor_type_confirmations: dict[str, dict[str, dict]] = {}
    _blocked_sensor_types: dict[str, set[str]] = {}
    _link_revision: dict[str, int] = {}
    # Absent until the device's first tracked read decides (mark_ok → True,
    # the offline transition → False): unknown is written as not ok below.
    _online: dict[str, bool | None] = {}
    _observed_at: dict[str, float] = {}
    _locations: dict[str, dict | None] = {}
    _lease_fd = None
    _cache_epoch = None

    @classmethod
    def open_read_witness(cls) -> None:
        cls.close_read_witness()
        try:
            cls._lease_fd, cls._cache_epoch = start_live_cache_witness(LIVE_CACHE_DIR)
        except (ImportError, OSError) as exc:
            # Do not stop ordinary Modbus polling or WB MQTT. A reader without
            # this evidence may only show unknown or use a witnessed wire sample.
            log.warning("live cache witness unavailable: %s", exc)

    @classmethod
    def close_read_witness(cls) -> None:
        with cls._lock:
            fd, cls._lease_fd, cls._cache_epoch = cls._lease_fd, None, None
        if fd is not None:
            os.close(fd)

    @classmethod
    def set_locations(cls, locations):
        with cls._lock:
            cls._locations = locations
            # A new registration pass has no observations from its readers yet.
            cls._observed_at.clear()
            cls._online.clear()

    @classmethod
    @contextmanager
    def flush_changes(cls):
        """Commit each changed device once, even if a later transaction raises ScanHold."""
        if cls._changed.get() is not None:
            yield
            return
        changed = set()
        token = cls._changed.set(changed)
        try:
            yield
        finally:
            cls._changed.reset(token)
            for device_id in changed:
                cls.flush_file(device_id)

    @classmethod
    def _note_change(cls, device_id):
        changed = cls._changed.get()
        if changed is not None:
            changed.add(device_id)

    @classmethod
    def set_online(cls, device_id: str, online: bool) -> None:
        with cls._lock:
            online = bool(online)
            previous = cls._online.get(device_id)
            if previous is not online and (previous is False or not online):
                # Declared loss revokes observations of *all* controls on this
                # device. Discard again on recovery: a diagnostic or queued
                # callback during the outage does not prove a new observation.
                cls._controls.pop(device_id, None)
                cls._sensor_type_confirmations.pop(device_id, None)
                cls._blocked_sensor_types.setdefault(device_id, set()).update(
                    cls._sensor_types.get(device_id, {}))
                if not online:
                    cls._link_revision[device_id] = cls._link_revision.get(device_id, 0) + 1
            cls._online[device_id] = online
            cls._observed_at[device_id] = time.time()
            cls._note_change(device_id)

    @classmethod
    def observations_snapshot(cls):
        with cls._lock:
            return {did: (state, cls._observed_at[did]) for did, state in cls._online.items()
                    if type(state) is bool and did in cls._observed_at}

    @classmethod
    def set_control(cls, device_id: str, name: str, value: str) -> None:
        with cls._lock:
            controls = cls._controls.setdefault(device_id, {})
            if value != controls.get(name):
                controls[name] = value
                cls._note_change(device_id)

    @classmethod
    def set_unit(cls, device_id: str, name: str, units: str) -> None:
        if not units:
            return
        with cls._lock:
            cls._units.setdefault(device_id, {})[name] = units

    @classmethod
    def drop_unit(cls, device_id: str, name: str) -> None:
        """Drop a cached unit so a type with no unit (code 0) does not keep the old one."""
        with cls._lock:
            bucket = cls._units.get(device_id)
            if bucket:
                bucket.pop(name, None)

    @classmethod
    def set_error(cls, device_id: str, name: str, err: str) -> None:
        with cls._lock:
            bucket = cls._errors.setdefault(device_id, {})
            if bucket.get(name, "") == err:
                return
            if err:
                bucket[name] = err
            else:
                bucket.pop(name, None)
            cls._note_change(device_id)

    @classmethod
    def set_sensor_type(cls, device_id: str, ai_index: int, code: int) -> None:
        with cls._lock:
            name = f"ai_{ai_index}"
            cls._sensor_types.setdefault(device_id, {})[name] = str(code)
            blocked = cls._blocked_sensor_types.get(device_id)
            if cls._online.get(device_id) is True and blocked is not None and name in blocked:
                blocked.remove(name)
                cls._note_change(device_id)

    @classmethod
    def confirm_sensor_type(cls, device_id, ai_index, code, receipt):
        with cls._lock:
            cls._sensor_type_confirmations.setdefault(device_id, {})[f"ai_{ai_index}"] = {
                "code": code, "receipt": receipt,
            }

    @classmethod
    def get_sensor_type(cls, device_id: str, ai_index: int, default=0):
        """Код типа датчика AI-канала (для масштабирования событий FMB)."""
        with cls._lock:
            raw = cls._sensor_types.get(device_id, {}).get(f"ai_{ai_index}", default)
        try:
            return int(raw)
        except (TypeError, ValueError):
            return default

    @classmethod
    def flush_file(cls, device_id: str) -> None:
        with cls._lock:
            file_lock = cls._file_locks[str(device_id)]
        # Hold the lock from taking the snapshot through replacement. A writer
        # for the same file must always snapshot after its predecessor's commit.
        with file_lock:
            cls._write_file(device_id)
        changed = cls._changed.get()
        if changed is not None:
            changed.discard(device_id)  # An explicit writeback flush already committed it.

    @classmethod
    def _write_file(cls, device_id: str) -> None:
        with cls._lock:
            controls = dict(cls._controls.get(device_id, {}))
            units = dict(cls._units.get(device_id, {}))
            errors = dict(cls._errors.get(device_id, {}))
            # The internal sensor map still serves the driver's decision
            # path. It must not be used as evidence in the browser after loss.
            blocked = cls._blocked_sensor_types.get(device_id, set())
            sensor_types = {name: code for name, code in cls._sensor_types.get(device_id, {}).items()
                            if name not in blocked}
            link_revision = cls._link_revision.get(device_id, 0)
            confirmations = dict(cls._sensor_type_confirmations.get(device_id, {}))
            online = cls._online.get(device_id)
            observed_at = cls._observed_at.get(device_id)
            cache_epoch = cls._cache_epoch
            location = cls._locations.get(str(device_id)) if observed_at is not None else None
        # Persist an explicit offline/empty snapshot, not the healthy file
        # from before the outage, even with no units or error metadata.
        if observed_at is None and not (controls or units or sensor_types or errors):
            return
        try:
            LIVE_CACHE_DIR.mkdir(parents=True, exist_ok=True)
            path = LIVE_CACHE_DIR / live_cache_filename(device_id)
            tmp = path.with_suffix(".json.tmp")
            payload = {
                # Unknown (never answered a tracked read) is NOT ok: the
                # 1.0.7.12 rule the bridge counters and the roster already
                # follow. The old `True` default let the raw readers of this
                # file (mqtt_live.cgi -> the MQTT tab's prefetchDeviceLive,
                # or a `cat` of it) take a device unplugged at bridge start
                # for a live one until its third failed read (bench 1.135,
                # 2026-10-29) — and every writer flushes, a writeback echo or
                # an FMB event included. The «Устройства» card was never
                # fooled: it also requires non-empty controls.
                "ok": online is True,
                "cache_epoch": cache_epoch,
                "link_revision": link_revision,
                "cache_monotonic": time.monotonic(),
                "observed_at": observed_at,
                "device": device_id,
                "poll_location": location,
                "source": "cache",
                "controls": controls,
                "units": units,
                "errors": errors,
                "sensor_types": sensor_types,
                "sensor_type_confirmations": confirmations,
                "ts": time.time(),
            }
            tmp.write_text(
                _json.dumps(payload, ensure_ascii=False), encoding="utf-8")
            tmp.replace(path)
        except (OSError, ValueError) as e:
            log.debug("live cache %s: %s", device_id, e)

# ── Default display digits per units ──────────────────────────────────────────
# Internal historical formatting policy; WB meta/precision is a step, not
# the number of decimal places. Keep existing decimal formatting independent.
_PRECISION_BY_UNITS: dict[str, str] = {
    "°C":    "1",  "°F":    "1",
    "V":     "3",  "kV":    "3",  "mV": "1",
    "A":     "3",  "mA":    "2",
    "W":     "1",  "kW":    "3",
    "kWh":   "3",  "Wh":    "1",
    "var":   "1",  "kvar":  "3",
    "VA":    "1",  "kVA":   "3",
    "Hz":    "2",
    "%":     "1",  "%, RH": "1",
    "kPa":   "2",  "Pa":    "0",  "mbar": "1", "bar": "3", "mmHg": "0",
    "kΩ":    "2",  "Ω":     "1",
    "ppm":   "1",  "ppb":   "2",
    "mg/m³": "2",
    "IAQ":   "1",
    "cm":    "0",  "m":     "2",
}

def _ctrl_precision(units: str) -> str | None:
    """Return the number of internal display digits, or None."""
    return _PRECISION_BY_UNITS.get(units)


def _wb_precision_step(units: str) -> str | None:
    digits = _ctrl_precision(units)
    if digits is None:
        return None
    places = int(digits)
    return "1" if places == 0 else "0." + "0" * (places - 1) + "1"


# ── WB conventions: bilingual title helper ────────────────────────────────────
def _make_title(label_ru: str, label_en: str = "") -> str:
    """Return JSON bilingual title if both provided, else plain string."""
    if label_en:
        return _json.dumps({"ru": label_ru, "en": label_en}, ensure_ascii=False)
    return label_ru


# ── WB conventions: /meta JSON blob assembly ──────────────────────────────────
# WB /meta JSON-blob assembly lives in bridge_meta.py (pure, stdlib-only); the
# stateful publish orchestration below feeds it the accumulated subtopic values.


# ── MQTTPublisher ──────────────────────────────────────────────────────────────
class MQTTPublisher:
    """Wiren Board MQTT publisher with availability tracking (wb-mqtt-serial style).

    Reliability features modelled on wb-mqtt-serial:
      * Last Will Testament — broker marks the bridge device offline if the
        process crashes or loses its connection, so consumers never trust
        stale retained data.
      * Per-device availability — a whole device is flagged offline via
        ``/devices/<id>/meta/error = "r"`` when it stops answering, and cleared
        on recovery (driven by the pollers' error back-off state machine).
      * Bridge status device — ``/devices/<bridge_id>/...`` exposes connection
        state and online/total device counters for monitoring.
    """

    _session = None

    def __init__(self, cfg: dict):
        self._broker = cfg.get("broker", "127.0.0.1")
        self._port   = int(cfg.get("port", 1883))
        self._client_id = cfg.get("client_id", "sa02m-modbus-bridge")
        self._qos    = int(cfg.get("qos", 1))
        self._retain = bool(cfg.get("retain", True))
        self._reconnect_delay = int(cfg.get("reconnect_delay_s", 5))
        self._availability = bool(cfg.get("availability", True))
        self._bridge_id = cfg.get("bridge_device_id", "sa02m-bridge")
        self._username = cfg.get("username") or None
        self._password = cfg.get("password") or None
        self._session = None
        self._ack_timeout = float(cfg.get("mqtt_ack_timeout_s", 3))
        self._command_ttl = float(cfg.get("mqtt_command_ttl_s", 3))
        self._lock   = threading.Lock()
        # D2 аудита (PublishSomeUnchanged wb-mqtt-serial): control публикуется
        # при изменении значения или раз в max_unchanged_interval; в live-кэш
        # значение пишется всегда. 0 — публиковать каждый полл (как раньше).
        self._unchanged_republish_s = float(
            cfg.get("max_unchanged_interval",
                    os.environ.get("SA02M_MQTT_UNCHANGED_REPUBLISH_S", "60")))
        self._last_pub: dict[tuple[str, str], tuple[str, float]] = {}

        # Availability bookkeeping
        self._device_online: dict[str, bool | None] = {}   # None = not answered yet
        self._poll_errors = 0
        self._bridge_meta_done = False
        # Последнее meta/error по каналу — не дублировать пустое «сброс ошибки» в MQTT.
        self._ctrl_errors: dict[tuple[str, str], str] = {}
        # WB /meta JSON blob: accumulate the per-control / per-device meta values
        # as their subtopics are published, then publish the assembled blob (the
        # *_pub caches dedup so a re-published identical blob is skipped). Fed by
        # the SAME values as the subtopics — see bridge_meta.control_meta_blob.
        self._ctrl_meta: dict[tuple[str, str], dict[str, str]] = {}
        self._ctrl_meta_pub: dict[tuple[str, str], str] = {}
        self._dev_meta: dict[str, dict[str, str]] = {}
        self._dev_meta_pub: dict[str, str] = {}

        try:
            # paho-mqtt >= 2.0: use VERSION2 to avoid deprecation warning
            self._client = mqtt.Client(
                callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                client_id=self._client_id,
            )
        except (AttributeError, TypeError):
            # paho-mqtt < 2.0
            self._client = mqtt.Client(client_id=self._client_id)
        if self._username:
            self._client.username_pw_set(self._username, self._password)
        self._client.on_connect    = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        # Last Will: MQTT allows exactly ONE will per connection, so use the
        # bridge device-level error as the unified offline signal — a monitor
        # watching /devices/+/meta/error catches a bridge crash the same way it
        # catches a single device going offline. ``connection`` is published
        # actively (1 while running, 0 on graceful stop).
        if self._availability:
            self._client.will_set(
                f"{DEVICE_BASE}/{self._bridge_id}/meta/error", "r",
                qos=1, retain=True,
            )
        self._connected = False
        # Track subscriptions for re-subscribe on reconnect
        self._subscriptions: dict[str, callable] = {}

    @property
    def bridge_id(self) -> str:
        return self._bridge_id

    # paho-mqtt v1: (client, userdata, flags, rc)
    # paho-mqtt v2: (client, userdata, connect_flags, reason_code, properties)
    # Using *_ absorbs the extra `properties` arg in v2.
    def _on_connect(self, client, userdata, flags, rc, *_):
        failed = rc.is_failure if hasattr(rc, "is_failure") else bool(rc)
        if failed:
            log.warning("MQTT connect failed: %s", rc)
            return
        self._connected = True
        log.info("MQTT connected to %s:%d", self._broker, self._port)
        for topic, cb in self._subscriptions.items():
            client.subscribe(topic, qos=1)
            client.message_callback_add(topic, cb)
        if self._availability:
            self._publish_bridge_status(online=True)

    # paho-mqtt v1: (client, userdata, rc)
    # paho-mqtt v2: (client, userdata, disconnect_flags, reason_code, properties)
    def _on_disconnect(self, client, userdata, flags_or_rc, *extra):
        self._connected = False
        rc = extra[0] if extra else flags_or_rc
        unexpected = rc.is_failure if hasattr(rc, "is_failure") else bool(rc)
        if unexpected:
            log.warning("MQTT unexpected disconnect: %s — reconnecting", rc)

    def connect(self) -> None:
        if self._session is not None:
            return
        if not hasattr(mqtt, "CallbackAPIVersion"):
            raise RuntimeError("verified MQTT state recovery requires paho-mqtt 2.x and MQTT 5")
        if self._qos != 1:
            log.warning("MQTT recovery uses QoS 1 for broker-confirmed publication (configured QoS=%s)", self._qos)
        session = PublicationSession(
            host=self._broker, port=self._port, client_id=self._client_id,
            bridge_id=self._bridge_id, availability=self._availability, retain=self._retain,
            username=self._username, password=self._password,
            retry_delay=self._reconnect_delay, ack_timeout=self._ack_timeout,
            command_ttl=self._command_ttl, unchanged_interval=self._unchanged_republish_s)
        self._session = session
        with self._lock:
            for did in self._device_online:
                session.register_device(did)
            for topic, cb in self._subscriptions.items():
                session.subscribe(topic, cb)
        session.start()
        # A temporarily unavailable broker must not stop physical polling,
        # nor must it cause the old client's outbound queue to be reused.
        session.connected.wait(2)

    def pub(self, topic: str, payload: str, retain: bool | None = None) -> None:
        r = self._retain if retain is None else retain
        if self._session is not None:
            self._session.set_static(topic, payload, r)
            return
        try:
            self._client.publish(topic, payload, qos=self._qos, retain=r)
        except Exception as e:
            log.debug("MQTT publish %s: %s", topic, e)

    def pub_meta(self, device_id: str, key: str, value: str) -> None:
        with self._lock, publication_metadata(self) as accepted:
            if not accepted:
                return
            self.pub(f"{DEVICE_BASE}/{device_id}/meta/{key}", value, retain=True)
            self._publish_device_meta_blob(device_id, key, value)

    def pub_control(self, device_id: str, name: str, value: str,
                    force: bool = False) -> None:
        DeviceLiveCache.set_control(device_id, name, value)
        if self._session is not None:
            self._session.observe_value(device_id, name, value, self._retain, force=force)
            return
        if self._unchanged_republish_s > 0 and not force:
            key = (device_id, name)
            now = time.monotonic()
            with self._lock:
                prev = self._last_pub.get(key)
                if (prev is not None and prev[0] == value
                        and now - prev[1] < self._unchanged_republish_s):
                    return
                self._last_pub[key] = (value, now)
        elif force:
            with self._lock:
                self._last_pub[(device_id, name)] = (value, time.monotonic())
        self.pub(f"{DEVICE_BASE}/{device_id}/controls/{name}", value)

    def pub_control_meta(self, device_id: str, name: str,
                         key: str, value: str) -> None:
        with self._lock, publication_metadata(self) as accepted:
            if not accepted:
                return
            if self._session is not None:
                self._session.register_control(device_id, name)
            self.pub(f"{DEVICE_BASE}/{device_id}/controls/{name}/meta/{key}",
                     value, retain=True)
            self._publish_control_meta_blob(device_id, name, key, value)

    def _publish_control_meta_blob(self, device_id: str, name: str,
                                   key: str, value: str) -> None:
        """Additively publish the WB control /meta JSON blob alongside the
        /meta/<key> subtopics — assembled from the same accumulated values,
        deduped, retained. Caller holds the publication lock."""
        topic_key = (device_id, name)
        meta = self._ctrl_meta.setdefault(topic_key, {})
        meta[key] = value
        blob = _json.dumps(control_meta_blob(meta),
                           ensure_ascii=False, sort_keys=True)
        if self._ctrl_meta_pub.get(topic_key) == blob:
            return
        self._ctrl_meta_pub[topic_key] = blob
        self.pub(f"{DEVICE_BASE}/{device_id}/controls/{name}/meta",
                 blob, retain=True)

    def _publish_device_meta_blob(self, device_id: str,
                                  key: str, value: str) -> None:
        """Additively publish the WB device /meta JSON blob ({driver,title})
        alongside the /meta/<key> subtopics — same accumulated values, deduped,
        retained. Caller holds the publication lock."""
        meta = self._dev_meta.setdefault(device_id, {})
        meta[key] = value
        blob_obj = device_meta_blob(meta)
        if not blob_obj:            # no driver/name yet — nothing to publish
            return
        blob = _json.dumps(blob_obj, ensure_ascii=False, sort_keys=True)
        if self._dev_meta_pub.get(device_id) == blob:
            return
        self._dev_meta_pub[device_id] = blob
        self.pub(f"{DEVICE_BASE}/{device_id}/meta", blob, retain=True)

    def pub_control_units(self, device_id: str, name: str, units: str) -> None:
        """Publish units + auto precision (WB conventions)."""
        if units:
            DeviceLiveCache.set_unit(device_id, name, units)
            self.pub_control_meta(device_id, name, "units", units)
            prec = _wb_precision_step(units)
            if prec is not None:
                self.pub_control_meta(device_id, name, "precision", prec)

    def pub_error(self, device_id: str, name: str, error: str) -> None:
        err = error if error else ""
        if self._session is not None:
            self._session.observe_error(device_id, name, err)
            DeviceLiveCache.set_error(device_id, name, err)
            return
        key = (device_id, name)
        with self._lock:
            prev = self._ctrl_errors.get(key)
            if prev == err:
                return
            if err == "" and prev is None:
                return
            self._ctrl_errors[key] = err
        self.pub(f"{DEVICE_BASE}/{device_id}/controls/{name}/meta/error",
                 err, retain=True)
        DeviceLiveCache.set_error(device_id, name, err)

    def control_names(self, device_id: str) -> list[str]:
        """Controls this process has published meta for on `device_id`."""
        with self._lock:
            return sorted(n for d, n in self._ctrl_meta if d == device_id)

    def clear_control_errors(self, device_id: str, names) -> None:
        """Publish retained meta/error="" once per control, so a flag an
        earlier bridge process left on the broker is taken back. pub_error()
        cannot do it: it skips a "" for a control this process never flagged
        (every healthy poll calls it). Called once per poller after setup();
        a control this process already flagged keeps its error."""
        for name in names:
            if self._session is not None:
                # Metadata during setup is not a successful hardware read.
                self._session.register_control(device_id, name)
                continue
            key = (device_id, name)
            with self._lock:
                if key in self._ctrl_errors:
                    continue
                self._ctrl_errors[key] = ""
            self.pub(f"{DEVICE_BASE}/{device_id}/controls/{name}/meta/error",
                     "", retain=True)
            DeviceLiveCache.set_error(device_id, name, "")

    def pub_device_error(self, device_id: str, error: str) -> None:
        """Device-level error flag (wb-mqtt-serial: whole device offline = "r")."""
        if self._session is not None:
            self._session.observe_device(device_id, not error)
            return
        self.pub(f"{DEVICE_BASE}/{device_id}/meta/error", error, retain=True)

    # --- Availability registry -------------------------------------------------

    def register_device(self, device_id: str) -> None:
        # Unknown (None) until the device answers — nothing is published here.
        # A stale retained device-level meta/error="r" left by a prior
        # process's shutdown()/LWT is cleared by the device's FIRST successful
        # read (mark_ok → device_online(True) from None), which keeps the
        # 1.0.5.63 guarantee — a healthy device answers at its first poll, so
        # the retained tree never keeps lying offline while the bridge reports
        # devices_online==total and the cloud watchdog floods — without the
        # lie it used to tell for a silent device: clearing "r" at
        # registration showed the unplugged Carel/LED/MTD on COM3 as online
        # from the restart until their first poll flagged them (bench 1.135,
        # 2026-10-29). A device that never answers keeps the retained "r" and
        # gets it re-asserted by the back-off machine after
        # offline_after_fails polls. Counters and the roster count unknown
        # as offline.
        with self._lock:
            self._device_online.setdefault(device_id, None)
        if self._session is not None:
            self._session.register_device(device_id)

    def device_online(self, device_id: str, online: bool) -> None:
        """Update one device's online state; refresh bridge counters on change.
        The first call after registration (unknown → online/offline) is a
        change and publishes like a transition."""
        with self._lock:
            changed = self._device_online.get(device_id) != online
            self._device_online[device_id] = online
        if not online:
            with self._lock:
                self._poll_errors += 1
        if self._availability and (changed or self._session is not None):
            self.pub_device_error(device_id, "" if online else "r")
        if changed and self._availability:
            self._publish_bridge_status(online=True)

    def refresh_observed_device(self, device_id):
        if self._session is not None:
            self._session.observe_device(device_id, True)

    def device_online_snapshot(self, *, include_unknown=False) -> dict:
        """Preserve unconfirmed registrations for readers that understand tri-state."""
        with self._lock:
            if include_unknown:
                return self._device_online.copy()
            return {did: v is True for did, v in self._device_online.items()}

    def _publish_bridge_status(self, online: bool) -> None:
        if not self._availability:
            return
        if not self._bridge_meta_done:
            self.pub_meta(self._bridge_id, "name", "SA-02m Modbus→MQTT bridge")
            self.pub_meta(self._bridge_id, "driver", "sa02m-modbus-mqtt")
            for ctrl, ctype in (("connection", "switch"),
                                ("devices_total", "value"),
                                ("devices_online", "value"),
                                ("poll_errors", "value")):
                self.pub_control_meta(self._bridge_id, ctrl, "type", ctype)
                self.pub_control_meta(self._bridge_id, ctrl, "readonly", "1")
            self._bridge_meta_done = True
        with self._lock:
            total = len(self._device_online)
            up = sum(1 for v in self._device_online.values() if v is True)  # unknown = offline
            errors = self._poll_errors
        if self._session is None:
            self.pub(f"{DEVICE_BASE}/{self._bridge_id}/controls/connection",
                     "1" if online else "0", retain=True)
        self.pub_control(self._bridge_id, "devices_total", str(total))
        self.pub_control(self._bridge_id, "devices_online", str(up))
        self.pub_control(self._bridge_id, "poll_errors", str(errors))
        if self._session is None:
            self.pub_device_error(self._bridge_id, "" if online else "r")

    def announce_bridge(self) -> None:
        self._publish_bridge_status(online=True)
        if self._session is not None:
            self._session.announce()

    def shutdown(self, device_ids: list[str]) -> None:
        """Graceful offline: mark bridge + all devices offline, then disconnect."""
        if self._session is not None:
            self._session.close()
            return
        if self._availability:
            for did in device_ids:
                self.pub_device_error(did, "r")
            self._publish_bridge_status(online=False)
        time.sleep(0.2)   # let final publishes flush
        try:
            self._client.loop_stop()
            self._client.disconnect()
        except Exception:
            pass

    def subscribe_writeback(self, device_id: str, name: str, callback) -> None:
        if not valid_device_id(device_id) or not valid_control_id(name, device_id):
            log.warning("Skipping unsafe MQTT writeback address: device %r, control %r", device_id, name)
            return
        topic = f"{DEVICE_BASE}/{device_id}/controls/{name}/on"
        with self._lock:
            self._subscriptions[topic] = callback
        if self._session is not None:
            self._session.subscribe(topic, callback)
            return
        self._client.subscribe(topic, qos=1)
        self._client.message_callback_add(topic, callback)
