"""Typed projection and local producer proof shared by both OPC UA runtimes."""
from __future__ import annotations

from dataclasses import dataclass, field
import ipaddress
import json
import math
import re
import socket
import sys
import threading
import time
from pathlib import Path

_TYPES = {
    "Boolean": frozenset(("switch", "alarm", "wo-switch")),
    "Int64": frozenset(("range", "pushbutton")),
    "Double": frozenset(("temperature", "voltage", "current", "power", "value",
                        "rel_humidity", "pressure", "atmospheric_pressure")),
}
_TOKEN = re.compile(r"[a-f0-9]{32}\Z")
_FRESH_S = 95


def _contract():
    # This service's strict profile requires the matching local bridge package.
    bridge = str(Path(__file__).resolve().parent.parent / "sa02m-modbus-mqtt")
    if bridge not in sys.path:
        sys.path.append(bridge)
    from bridge_meta import LIVE_PROPERTY, live_observation_epoch, live_receipt
    return LIVE_PROPERTY, live_observation_epoch, live_receipt


def _proof_property(msg, name):
    pairs = getattr(getattr(msg, "properties", None), "UserProperty", None) or []
    props = [value for key, value in pairs if key == name]
    return props[0] if len(props) == 1 else None


def kind_for(ctrl_type):
    return next((kind for kind, types in _TYPES.items() if ctrl_type in types), "String")


def typed(kind, raw):
    if raw is None:
        return None
    try:
        if kind == "Boolean":
            return {"0": False, "1": True}[raw]
        if kind == "Double":
            n = float(raw)
            return n if math.isfinite(n) else None
        if kind == "Int64":
            n = int(float(raw))
            return n if -(1 << 63) <= n < (1 << 63) else None
    except (KeyError, ValueError, OverflowError):
        return None
    return raw


def readonly_flag(payload):
    if type(payload) is bool:
        return payload
    if type(payload) is int and payload in (0, 1):
        return bool(payload)
    if isinstance(payload, str):
        return {"0": False, "false": False, "1": True, "true": True}.get(payload)
    return None


@dataclass
class Control:
    ctrl_type: str | None = None
    readonly: bool = True
    title: str = ""
    units: str = ""
    order: int = 0
    value: str | None = None
    error: str = ""
    proof: tuple[str, int, str] | None = None  # ID, confirmed monotonic ns, exact value
    pending: tuple[str, str] | None = None
    seen_sequence: int = 0
    meta_conflict: bool = False
    json_meta: dict = field(default_factory=dict)
    split_meta: dict = field(default_factory=dict)

    def apply_meta(self, leaf, raw):
        if leaf == "":
            try:
                meta = json.loads(raw)
            except (ValueError, TypeError):
                meta = {}
            self.json_meta = meta if isinstance(meta, dict) else {}
        else:
            self.split_meta[leaf] = raw
        merged = {**self.split_meta, **self.json_meta}
        a, b = self.split_meta.get("type"), self.json_meta.get("type")
        ra = readonly_flag(self.split_meta.get("readonly"))
        rb = readonly_flag(self.json_meta.get("readonly"))
        self.meta_conflict = bool(a and b and a != b) or (ra is not None and rb is not None and ra != rb)
        value = merged.get("type")
        self.ctrl_type = value if isinstance(value, str) and 0 < len(value) <= 48 else None
        self.readonly = readonly_flag(merged.get("readonly")) is not False
        title = merged.get("title", "")
        if isinstance(title, str):
            try:
                title = json.loads(title)
            except ValueError:
                pass
        if isinstance(title, dict):
            title = title.get("en") or title.get("ru") or ""
        self.title = title if isinstance(title, str) else ""
        self.units = merged.get("units", "")
        try:
            self.order = int(merged.get("order", 0))
        except (ValueError, TypeError, OverflowError):
            self.order = 0


class Model:
    def __init__(self, source="", *, clock=time.monotonic_ns):
        self.lock = threading.RLock()
        self.source = source
        self.contract = _contract() if source else None
        self.clock = clock
        self.controls = {}
        self.device_errors = {}
        self.owner_epoch = ""
        self.online = False
        self.approved = False

    @property
    def filters(self):
        result = ["/devices/+/controls/+", "/devices/+/controls/+/meta",
                  "/devices/+/controls/+/meta/+", "/devices/+/meta/error"]
        if self.source:
            result.append(f"/devices/{self.source}/meta/session")
        return result

    def reset(self, online):
        self.online = online
        self.approved = False
        self.owner_epoch = ""
        self.device_errors.clear()
        for info in self.controls.values():
            info.proof = info.pending = None
            info.seen_sequence = 0
        return tuple(self.controls)

    def ingest(self, topic, raw, allowed, *, retained, tag=None):
        segments = topic.split("/")
        if len(segments) < 5 or segments[:2] != ["", "devices"] or not segments[2]:
            return ()
        device = segments[2]
        if segments[3:] == ["meta", "session"] and self.source and device == self.source:
            epoch = raw if _TOKEN.fullmatch(raw) else ""
            if self.owner_epoch != epoch:
                self.owner_epoch = epoch
                for info in self.controls.values():
                    info.pending = info.proof = None
                    info.seen_sequence = 0
                return tuple(self.controls)
        if segments[3:] == ["meta", "error"]:
            if raw:
                self.device_errors[device] = raw
            else:
                self.device_errors.pop(device, None)
            keys = tuple(key for key in self.controls if device in (key[0], self.source))
            if raw:
                for key in keys:
                    self.controls[key].proof = self.controls[key].pending = None
            return keys
        if segments[3] != "controls" or not segments[4] or len(segments) > 7:
            return ()
        key = (device, segments[4])
        if not allowed(*key) or (len(segments) > 5 and segments[5] != "meta"):
            return ()
        info = self.controls.setdefault(key, Control())
        if len(segments) == 5:
            info.value = raw
            # Even a value sent live might just be old bridge history. A
            # candidate must carry the bridge's current observation ID and be
            # paired with its later, ACK-gated exact-payload receipt.
            epoch = self.contract[1](tag) if self.contract else None
            if not retained and self.approved and epoch and epoch == self.owner_epoch:
                seq = int(tag.split(".", 1)[1], 16)
                if seq <= info.seen_sequence:
                    info.pending = info.proof = None
                else:
                    info.seen_sequence = seq
                    info.pending = (tag, raw)
                    if info.proof is not None and info.proof[2] != raw:
                        info.proof = None
            else:
                info.proof = info.pending = None
        else:
            leaf = segments[6] if len(segments) == 7 else ""
            if leaf == "error":
                info.error = raw
                if raw:
                    info.proof = info.pending = None
                elif not retained and self.approved and info.pending is not None:
                    pending = info.pending
                    if tag == self.contract[2](*pending):
                        info.proof = pending[0], self.clock(), pending[1]
                    info.pending = None
            elif leaf in ("", "type", "readonly", "title", "units", "order"):
                previous = (info.ctrl_type, info.readonly)
                info.apply_meta(leaf, raw)
                if previous[0] is not None and previous != (info.ctrl_type, info.readonly):
                    info.proof = info.pending = None
        return (key,)

    def current(self, key):
        info = self.controls[key]
        kind = kind_for(info.ctrl_type)
        value = typed(kind, info.value)
        failing = bool(self.device_errors.get(key[0]) or self.device_errors.get(self.source)
                       or info.error or not self.online)
        proof = info.proof
        valid = (proof is not None and proof[0].startswith(self.owner_epoch + ".") and info.value == proof[2]
                 and self.approved and proof[1] <= self.clock()
                 and self.clock() - proof[1] <= _FRESH_S * 1_000_000_000)
        good = not (failing or info.meta_conflict) and valid and value is not None
        return kind, value, good, failing, good and not info.readonly


def send_once(mqtt, host, port, credentials, topic, payload, admit, timeout=.75):
    """Separate clean MQTT5 connection: no pending command survives a lost ACK."""
    client = None
    try:
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, protocol=mqtt.MQTTv5,
                             reconnect_on_failure=False)
        if credentials is not None:
            client.username_pw_set(*credentials)
        client.connect_timeout = timeout
        connack = []
        received = {}
        client.on_connect = lambda _c, _u, _f, reason, _p: connack.append(not reason.is_failure)
        client.on_publish = lambda _c, _u, mid, reason, _p: received.__setitem__(
            mid, not reason.is_failure and reason.value != 16)  # no matching subscribers
        end = time.monotonic() + timeout
        if client.connect(host, port, keepalive=10, clean_start=True) != 0:
            return False

        def until(check):
            while not check():
                step = min(.03, end - time.monotonic())
                if step <= 0 or client.loop(timeout=step) != 0:
                    return False
            return True

        if not until(lambda: bool(connack)) or connack != [True]:
            return False

        def publish():
            if time.monotonic() >= end:
                return None
            props = mqtt.Properties(mqtt.PacketTypes.PUBLISH)
            props.MessageExpiryInterval = 2
            return client.publish(topic, payload, qos=1, retain=False, properties=props)

        info = admit(publish)
        return (info is not None and info.rc == 0 and until(lambda: info.mid in received)
                and received[info.mid])
    except (OSError, ValueError, RuntimeError, AttributeError, TypeError):
        return False
    finally:
        if client is not None and (sock := client.socket()) is not None:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            finally:
                try:
                    sock.close()
                except OSError:
                    pass


class Projection:
    """Gateway glue: serialize UA changes without holding state across UA I/O."""
    def init_projection(self, cfg, ua):
        self.ua = ua
        source = cfg.get("opcua", {}).get("observation_source", "")
        if not isinstance(source, str) or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,80}", source):
            raise ValueError("opcua.observation_source must be exactly one MQTT device id")
        if source:
            host = cfg.get("mqtt", {}).get("host", "localhost")
            try:
                local = host == "localhost" or ipaddress.ip_address(host).is_loopback
            except ValueError:
                local = False
            if not local:
                raise ValueError("opcua.observation_source requires the local MQTT broker")
        self.model = Model(source)
        self._controls = self.model.controls
        self._projection_lock = threading.RLock()
        self._command_lock = threading.Lock()
        self._rendered = {}
        self._points = {}  # node id -> (key, kind, last attempted value)

    def create_read_client(self, mqtt, cfg):
        options = {"client_id": "sa02m-mqtt-opcua"}
        if self.model.source:
            options["protocol"] = mqtt.MQTTv5
        client = mqtt.Client(mqtt.CallbackAPIVersion.VERSION2, **options)
        self._credentials = None
        if cfg.get("auth"):
            self._credentials = cfg.get("username", ""), cfg.get("password", "")
            client.username_pw_set(*self._credentials)
        self._sub_mid = None
        client.on_subscribe = self.on_subscribe
        return client

    def connect_read_client(self, mqtt):
        options = {"clean_start": True} if self.model.source else {}
        self._mqtt.connect(self._mqtt_host, self._mqtt_port, self._mqtt_keepalive, **options)

    def _send_once(self, *args):
        import paho.mqtt.client as mqtt
        return send_once(mqtt, self._mqtt_host, self._mqtt_port, self._credentials, *args)

    def on_subscribe(self, client, _userdata, mid, codes, _props):
        with self.model.lock:
            self.model.approved = (self.model.online and self._sub_mid is not None and mid == self._sub_mid
                                   and len(codes) == len(self.model.filters)
                                   and not any(reason.is_failure for reason in codes))
        if self.model.source and not self.model.approved:
            self._projection_log.warning("OPC UA freshness subscriptions not authorized")

    def on_connect(self, client, rc):
        if rc != 0:
            self.on_disconnect()
            return
        with self.model.lock:
            keys = self.model.reset(True)
        self._sub_mid = None
        if self.model.source:
            # Keep retained deliveries for an explicitly Uncertain last value
            # only. Native MQTT5 distinguishes that broker replay with
            # retain=True; live historical re-publish is untagged regardless.
            result, mid = client.subscribe([(topic, 1) for topic in self.model.filters])
            if result == 0:
                self._sub_mid = mid
        else:
            for topic in self.model.filters:
                client.subscribe(topic, qos=1)
        self.refresh(keys)

    def on_disconnect(self):
        with self.model.lock:
            keys = self.model.reset(False)
        self.refresh(keys)

    def on_message(self, msg, allowed):
        try:
            if len(msg.payload) > 65536:
                return
            raw = msg.payload.decode("utf-8")
        except (UnicodeError, AttributeError):
            return
        with self.model.lock:
            tag = _proof_property(msg, self.model.contract[0]) if self.model.contract else None
            keys = self.model.ingest(msg.topic, raw, allowed,
                                     retained=bool(getattr(msg, "retain", False)), tag=tag)
        self.refresh(keys)

    def refresh(self, keys=None):
        if getattr(self, "_server", None) is None or getattr(self, "_stop").is_set():
            return
        with self.model.lock:
            if keys is None:
                keys = tuple(self._controls)
        with self._projection_lock:
            for key in keys:
                try:
                    self.render(key)
                except Exception as exc:
                    self._projection_log.warning("OPC projection %s failed: %s", key, exc)

    def render(self, key):
        with self.model.lock:
            info = self._controls.get(key)
            if info is None:
                return
            title = info.title
            old = self._rendered.get(key)
            if not info.ctrl_type and old is None:
                return  # value before metadata is cached, not materialized as String
            kind, value, good, failing, writable = self.model.current(key)
            writable = writable and self._write_hook
            if old is not None and (old[0] != kind or not info.ctrl_type):
                kind, value, good, writable = old[0], old[1], False, False
        ua = self.ua
        if good:
            code = ua.StatusCodes.Good
        elif value is None:
            code = ua.StatusCodes.BadWaitingForInitialData
        else:
            code = (ua.StatusCodes.UncertainNoCommunicationLastUsableValue if failing else ua.StatusCodes.Uncertain)
        reported = (kind, value, code, writable)
        if old == reported:
            return
        variant = getattr(ua.VariantType, kind)
        node = self._nodes.get(key)
        if node is None:
            name = key[1] if not title else f"{key[1]} ({title})"
            node = self._ensure_device_obj(key[0]).add_variable(
                self._ns_idx, name, ua.Variant(None, ua.VariantType.Null),
                datatype=ua.NodeId(variant.value))
            self._nodes[key] = node
            with self.model.lock:
                self._points[node.nodeid] = (key, kind, value)
        if not writable and old and old[3]:
            node.set_writable(False)
        var = ua.Variant(None, ua.VariantType.Null) if value is None else ua.Variant(value, variant)
        self._write_data_value(node, ua.DataValue(var, ua.StatusCode(code)))
        if writable and not (old and old[3]):
            node.set_writable(True)
        self._rendered[key] = reported
        if old is None or old[1] != value or old[2] != code:
            with self.model.lock:
                self._points[node.nodeid] = (key, kind, value)

    def command_status(self, item, activated):
        with self.model.lock:
            if item.NodeId not in self._points:
                return None
        if not self._command_lock.acquire(blocking=False):
            return self.ua.StatusCode(self.ua.StatusCodes.BadNoCommunication)
        try:
            return self.admit_command(item, activated)
        finally:
            self._command_lock.release()

    def admit_command(self, item, activated):
        ua = self.ua
        with self.model.lock:
            point = self._points.get(item.NodeId)
            if point is None:
                return None
            if not activated:
                return ua.StatusCode(ua.StatusCodes.BadSessionNotActivated)
            key, kind, previous = point
            expected, _, good, _, writable = self.model.current(key)
            if (item.AttributeId != ua.AttributeIds.Value or not writable or not good
                    or expected != kind or not self._write_hook):
                return ua.StatusCode(ua.StatusCodes.BadNotWritable)
            if item.IndexRange:
                return ua.StatusCode(ua.StatusCodes.BadIndexRangeInvalid)
            data = item.Value
            if data is None or (data.StatusCode is not None and not data.StatusCode.is_good()):
                return ua.StatusCode(ua.StatusCodes.BadWriteNotSupported)
            variant = data.Value
            if (variant is None or variant.VariantType != getattr(ua.VariantType, kind)
                    or variant.is_array or variant.Value is None):
                return ua.StatusCode(ua.StatusCodes.BadTypeMismatch)
            value = variant.Value
            if isinstance(value, float) and not math.isfinite(value):
                return ua.StatusCode(ua.StatusCodes.BadOutOfRange)
            if value == previous:
                return ua.StatusCode()
            epoch = self.model.owner_epoch
            payload = "1" if value is True else "0" if value is False else str(value)

        def admitted(operation):
            with self.model.lock:
                updated = self.model.current(key)
                if not (self._mqtt.is_connected() and self.model.owner_epoch == epoch
                        and updated[0] == kind and updated[4]
                        and self._points.get(item.NodeId) == point):
                    return None
                return operation()

        # The long-lived subscriber never owns a Paho outbound command.
        # A broker PUBACK is not a physical readback or a measured new Value.
        topic = f"/devices/{key[0]}/controls/{key[1]}/on"
        if not self._send_once(topic, payload, admitted):
            return ua.StatusCode(ua.StatusCodes.BadNoCommunication)
        with self.model.lock:
            if self.model.owner_epoch != epoch or not self.model.current(key)[4]:
                return ua.StatusCode(ua.StatusCodes.BadNoCommunication)
            if self._points.get(item.NodeId) == point:
                self._points[item.NodeId] = (key, kind, value)
        return ua.StatusCode()
