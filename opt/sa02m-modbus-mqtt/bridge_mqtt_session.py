"""One broker connection per publication generation; no Paho queue is reused.

The serial pollers never wait for the broker. The owner thread alone calls the
MQTT network loop and sends one QoS1 publication at a time; it requires the
actual MQTT 5 PUBACK reason from *that client*. Desired metadata and last
affirmatively acknowledged retained samples are data, not a queued Paho packet.
"""
from __future__ import annotations

from collections import OrderedDict
from contextlib import contextmanager, nullcontext
from contextvars import ContextVar
from dataclasses import dataclass, replace
import logging
import socket
import threading
import time
from uuid import uuid4

import paho.mqtt.client as mqtt

from bridge_meta import LIVE_PROPERTY, live_receipt

log = logging.getLogger("bridge.mqtt")
_observation = ContextVar("mqtt_broker_generation", default=None)
_command = ContextVar("mqtt_writeback_admission", default=None)


def publication_observation(publisher):
    """Stamp the beginning of a physical read/pass, not its completion."""
    owner = getattr(publisher, "_session", None)
    if not isinstance(owner, PublicationSession):
        return nullcontext()
    return owner.observation()


def publication_metadata(publisher):
    owner = getattr(publisher, "_session", None)
    if not isinstance(owner, PublicationSession):
        return nullcontext(True)
    return owner.metadata()


def observed_method(method):
    """For specific read / verified readback entry points called by a worker."""
    from functools import wraps

    @wraps(method)
    def run(self, *args, **kwargs):
        with publication_observation(self.pub):
            return method(self, *args, **kwargs)

    return run


def guard_queued_command(job):
    """Keep accepted MQTT provenance across the callback -> port worker seam.

    The check is the decision to start one job, not a way to undo a Modbus
    transaction already in progress. Non-MQTT cleanup jobs remain unchanged.
    """
    admission = _command.get()
    if admission is None:
        return job
    owner, client, epoch, deadline = admission

    def run_if_current():
        with owner.lock:
            if (owner.shutdown_requested or owner.active_client is not client
                    or owner.epoch != epoch or time.monotonic() >= deadline):
                log.info("Queued MQTT writeback dropped: stale generation or deadline")
                return
        return job()

    return run_if_current


@dataclass(frozen=True)
class Out:
    topic: str
    payload: str
    retain: bool
    priority: int
    sample: tuple[str, str] | None = None
    observation: str | None = None


class PublicationSession:
    # First announce conservative state, then typed metadata, then values;
    # empty retained errors (= tombstones) are always last and ACK-gated.
    GUARD, META, VALUE, CLEAR = range(4)

    def __init__(self, *, host, port, client_id, bridge_id, availability, retain, username, password,
                 retry_delay=2, ack_timeout=3, command_ttl=3, unchanged_interval=60):
        self.host, self.port, self.client_id = host, port, client_id
        self.bridge_id, self.availability = str(bridge_id), availability
        self.username, self.password = username, password
        self.retain = retain
        self.retry_delay = max(0.1, min(30, retry_delay))
        self.ack_timeout = max(0.25, min(10, ack_timeout))
        self.command_ttl = max(0.1, min(30, command_ttl))
        self.unchanged_interval = max(0, unchanged_interval)
        self.lock = threading.RLock()
        self.stopping = threading.Event()
        self.connected = threading.Event()
        self.epoch = None
        self.active_client = None
        self.static = {}
        self.device_ids = set()
        self.device_live = set()
        self.controls = set()
        self.history = {}
        self.sample_ack_times = {}
        self.observation_ids = {}
        self.observation_sequence = 0
        self.guards = OrderedDict()
        self.pending = OrderedDict()
        self.sent = {}
        self.live = set()
        self.errors = {}
        self.subscriptions = {}
        self.applied_subscriptions = {}
        self.failed_subscriptions = {}
        self.subscription_mids = {}
        self.announced = False
        self.shutdown_requested = False
        self.stop_deadline = None
        self.broker_acks = {}
        self.connack = None
        self.denied = 0
        self.lost_ack = 0
        self.generation_count = 0
        self.thread = None

    @staticmethod
    def _value_topic(key):
        did, control = key
        return f"/devices/{did}/controls/{control}"

    @staticmethod
    def _device_error(did):
        return f"/devices/{did}/meta/error"

    @property
    def _bridge_connection(self):
        return self._value_topic((self.bridge_id, "connection"))

    @property
    def _bridge_epoch(self):
        return f"/devices/{self.bridge_id}/meta/session"

    def snapshot(self):
        with self.lock:
            return dict(epoch=self.epoch, generations=self.generation_count,
                        denied=self.denied, lost_ack=self.lost_ack,
                        pending=len(self.guards) + len(self.pending))

    def start(self):
        self.thread = threading.Thread(target=self._run, name="sa02m-mqtt-session", daemon=True)
        self.thread.start()

    @contextmanager
    def observation(self):
        if _observation.get() is not None:
            # Nested wrapper must not promote a read already in flight.
            yield
            return
        with self.lock:
            token = (self, self.epoch)
        ctx = _observation.set(token)
        try:
            yield
        finally:
            _observation.reset(ctx)

    def _fresh(self):
        return self.epoch is not None and _observation.get() == (self, self.epoch)

    @contextmanager
    def metadata(self):
        # A config-driven registration is valid even while disconnected.
        # A late physical read may not replace metadata in a newer epoch.
        with self.lock:
            token = _observation.get()
            yield token is None or token == (self, self.epoch)

    def _stage(self, out, *, force=False):
        if self.epoch is None or self.shutdown_requested:
            return False
        target = self.guards if out.priority == self.GUARD else self.pending
        if out.priority == self.GUARD:
            # A fault invalidates a staged clear. Registering a new channel's
            # unknown marker and its first sample in one caller turn still
            # sends r before the value/clear.
            self.pending.pop(out.topic, None)
        if (not force and out.topic not in target and out.topic not in self.guards
                and self.sent.get(out.topic) == out):
            return False
        previous = target.get(out.topic)
        if previous != out:
            target[out.topic] = out
            return True
        return False

    def _reliable(self, topic, payload, priority, *, force=False):
        self._stage(Out(topic, payload, True, priority), force=force)

    def set_static(self, topic, payload, retain=True):
        out = Out(topic, payload, retain, self.META)
        with self.lock:
            self.static[topic] = out
            self._stage(out)

    def announce(self):
        with self.lock:
            self.announced = True
            if self.availability:
                self._reliable(self._bridge_connection, "1", self.CLEAR)
                self._reliable(self._device_error(self.bridge_id), "", self.CLEAR)

    def register_device(self, did):
        did = str(did)
        with self.lock:
            if did != self.bridge_id and did not in self.device_ids:
                self.device_ids.add(did)
                if self.availability:
                    self._reliable(self._device_error(did), "r", self.GUARD)
                self._counters()

    def _counters(self):
        if self.availability:
            for name, count in (("devices_total", len(self.device_ids)), ("devices_online", len(self.device_live))):
                self._stage(Out(self._value_topic((self.bridge_id, name)), str(count), self.retain, self.CLEAR))

    def register_control(self, did, name):
        key = str(did), name
        if key[0] == self.bridge_id:
            return
        with self.lock:
            if key not in self.controls:
                self.controls.add(key)
                self._reliable(self._value_topic(key) + "/meta/error", "r", self.GUARD)

    def observe_device(self, did, online):
        if not self.availability:
            return
        did = str(did)
        with self.lock:
            self.register_device(did)
            token = _observation.get()
            if token is not None and token != (self, self.epoch):
                return
            if online and not self._fresh():
                return
            self._reliable(self._device_error(did), "" if online else "r",
                           self.CLEAR if online else self.GUARD)
            if online:
                self.device_live.add(did)
            else:
                self.device_live.discard(did)
            self._counters()

    def observe_value(self, did, name, value, retain, *, force=False):
        key = str(did), name
        topic = self._value_topic(key)
        with self.lock:
            if key[0] == self.bridge_id:
                if key[1] not in ("devices_total", "devices_online"):
                    self.set_static(topic, value, retain)
                return
            self.register_control(*key)
            if not self._fresh():
                return
            first = key not in self.live
            self.live.add(key)
            # An ACK for replay of history precedes the fresh hardware read
            # and does not authorize clearing this generation's stale flag.
            last_ack = self.sample_ack_times.get(key)
            unchanged_due = (last_ack is not None
                             and time.monotonic() - last_ack >= self.unchanged_interval)
            queued = self._stage(Out(topic, value, retain, self.VALUE, key, self.epoch),
                                 force=force or first or unchanged_due)
            # New observation following a new broker generation authorizes a
            # clear after its value's ACK. Existing explicit r/w persists until
            # the producer reports a healthy read/verified readback.
            if key not in self.errors:
                self._reliable(topic + "/meta/error", "", self.CLEAR, force=queued)

    def observe_error(self, did, name, err):
        key = str(did), name
        topic = self._value_topic(key) + "/meta/error"
        with self.lock:
            self.register_control(*key)
            token = _observation.get()
            if token is not None and token != (self, self.epoch):
                return
            if err:
                self.errors[key] = err
                self._reliable(topic, err, self.GUARD)
            elif self._fresh() and key in self.live:
                self.errors.pop(key, None)
                self._reliable(topic, "", self.CLEAR)

    def subscribe(self, topic, callback):
        with self.lock:
            self.subscriptions[topic] = callback

    def _on_message(self, client, userdata, message):
        if message.retain:
            return
        with self.lock:
            callback = (self.applied_subscriptions.get(message.topic)
                        if client is self.active_client and self.epoch is not None
                        and not self.shutdown_requested else None)
            epoch = self.epoch
        if callback is not None:
            advertised = getattr(message.properties, "MessageExpiryInterval", None)
            ttl = min(self.command_ttl, advertised) if type(advertised) is int else self.command_ttl
            if ttl <= 0:
                return
            ticket = _command.set((self, client, epoch, time.monotonic() + ttl))
            try:
                callback(client, userdata, message)
            except Exception:
                log.exception("writeback callback failed")
            finally:
                _command.reset(ticket)

    def _on_subscribe(self, client, userdata, mid, reasons, properties):
        if client is self.active_client:
            record = self.subscription_mids.pop(mid, None)
            if record and reasons and not any(reason.is_failure for reason in reasons):
                self.applied_subscriptions[record[0]] = record[1]
            elif record:
                # The command stays unadmitted. No retries on a rejected ACL.
                self.failed_subscriptions[record[0]] = record[1]
                log.warning("MQTT writeback subscription rejected: %s", reasons)

    def _on_publish(self, client, userdata, mid, reason_code, properties):
        if client is self.active_client:
            self.broker_acks[mid] = reason_code

    def _on_connect(self, client, userdata, flags, result, properties):
        if client is self.active_client:
            self.connack = result

    def _new_client(self):
        client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                             client_id=self.client_id, protocol=mqtt.MQTTv5,
                             reconnect_on_failure=False)
        client.connect_timeout = 2
        client.on_connect = self._on_connect
        client.on_publish = self._on_publish
        client.on_subscribe = self._on_subscribe
        client.on_message = self._on_message
        if self.username:
            client.username_pw_set(self.username, self.password)
        if self.availability:
            client.will_set(self._device_error(self.bridge_id), "r", qos=1, retain=True)
        return client

    def _start_generation(self):
        with self.lock:
            self.epoch = uuid4().hex
            self.generation_count += 1
            self.live.clear()
            self.device_live.clear()
            self.errors.clear()
            self.sent.clear()
            self.sample_ack_times.clear()
            self.observation_ids.clear()
            self.observation_sequence = 0
            self.guards.clear()
            self.pending.clear()
            if self.availability:
                self._reliable(self._bridge_connection, "0", self.GUARD)
                self._reliable(self._device_error(self.bridge_id), "r", self.GUARD)
                for did in self.device_ids:
                    self._reliable(self._device_error(did), "r", self.GUARD)
            for key in self.controls:
                self._reliable(self._value_topic(key) + "/meta/error", "r", self.GUARD)
            # Guard publications must not be overwritten in the same mailbox
            # by a concurrent physical observation or announcement. They are a
            # separate FIFO prefix with affirmative broker ACKs.
            self._reliable(self._bridge_epoch, self.epoch, self.META)
            for meta in self.static.values():
                self._stage(meta)
            for historic in self.history.values():
                self._stage(historic)
            self._counters()
            if self.announced:
                self.announce()
            self.connected.set()

    def _drop_connection(self, client, *, graceful):
        if graceful:
            try:
                client.disconnect()
                client.loop_write()
            except Exception:
                pass
        sock = client.socket()
        if sock is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
                sock.close()
            except OSError:
                pass

    @staticmethod
    def _loop(client, timeout):
        rc = client.loop(timeout=timeout)
        if rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(f"network loop result {rc}")

    def _deadline(self):
        limit = time.monotonic() + self.ack_timeout
        if self.stop_deadline is not None:
            return min(limit, self.stop_deadline)
        return limit

    def _send(self, client, out, *, take=False):
        with self.lock:
            if client is not self.active_client or self.epoch is None:
                raise ConnectionError("attempt outside the active generation")
            if take:
                target = self.guards if out.priority == self.GUARD else self.pending
                if target.get(out.topic) is not out:
                    return
                # A guard can arrive after selection, before it is sent.
                if (out.priority != self.GUARD and self.guards
                        or any(next_.priority < out.priority for next_ in self.pending.values())):
                    return
                del target[out.topic]
            property_value = observation_id = None
            if out.sample is not None and out.observation == self.epoch and isinstance(out.payload, str):
                self.observation_sequence += 1
                observation_id = property_value = f'{self.epoch}.{self.observation_sequence:x}'
            elif (out.priority == self.CLEAR and not out.payload
                  and out.topic.endswith("/meta/error")):
                value_topic = out.topic.removesuffix("/meta/error")
                prior = self.sent.get(value_topic)
                confirmed_id = self.observation_ids.get(value_topic)
                # sent contains only accepted PUBACKs from this client. An old
                # replay, unconfirmed publish or known bad control proves nothing.
                if (prior is not None and prior.sample is not None
                        and prior.observation == self.epoch and prior.sample not in self.errors
                        and confirmed_id is not None and isinstance(prior.payload, str)):
                    property_value = live_receipt(confirmed_id, prior.payload)
            options = {}
            if property_value:
                properties = mqtt.Properties(mqtt.PacketTypes.PUBLISH)
                properties.UserProperty = [(LIVE_PROPERTY, property_value)]
                options["properties"] = properties
            info = client.publish(out.topic, out.payload, qos=1, retain=out.retain, **options)
        if info.rc != mqtt.MQTT_ERR_SUCCESS:
            raise ConnectionError(f"local PUBLISH result {info.rc}")
        until = self._deadline()
        while info.mid not in self.broker_acks:
            left = until - time.monotonic()
            if left <= 0 or self.stopping.is_set():
                with self.lock:
                    self.lost_ack += 1
                raise TimeoutError("MQTT PUBACK was not delivered")
            try:
                self._loop(client, min(0.05, left))
            except OSError:
                if info.mid not in self.broker_acks:
                    with self.lock:
                        self.lost_ack += 1
                raise
        reason = self.broker_acks.pop(info.mid)
        if reason.is_failure:
            with self.lock:
                self.denied += 1
            raise PermissionError(f"broker rejected PUBLISH ({reason})")
        with self.lock:
            self.sent[out.topic] = out
            if out.sample is not None:
                if observation_id is not None:
                    self.observation_ids[out.topic] = observation_id
                else:
                    self.observation_ids.pop(out.topic, None)
                self.sample_ack_times[out.sample] = time.monotonic()
                if out.retain:
                    self.history[out.sample] = replace(out, observation=None)

    def _apply_subscriptions(self, client):
        with self.lock:
            changes = list(self.subscriptions.items())
        awaiting = {record[0] for record in self.subscription_mids.values()}
        for topic, cb in changes:
            if (self.applied_subscriptions.get(topic) is cb
                    or self.failed_subscriptions.get(topic) is cb or topic in awaiting):
                continue
            # MQTT 5: don't replay stored /on at subscription (RH=2), and
            # preserve the sender's live RETAIN bit so it can also be denied.
            rc, mid = client.subscribe(topic, options=mqtt.SubscribeOptions(
                qos=1, retainAsPublished=True, retainHandling=2))
            if rc != mqtt.MQTT_ERR_SUCCESS:
                raise ConnectionError(f"local SUBSCRIBE result {rc}")
            self.subscription_mids[mid] = (topic, cb)

    def _serve(self, client):
        self.connack = None
        self.applied_subscriptions.clear()
        self.failed_subscriptions.clear()
        self.subscription_mids.clear()
        self.broker_acks.clear()
        client.connect(self.host, self.port, keepalive=30, clean_start=True)
        until = self._deadline()
        while self.connack is None:
            if self.stopping.is_set() or time.monotonic() >= until:
                raise TimeoutError("no MQTT CONNACK")
            self._loop(client, 0.05)
        if self.connack.is_failure:
            raise ConnectionError(f"MQTT CONNACK failure ({self.connack})")
        self._start_generation()
        while not self.stopping.is_set():
            with self.lock:
                if self.shutdown_requested:
                    break
                out = next(iter(self.guards.values()), None)
                if out is None:
                    out = min(self.pending.values(), key=lambda item: item.priority, default=None)
            if out is None or out.priority == self.CLEAR:
                self._apply_subscriptions(client)
            if out is None:
                self._loop(client, 0.03)
            else:
                self._send(client, out, take=True)
        if not self.shutdown_requested or self.stopping.is_set():
            return False
        with self.lock:
            offline = [Out(self._device_error(did), "r", True, self.GUARD)
                       for did in sorted(self.device_ids)]
            offline += [Out(self._bridge_connection, "0", True, self.GUARD),
                        Out(self._device_error(self.bridge_id), "r", True, self.GUARD)]
        if self.availability:
            for msg in offline:
                self._send(client, msg)
        return True

    def _run(self):
        while not (self.stopping.is_set() or self.shutdown_requested):
            client = self._new_client()
            with self.lock:
                self.active_client = client
            graceful = False
            try:
                graceful = self._serve(client)
            except (OSError, RuntimeError, ValueError) as exc:
                log.warning("MQTT generation retired: %s", exc)
            finally:
                with self.lock:
                    self.epoch = None
                    self.active_client = None
                    self.pending.clear()
                    self.guards.clear()
                    self.live.clear()
                    self.device_live.clear()
                    self.connected.clear()
                # Never call reconnect() or start another loop on this Paho
                # object. Its unacknowledged packets die with the connection.
                self._drop_connection(client, graceful=graceful)
            if not self.shutdown_requested:
                self.stopping.wait(self.retry_delay)

    def close(self):
        with self.lock:
            self.shutdown_requested = True
            self.stop_deadline = time.monotonic() + 2
        if self.thread is not None:
            self.thread.join(2.2)
            self.stopping.set()
            self.thread.join(0.2)
