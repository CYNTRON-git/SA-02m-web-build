"""HomeKit's MQTT transport: current subscriptions must be ACKed, not queued.

A successful CONNACK only proves the client has a session. A successful
Paho subscribe call only queued a request. Until the broker acknowledges
every CURRENT filter with its requested QoS, no HAP command is admitted.
The status topics are exact, from the current registry (not broad patterns).
"""

from __future__ import annotations

import logging
import threading
from typing import Any, Callable, Iterable, Optional, Set

from . import constants as C
from .mqtt_once import ACK, send_once

log = logging.getLogger("sa02m_homekit.mqtt")
MessageHandler = Callable[[str, str, bool], None]


def _default_client_factory() -> Any:
    import paho.mqtt.client as mqtt  # type: ignore

    try:  # Paho 2.x; use the same callback shape as the Paho 1.x on the board.
        return mqtt.Client(mqtt.CallbackAPIVersion.VERSION1)  # type: ignore[attr-defined]
    except AttributeError:
        return mqtt.Client()


class MqttLink:
    def __init__(
        self,
        on_message: MessageHandler,
        topics: Iterable[str],
        *,
        host: str = C.MQTT_HOST,
        port: int = C.MQTT_PORT,
        client_factory: Optional[Callable[[], Any]] = None,
        command_send: Callable[..., str] = send_once,
    ) -> None:
        self._handler = on_message
        self._host = host
        self._port = port
        self._lock = threading.Lock()
        self._command_lock = threading.Lock()
        self._command_send = command_send
        self._generation = 0
        self._topics: Set[str] = set(topics)
        self._connected = threading.Event()  # means BOTH CONNACK and current SUBACKs
        self._has_connack = False
        self._stopping = False
        self._acknowledged: Set[str] = set()
        self._pending: dict[int, str] = {}
        # A broker may send an initial PUBLISH before SUBACK. Buffer only one
        # bounded payload per exact pending topic, then deliver it as a baseline.
        self._early: dict[str, str] = {}
        self._client = (client_factory or _default_client_factory)()
        self._client.on_connect = self._on_connect
        self._client.on_disconnect = self._on_disconnect
        self._client.on_subscribe = self._on_subscribe
        self._client.on_message = self._on_message

    def _reset(self) -> None:
        self._generation += 1
        self._connected.clear()
        self._has_connack = False
        self._acknowledged.clear()
        self._pending.clear()
        self._early.clear()

    def _subscriptions_ready(self) -> None:
        if self._has_connack and not self._stopping and self._topics <= self._acknowledged:
            if not self._connected.is_set():
                log.info("MQTT %s:%d ready: %d topics acknowledged",
                         self._host, self._port, len(self._topics))
            self._connected.set()
        else:
            self._connected.clear()

    def _request_subscriptions(self) -> None:
        if not self._has_connack or self._stopping:
            return
        missing = self._topics - self._acknowledged - set(self._pending.values())
        for topic in sorted(missing):
            try:
                # The network thread uses the same lock, so it cannot consume a
                # SUBACK before the Paho-generated message id has been recorded.
                rc, mid = self._client.subscribe(topic, qos=C.MQTT_QOS)
            except Exception:
                log.exception("MQTT subscribe failed: %s", topic)
                continue
            if rc == 0 and type(mid) is int and 1 <= mid <= 65535 and mid not in self._pending:
                self._pending[mid] = topic
            else:
                log.warning("MQTT subscribe not queued: %s (rc=%s)", topic, rc)

    # Paho callbacks (single network thread) -------------------------------
    def _on_connect(self, client: Any, userdata: Any, flags: Any, rc: Any, *_: Any) -> None:
        with self._lock:
            self._reset()
            if self._stopping:
                return
            code = getattr(rc, "value", rc)
            if type(code) is not int or code != 0:
                log.error("MQTT connect refused: rc=%s", rc)
                return
            self._has_connack = True
            self._request_subscriptions()
            self._subscriptions_ready()

    def _on_disconnect(self, client: Any, userdata: Any, rc: Any, *_: Any) -> None:
        with self._lock:
            self._reset()
        if rc not in (0, None):
            log.warning("MQTT disconnected (rc=%s) — paho reconnects and resubscribes", rc)

    def _on_subscribe(self, client: Any, userdata: Any, mid: int, granted: Any, *_: Any) -> None:
        with self._lock:
            topic = self._pending.get(mid)
            if not self._has_connack or self._stopping or not topic:
                self._pending.pop(mid, None)
                return
            early = self._early.pop(topic, None)
            grant = getattr(granted[0], "value", granted[0]) \
                if isinstance(granted, (list, tuple)) and len(granted) == 1 else None
            if type(grant) is not int or grant != C.MQTT_QOS:
                self._pending.pop(mid, None)
                log.warning("MQTT subscription not granted at required QoS: %s", topic)
                return
        # The baseline goes into the registry before this filter yields ready.
        # Registry callbacks may call out into other code, not under our lock.
        if early is not None:
            self._deliver(topic, early, True)
        with self._lock:
            # Callback delivery may coincide with a document edit. Keeping the
            # MID pending while delivering lets a remove/re-add fence the old ACK.
            if (self._pending.pop(mid, None) == topic and self._has_connack and not self._stopping
                    and topic in self._topics):
                self._acknowledged.add(topic)
            self._subscriptions_ready()

    def _deliver(self, topic: str, payload: str, retained: bool) -> None:
        try:
            self._handler(topic, payload, retained)
        except Exception:  # never let a handler bug kill the network thread
            log.exception("MQTT message handler failed for %s", topic)

    def _on_message(self, client: Any, userdata: Any, msg: Any) -> None:
        topic = str(msg.topic)
        payload = msg.payload.decode("utf-8", "replace") if isinstance(msg.payload, (bytes, bytearray)) \
            else str(msg.payload)
        with self._lock:
            if not self._has_connack or topic not in self._topics or self._stopping:
                return
            if topic not in self._acknowledged:
                if topic in self._pending.values() and len(payload) <= 4096:
                    self._early[topic] = payload
                return
            retained = bool(getattr(msg, "retain", False)) or not self._connected.is_set()
        self._deliver(topic, payload, retained)

    # public API ---------------------------------------------------------
    @property
    def connected(self) -> bool:
        """Current required subscriptions are confirmed; not proof of device state."""
        return self._connected.is_set()

    def start(self) -> None:
        self._client.reconnect_delay_set(min_delay=1, max_delay=30)
        self._client.connect_async(self._host, self._port, keepalive=C.MQTT_KEEPALIVE_S)
        self._client.loop_start()

    def stop(self) -> None:
        with self._lock:
            self._stopping = True
            self._reset()
        try:
            self._client.disconnect()
        finally:
            self._client.loop_stop()

    def set_topics(self, topics: Iterable[str]) -> None:
        """Replace desired filters, without losing the connection-vs-ready distinction."""
        new = set(topics)
        with self._lock:
            removed = sorted(self._topics - new)
            if new != self._topics:
                self._generation += 1
            self._topics = new
            self._acknowledged &= new
            # Keep outstanding MIDs until their own ACK arrives. If a
            # removed topic is added again, its OLD SUBACK is not proof.
            for mid, topic in list(self._pending.items()):
                if topic not in new:
                    self._pending[mid] = ""  # solely to fence a stale MID
                    self._early.pop(topic, None)
            self._subscriptions_ready()
            if not self._has_connack or self._stopping:
                return
            for topic in removed:
                try:
                    self._client.unsubscribe(topic)
                except Exception:
                    # Inbound filtering already refuses retired filters.
                    log.exception("MQTT unsubscribe failed: %s", topic)
            self._request_subscriptions()

    def command_epoch(self) -> Optional[int]:
        with self._lock:
            return self._generation if self._connected.is_set() else None

    def publish_command(self, topic: str, payload: str, *, epoch: Optional[int] = None) -> bool:
        """True only for a PUBACK credited in the same subscription epoch."""
        if not topic.endswith("/on"):
            raise ValueError("command topic must end in /on: %r" % topic)
        epoch = self.command_epoch() if epoch is None else epoch

        def admitted():
            return (epoch is not None and epoch == self._generation and self._connected.is_set()
                    and topic[:-3] in self._acknowledged)

        def submit(send):
            with self._lock:
                return send() if admitted() else None

        with self._command_lock:
            with self._lock:
                if not admitted():
                    return False
            # Crucially, the resubscribing read client NEVER publishes /on.
            result = self._command_send(self._host, self._port, topic, payload, submit=submit)
            with self._lock:
                if result == ACK and admitted():
                    return True
        log.warning("MQTT command not confirmed in current epoch: %s (%s)", topic, result)
        return False
