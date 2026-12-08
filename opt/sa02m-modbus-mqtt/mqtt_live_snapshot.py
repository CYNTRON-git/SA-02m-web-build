#!/usr/bin/env python3
"""Read only a current bridge cache or a broker-acknowledged live sample."""
import json
import os
import re
import sys
import time
from pathlib import Path
from uuid import uuid4

from bridge_meta import (LIVE_PROPERTY, device_id_from_query, live_observation_epoch,
                         live_receipt, proven_live_cache, valid_device_id)

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None

CACHE_DIR = Path(os.environ.get("SA02M_MQTT_LIVE_CACHE", "/run/sa02m-modbus-mqtt"))
_CONTROL = re.compile(r"([^/]+)(?:/meta/(units|error))?$")
_SKIP_CTRL = frozenset({"module_type", "connection"})


def read_cache_file(device: str, max_age_s: float = 8.0) -> dict | None:
    data = proven_live_cache(CACHE_DIR, device, max_age_s)
    if data is None:
        return None
    for field in ("controls", "units", "errors", "sensor_types", "sensor_type_confirmations"):
        if not isinstance(data.get(field), dict):
            data[field] = {}
    if not data["controls"] and not data["errors"] and data.get("ok") is not False:
        return None
    data["source"] = "cache"
    data.pop("cache_epoch", None)
    data.pop("link_revision", None)
    data.pop("cache_monotonic", None)
    if data.get("ok") is True:
        data["freshness"] = "observed"
    else:
        data.update(ok=False, freshness="unconfirmed", controls={}, sensor_types={},
                    sensor_type_confirmations={})
    return data


def _observation_property(message):
    prop = getattr(getattr(message, "properties", None), "UserProperty", ()) or ()
    values = [value for key, value in prop if key == LIVE_PROPERTY]
    return values[0] if len(values) == 1 else None


class WireObservations:
    """Proof never comes from retained history or a different client/epoch.

    The reader needs both a live value and the corresponding *subsequent*
    ACK-gated clear from the exact control, in the same connection. No absence
    of a retained error or mere retained session UUID can stand in for proof.
    """
    def __init__(self, device):
        self.base = f"/devices/{device}"
        self.prefix = self.base + "/controls/"
        self.reset()

    def reset(self):
        self.generation = None
        self.retired = set()
        self.sequences = {}
        self.candidates = {}
        self.controls = {}
        self.units = {}
        self.errors = {}
        self.device_error = ""

    def subscriptions(self):
        return [
            # RH=2 suppresses replay. RAP defaults to false so a publication
            # delivered live is eligible even when the producer also stores it.
            (self.prefix + "+", mqtt.SubscribeOptions(qos=1, retainHandling=2)),
            (self.prefix + "+/meta/units", mqtt.SubscribeOptions(qos=1)),
            (self.prefix + "+/meta/error", mqtt.SubscribeOptions(qos=1)),
            (self.base + "/meta/error", mqtt.SubscribeOptions(qos=1)),
        ]

    def on_message(self, message):
        topic = message.topic
        try:
            val = message.payload.decode("utf-8")
        except UnicodeDecodeError:
            return []
        if topic == self.base + "/meta/error":
            self.device_error = val
            if val:
                self.candidates.clear()
                self.controls.clear()
            return [(topic, val)]
        if not topic.startswith(self.prefix):
            return []
        m = _CONTROL.fullmatch(topic[len(self.prefix):])
        if not m:
            return []
        name, meta = m.groups()
        if meta == "units":
            self.units[name] = val
            return [(topic, val)]
        if meta == "error" and val:
            self.errors[name] = val
            self.candidates.pop(name, None)
            self.controls.pop(name, None)
            return [(topic, val)]
        if message.retain or name in _SKIP_CTRL:
            return []
        proof = _observation_property(message)
        if meta == "error":
            self.errors.pop(name, None)
            sample = self.candidates.get(name)
            if sample is not None and proof == live_receipt(*sample):
                self.controls[name] = sample[1]
                # Do not let a duplicate clear attest a later receipt.
                self.candidates.pop(name)
                return [(self.prefix + name, sample[1]), (topic, "")]
        elif epoch := live_observation_epoch(proof):
            if epoch in self.retired:
                return []
            if epoch != self.generation:
                if self.generation is not None:
                    self.retired.add(self.generation)
                self.controls.clear()
                self.candidates.clear()
                self.sequences.clear()
                self.generation = epoch
            seq = int(proof.split(".", 1)[1], 16)
            if seq <= self.sequences.get(name, 0):
                return []
            self.sequences[name] = seq
            self.candidates[name] = (proof, val)
            if self.controls.get(name) != val:
                self.controls.pop(name, None)
        else:
            # Even a live replay of acknowledged history lacks a current
            # observation. It must not inherit another publication's proof.
            self.candidates.pop(name, None)
            self.controls.pop(name, None)
        return []

    @property
    def ready(self):
        return not self.device_error and bool(self.controls)


def unconfirmed(device, *, error="observation_unconfirmed", source="mqtt", errors=None, units=None):
    return {"ok": False, "error": error, "device": device, "controls": {},
            "errors": errors or {}, "units": units or {}, "source": source,
            "freshness": "unconfirmed"}


def snapshot_paho(device: str, idle_s: float = 0.12, timeout_s: float = 0.9,
                  *, host: str = "127.0.0.1", port: int = 1883) -> dict:
    if mqtt is None or not hasattr(mqtt, "CallbackAPIVersion"):
        return unconfirmed(device, error="verified snapshot requires MQTT5 / Paho 2.x")

    wire = WireObservations(device)
    connected = approved = False
    last_rx = time.monotonic()
    sub_mid = None
    client = mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                         client_id=uuid4().hex[:23], protocol=mqtt.MQTTv5,
                         reconnect_on_failure=False)
    client.connect_timeout = timeout_s

    def on_connect(c, _userdata, _flags, reason, _props):
        nonlocal connected, sub_mid
        if not reason.is_failure:
            rc, mid = c.subscribe(wire.subscriptions())
            connected = rc == mqtt.MQTT_ERR_SUCCESS
            sub_mid = mid if connected else None

    def on_subscribe(_c, _u, mid, reasons, _p):
        nonlocal approved
        approved = (sub_mid is not None and mid == sub_mid and len(reasons) == 4
                    and not any(reason.is_failure for reason in reasons))

    def on_message(_c, _u, msg):
        nonlocal last_rx
        last_rx = time.monotonic()
        wire.on_message(msg)

    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_message = on_message
    try:
        until = time.monotonic() + timeout_s
        client.connect(host, port, keepalive=10, clean_start=True)
        while time.monotonic() < until:
            if client.loop(timeout=min(.03, max(0, until - time.monotonic()))) != mqtt.MQTT_ERR_SUCCESS:
                return unconfirmed(device, error="broker_disconnected")
            if connected and approved and wire.ready and time.monotonic() - last_rx >= idle_s:
                break
    except (OSError, RuntimeError, TypeError, ValueError):
        return unconfirmed(device, error="broker_unavailable")
    finally:
        try:
            client.disconnect()
            client.loop_write()
        except (OSError, RuntimeError):
            pass

    if not (approved and wire.ready):
        return unconfirmed(device, errors=wire.errors, units=wire.units)
    return {
        "ok": True, "device": device, "controls": wire.controls,
        "units": wire.units, "errors": wire.errors, "source": "mqtt",
        "freshness": "observed", "generation": wire.generation, "ts": time.time(),
    }


def snapshot(device: str) -> dict:
    if not valid_device_id(device):
        return unconfirmed(device, error="invalid device")
    cached = read_cache_file(device)
    if cached is not None:
        return cached
    return snapshot_paho(device)


def main() -> None:
    device = sys.argv[1] if len(sys.argv) == 2 else device_id_from_query(os.environ.get("QUERY_STRING", ""))
    print(json.dumps(snapshot(device), ensure_ascii=False))


if __name__ == "__main__":
    main()
