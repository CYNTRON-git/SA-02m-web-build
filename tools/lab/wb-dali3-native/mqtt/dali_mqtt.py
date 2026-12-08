"""Original SA-02m DALI MQTT boundary. No port selection, discovery or requalification."""
from __future__ import annotations

import json
import re
import secrets
import threading
import time
from collections import deque
from dataclasses import dataclass
from types import MappingProxyType
from typing import Protocol

_ID = re.compile(r"[a-z][a-z0-9]*(?:_[a-z0-9]+){0,3}\Z", re.ASCII)
_REQUEST = re.compile(r"[a-zA-Z0-9][a-zA-Z0-9_-]{7,47}\Z", re.ASCII)
_TOKEN = re.compile(r"[0-9a-f]{32}\Z", re.ASCII)
MAX_PAYLOAD, MAX_REQUESTS, MAX_QUEUE = 512, 256, 32
GRANT_SECONDS, ARM_SECONDS = 5, 60


def _elapsed():
    # Linux CLOCK_BOOTTIME includes suspend; queued commands must not wake up young.
    if hasattr(time, "CLOCK_BOOTTIME"):
        return time.clock_gettime(time.CLOCK_BOOTTIME)
    return time.monotonic()


def _identifier(s):
    if type(s) is not str or len(s) > 48 or not _ID.fullmatch(s):
        raise ValueError("invalid configured MQTT id")
    return s


def _number(value, low, high):
    return type(value) is int and low <= value <= high


def _json(obj):
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def _mapping(pairs):
    out = {}
    for key, value in pairs:
        if key in out:
            raise ValueError("duplicate key")
        out[key] = value
    return out


def _request(payload, keys):
    if type(payload) is not bytes or not 1 <= len(payload) <= MAX_PAYLOAD:
        return None
    try:
        doc = json.loads(payload.decode("ascii"), object_pairs_hook=_mapping)
        if type(doc) is not dict or set(doc) != keys:
            return None
        if type(doc["id"]) is not str or not _REQUEST.fullmatch(doc["id"]):
            return None
        if not _number(doc["level"], 0, 254):
            return None
        for key in ("epoch", "nonce"):
            if key in doc and (type(doc[key]) is not str or not _TOKEN.fullmatch(doc[key])):
                return None
        return doc
    except (UnicodeError, ValueError, RecursionError):
        return None


class Backend(Protocol):
    def query(self, bus: int, address: int) -> int: ...
    def set_level(self, bus: int, address: int, level: int) -> int: ...
    # MQTT-active backends must check authorize at the transport submission boundary.
    def set_level_guarded(self, bus: int, address: int, level: int, authorize) -> int: ...


@dataclass(frozen=True)
class Light:
    device_id: str
    bus: int
    address: int

    def __post_init__(self):
        _identifier(self.device_id)
        if not _number(self.bus, 1, 3) or not _number(self.address, 0, 63):
            raise ValueError("expected DALI bus 1..3 and short address 0..63")


@dataclass(frozen=True)
class Job:
    light: Light
    epoch: str
    arm_revision: int
    label: str | None = None
    level: int | None = None
    expires: float = 0


@dataclass(frozen=True)
class Grant:
    label: str
    level: int
    token: str
    expires: float


class DaliMqttService:
    """One local broker/namespace, one serial engine, at most one dispatched job.

    A sink(topic, str_payload, retain)->bool means local enqueue only. It must not
    block or wait for PUBACK. A backend must have finite I/O deadlines and may not
    retry an uncertain DALI output. The MQTT layer does not retry any backend call.
    """
    def __init__(self, backend: Backend, lights, *, enable_commands=False, instance_id="sa02m",
                 fresh_seconds=30, clock=_elapsed, trusted_error_type=None):
        owned, physical = {}, set()
        for light in lights:
            if type(light) is not Light or light.device_id in owned:
                raise ValueError("duplicate id or invalid light")
            target = (light.bus, light.address)
            if target in physical:
                raise ValueError("duplicate physical light")
            if light.device_id == "availability":
                raise ValueError("reserved device id")
            owned[light.device_id] = light
            physical.add(target)
        if not owned or len(owned) > 192 or type(enable_commands) is not bool:
            raise ValueError("expected 1..192 explicitly mapped lights and a boolean switch")
        if not _number(fresh_seconds, 1, 3600):
            raise ValueError("fresh_seconds must be an integer in 1..3600")
        self.lights = MappingProxyType(owned)
        if trusted_error_type is not None and (not isinstance(trusted_error_type, type) or
                not issubclass(trusted_error_type, Exception) or trusted_error_type is Exception):
            raise ValueError("expected concrete native DALI error class")
        self._native_error = trusted_error_type
        self._enable = enable_commands
        self._allow_arm = False
        self._projection_ready = False
        self.prefix = "/cyntron/dali/v1/" + _identifier(instance_id)
        self._backend, self._clock, self._fresh = backend, clock, fresh_seconds
        self._routes = ({self.topic(i, kind): (i, kind) for i in owned
                         for kind in ("prepare", "commit")} if enable_commands else {})
        self._lock = threading.RLock()
        self._queue = deque()
        self._busy = None
        self._epoch = None
        self._ack = False
        self._arm_revision = 0
        self._arm_until = 0.0
        self._grants, self._ids = {}, set()
        self._read_errors = dict.fromkeys(owned, "r")
        self._write_errors = set()
        self._sampled = {}
        self._sink = None
        self._transport_ok = lambda: False

    def topic(self, device_id, suffix):
        return f"{self.prefix}/{device_id}/{suffix}"

    @property
    def availability_topic(self):
        return self.prefix + "/availability"

    @property
    def subscriptions(self):
        return tuple(self._routes)

    def _send(self, topic, payload, retained=False):
        if self._sink is None:
            return False
        try:
            return bool(self._sink(topic, payload, retained))
        except (OSError, RuntimeError, ValueError):
            return False

    def _reply(self, ident, req_id, status, **other):
        return self._send(self.topic(ident, "reply"), _json({
            "v": 1, "id": req_id, "epoch": self._epoch, "status": status, **other}))

    def _quality(self, ident):
        flag = self._read_errors[ident] + ("w" if ident in self._write_errors else "")
        result = self._send(f"/devices/{ident}/controls/level/meta/error", flag, True)
        return self._send(f"/devices/{ident}/meta/error", flag, True) and result

    def _observe(self, ident, quality, actual=None):
        data = {"v": 1, "epoch": self._epoch, "quality": quality, "level": actual,
                "time_unix_ms": time.time_ns() // 1_000_000, "max_age_ms": self._fresh * 1000}
        self._send(self.topic(ident, "observation"), _json(data))

    def connected(self, sink, *, transport_ok=lambda: True):
        """Begin a NEW generation. No device I/O; no implicit grant, arm or readiness."""
        with self._lock:
            self.disconnected()
            self._sink = sink
            self._transport_ok = transport_ok
            self._epoch = secrets.token_hex(16)
            projection_ready = True
            def emit(topic, payload, retained=True):
                nonlocal projection_ready
                projection_ready = self._send(topic, payload, retained) and projection_ready
            for ident in self.lights:
                self._read_errors[ident] = "r"
                dev = f"/devices/{ident}"
                control = dev + "/controls/level"
                projection_ready = self._quality(ident) and projection_ready
                emit(dev + "/meta", _json({"driver": "sa02m_native_dali",
                           "title": {"en": ident, "ru": ident}}), True)
                emit(dev + "/meta/name", ident, True)
                emit(control + "/meta", _json({"type": "range", "min": 0, "max": 254,
                           "readonly": True, "order": 1,
                           "title": {"en": "Actual DALI level", "ru": "Фактический уровень DALI"}}), True)
                for key, value in (("type", "range"), ("min", "0"), ("max", "254"),
                                   ("readonly", "1"), ("order", "1")):
                    emit(control + "/meta/" + key, value, True)
                self._observe(ident, "unobserved")
            emit(self.availability_topic, _json({"state": "starting", "epoch": self._epoch}))
            self._projection_ready = projection_ready
            return self._epoch

    def subscription_ready(self, epoch, *, allow_arm=False):
        with self._lock:
            if (self._epoch is None or self._epoch != epoch or not self._projection_ready or
                    not self._send(self.availability_topic, _json({"state":"online","epoch":epoch}), True)):
                self._ack = self._allow_arm = False
                return False
            self._ack = True
            self._allow_arm = allow_arm is True
            return True

    def disconnected(self):
        with self._lock:
            self.disarm()
            self._queue.clear()
            self._sampled.clear()
            self._epoch = self._sink = None
            self._transport_ok = lambda: False
            self._ack = self._allow_arm = self._projection_ready = False
            # A dispatched backend call has a separate bound/lease and cannot be undone.
            # Its late completion cannot publish into a replacement connection.

    def announce_offline(self):
        with self._lock:
            return self._send(self.availability_topic, _json({"state": "offline"}), True)

    def disarm(self):
        with self._lock:
            self._arm_until = 0
            self._arm_revision += 1
            self._grants.clear()
            self._ids.clear()
            self._queue = deque(job for job in self._queue if job.level is None)

    def arm(self):
        """Explicit local operation, expiry 60 seconds. Never called by MQTT."""
        with self._lock:
            if (not self._enable or not self._allow_arm or not self._ack or self._epoch is None
                    or self._busy is not None or not callable(getattr(self._backend, "set_level_guarded", None))):
                return False
            self.disarm()
            self._arm_until = self._clock() + ARM_SECONDS
            return True

    def refresh(self, ident):
        """Queue a query only. No implicit requalification or actuation."""
        with self._lock:
            if not self._ack or type(ident) is not str or ident not in self.lights:
                return False
            if len(self._queue) >= MAX_QUEUE or any(job.light.device_id == ident and
                    job.level is None for job in self._queue):
                return False
            self._queue.append(Job(self.lights[ident], self._epoch, self._arm_revision))
            return True

    def receive(self, topic, payload, *, retain=False, duplicate=False):
        """Paho network-thread boundary. Never calls a hardware backend."""
        with self._lock:
            route = self._routes.get(topic)
            if not route or not self._ack or retain or duplicate or self._epoch is None:
                return False
            ident, kind = route
            keys = {"id", "level"} if kind == "prepare" else {"id", "level", "epoch", "nonce"}
            doc = _request(payload, keys)
            if doc is None:  # no untrusted correlation or response topic
                return False
            label, level, now = doc["id"], doc["level"], self._clock()
            if now >= self._arm_until:
                self._reply(ident, label, "not_armed")
                return False
            grant = self._grants.get(ident)
            if kind == "prepare":
                # Refuse reuse within an arm window (even for another mapping). No eviction.
                if label in self._ids:
                    self._reply(ident, label, "id_used")
                    return False
                if len(self._ids) >= MAX_REQUESTS or (grant and now < grant.expires):
                    self._reply(ident, label, "busy")
                    return False
                self._ids.add(label)
                expiry = min(self._arm_until, now + GRANT_SECONDS)
                grant = Grant(label, level, secrets.token_hex(16), expiry)
                self._grants[ident] = grant
                return self._reply(ident, label, "challenge", level=level, nonce=grant.token,
                                   ttl_ms=max(0, int((expiry-now)*1000)))
            if (not grant or now >= grant.expires or grant.label != label or grant.level != level
                    or self._epoch != doc["epoch"] or not secrets.compare_digest(grant.token, doc["nonce"])):
                self._reply(ident, label, "invalid_grant")
                return False
            del self._grants[ident]  # consume before admission and never reinsert on failure
            if len(self._queue) >= MAX_QUEUE:
                self._reply(ident, label, "busy")
                return False
            self._queue.append(Job(self.lights[ident], self._epoch, self._arm_revision,
                                   label, level, grant.expires))
            self._reply(ident, label, "accepted", level=level)  # NOT physical confirmation
            return True

    def expire_samples(self):
        with self._lock:
            for ident, when in list(self._sampled.items()):
                if self._clock() - when >= self._fresh:
                    del self._sampled[ident]
                    self._read_errors[ident] = "p"
                    self._quality(ident)
                    self._observe(ident, "stale")

    def work_once(self):
        with self._lock:
            if not self._queue or self._busy is not None:
                return False
            job = self._queue.popleft()
            if job.epoch != self._epoch or not self._ack:
                return True
            ident, write = job.light.device_id, job.level is not None
            if write and (job.arm_revision != self._arm_revision or
                          self._clock() >= min(self._arm_until, job.expires)):
                self._reply(ident, job.label, "expired")
                return True
            self._busy = job  # dispatch boundary, must not start a parallel call
        actual = None
        failure = "effect_unknown" if write else "read_failed"
        try:
            try:
                if write:
                    def authorize():
                        # Engine calls this after its preflight, immediately before
                        # handing its only DAPC slot to the transport. Already handed-
                        # off bytes cannot be recalled by MQTT or a new connection.
                        with self._lock:
                            return (self._epoch == job.epoch and self._ack and self._allow_arm
                                    and self._busy is job and self._arm_revision == job.arm_revision
                                    and self._clock() < min(self._arm_until, job.expires)
                                    and self._transport_ok() is True)
                    actual = self._backend.set_level_guarded(
                        job.light.bus, job.light.address, job.level, authorize)
                else:
                    actual = self._backend.query(job.light.bus, job.light.address)
                if not _number(actual, 0, 254):
                    actual = None
            except Exception as exc:
                # The engine may affirm a command did not reach its slot; by default
                # any write failure represents an uncertain effect, not a rejected write.
                if write and self._native_error is not None and isinstance(exc, self._native_error):
                    if getattr(exc, "actuation_possible", None) is False:
                        failure = "not_dispatched"
                    elif (getattr(exc, "code", None) == "readback_mismatch" and
                            _number(getattr(exc, "requested", None), 0, 254) and
                            exc.requested == job.level and _number(getattr(exc, "observed", None), 0, 254)
                            and exc.observed != job.level):
                        actual = exc.observed
            with self._lock:
                if self._epoch != job.epoch or not self._ack:
                    return True  # stale connection must not overwrite newer observation
                if actual is None:
                    self._sampled.pop(ident, None)
                    self._read_errors[ident] = "r"
                    if write:
                        self._write_errors.add(ident)
                    self._quality(ident)
                    self._observe(ident, failure)
                    if write:
                        self._reply(ident, job.label, failure, level=job.level)
                    return True
                self._read_errors[ident] = ""
                if write:
                    if actual == job.level:
                        self._write_errors.discard(ident)
                    else:
                        self._write_errors.add(ident)
                self._sampled[ident] = self._clock()
                # Publish the new value BEFORE removing stale flags. If local enqueue
                # fails, keep/mark historical status; do not congratulate the old scalar.
                # Neither topic proves broker delivery; the observation is an atomic record.
                if not self._send(f"/devices/{ident}/controls/level", str(actual), True):
                    self._read_errors[ident] = "r"
                self._quality(ident)
                self._observe(ident, "observed", actual)
                if write:
                    self._reply(ident, job.label, "confirmed" if actual == job.level else
                                "readback_mismatch", level=job.level, actual=actual)
                return True
        finally:
            with self._lock:
                self._busy = None


def _batches(topics, server_max=2048):
    # Bound MQTT packet construction (fixed header up to 5 bytes, 2-byte MID,
    # one property-length byte, and for each ASCII filter 2-byte length + options).
    if type(server_max) is not int or server_max < 1:
        raise ValueError("invalid maximum packet size")
    limit = min(2048, server_max)
    current, size = [], 8
    for topic in topics:
        item_size = 3 + len(topic.encode("ascii"))
        if item_size + 8 > limit:
            raise ValueError("single topic exceeds broker packet limit")
        if size + item_size > limit:
            yield current
            current, size = [], 8
        current.append(topic)
        size += item_size
    if current:
        yield current


class PahoBridge:
    """Exclusive caller-owned Paho 2.x client, CallbackAPIVersion.VERSION2.

    No persistence, no sync waits inside callbacks, never subscribes to legacy /on.
    Active RPC requires MQTT 5 clean_start=True/zero session expiry and exact RAP subscriptions; v3 is read-only.
    """
    def __init__(self, service, client, *, command_acl_verified=False):
        if type(command_acl_verified) is not bool:
            raise ValueError("explicit, independently verified broker ACL required")
        if (getattr(getattr(client, "callback_api_version", None), "value", None) != 2 or
                client.protocol not in (4, 5) or client.is_connected()):
            raise ValueError("use a new Paho 2.x client with VERSION2 callbacks and MQTTv311 or MQTTv5")
        self.service, self.client = service, client
        self._session_fresh = False
        self._acl_verified = command_acl_verified
        self.ready = threading.Event()
        self._wake, self._stop = threading.Event(), threading.Event()
        self._thread = None
        self._guard = threading.RLock()
        self._sub = {}
        self._epoch = None
        self._started = False
        client.will_set(service.availability_topic, _json({"state": "offline"}), qos=0, retain=True)
        client.on_connect, client.on_subscribe = self._connect, self._subscribe
        client.on_disconnect, client.on_message = self._disconnect, self._message

    def start(self):
        with self._guard:
            if self._started or self._stop.is_set():
                raise RuntimeError("bridge is single-use")
            self._started = True
            self._thread = threading.Thread(target=self._run, name="sa02m-dali-queue", daemon=True)
            self._thread.start()

    def _run(self):
        while not self._stop.is_set():
            self._wake.wait(.1)
            self._wake.clear()
            self.service.expire_samples()
            if not self.client.is_connected():
                continue
            while not self._stop.is_set() and self.client.is_connected() and self.service.work_once():
                self.service.expire_samples()

    def _publish(self, topic, data, retained):
        # No QoS1 offline queue: lack of a local connection never queues a later state.
        if not self.client.is_connected():
            return False
        return self.client.publish(topic, data, qos=0, retain=retained).rc == 0

    def _drop(self):
        self.ready.clear()
        self._sub.clear()
        self._epoch = None
        self._session_fresh = False
        self.service.disconnected()

    def _credentialled(self):
        # Scoped to Paho 2.x; fail closed if a newer client lacks a required attribute.
        # This is NOT a broker audit: an operator must qualify a separate broker
        # instance and all its ACLs out of band before setting _acl_verified.
        local_socket = (self.client.transport == "unix" and self.client.host.startswith("/")
                        and "\x00" not in self.client.host and callable(self.client.on_socket_open))
        lab_loopback = (self.client.transport == "tcp" and self.client.host in ("127.0.0.1", "::1")
                        and self.client.port not in (1883, 1884))
        return (self._acl_verified and self._session_fresh and self.client.protocol == 5 and
                (local_socket or lab_loopback) and
                getattr(self.client, "_clean_start", None) is True and
                hasattr(self.client, "_connect_properties") and
                getattr(self.client._connect_properties, "SessionExpiryInterval", 0) == 0 and
                bool(getattr(self.client, "_client_id", None)) and
                bool(self.client.username) and bool(self.client.password))

    def _connect(self, client, userdata, flags, reason, properties):
        with self._guard:
            self._drop()
            if reason.is_failure or not self._started or self._stop.is_set():
                return
            self._session_fresh = (getattr(flags, "session_present", None) is False and
                                    getattr(properties, "SessionExpiryInterval", 0) == 0)
            self._epoch = self.service.connected(
                self._publish, transport_ok=lambda: self.ready.is_set() and not self._stop.is_set()
                and client.is_connected())
            inputs = self.service.subscriptions if self._credentialled() else ()
            if inputs:
                from paho.mqtt.subscribeoptions import SubscribeOptions
                opt = SubscribeOptions(qos=0, noLocal=True, retainAsPublished=True, retainHandling=2)
                try:
                    for part in _batches(inputs, getattr(properties, "MaximumPacketSize", 2048)):
                        rc, mid = client.subscribe([(t, opt) for t in part])
                        if rc != 0 or mid is None or mid in self._sub:
                            raise ValueError("subscription not queued")
                        self._sub[mid] = (self._epoch, len(part))
                except (ValueError, RuntimeError, OSError):
                    self.service.announce_offline()
                    self._drop()
            elif self.service.subscription_ready(self._epoch):
                self.ready.set()
            else:
                self.service.announce_offline()
                self._drop()

    def _subscribe(self, client, userdata, mid, reasons, properties):
        with self._guard:
            pending = self._sub.pop(mid, None)
            if not pending or pending[0] != self._epoch:
                return
            if len(reasons) == pending[1] and all(getattr(r, "value", None) == 0 for r in reasons):
                if self._sub:
                    return  # all exact filters, not only the first chunk, require grants
                if self.service.subscription_ready(self._epoch, allow_arm=self._credentialled()):
                    self.ready.set()
                    return
            self.service.announce_offline()
            self._drop()

    def _disconnect(self, client, userdata, flags, reason, properties):
        with self._guard:
            self._drop()
            self._wake.set()

    def _message(self, client, userdata, msg):
        if self.ready.is_set() and not self._stop.is_set() and client.is_connected():
            if self.service.receive(msg.topic, msg.payload, retain=msg.retain, duplicate=msg.dup):
                self._wake.set()

    def arm(self):
        with self._guard:
            return (self.ready.is_set() and not self._stop.is_set() and
                    self.client.is_connected() and self._credentialled() and self.service.arm())

    def disarm(self):
        self.service.disarm()

    def refresh(self, device_id):
        with self._guard:
            if self.ready.is_set() and self.client.is_connected() and self.service.refresh(device_id):
                self._wake.set()
                return True
            return False

    def stop(self, timeout=5.0):
        with self._guard:
            self._stop.set()
            self._wake.set()
            self.service.disarm()
            self.service.announce_offline()
            self._drop()
            thread = self._thread
        if thread:
            thread.join(timeout)
        return not thread or not thread.is_alive()
