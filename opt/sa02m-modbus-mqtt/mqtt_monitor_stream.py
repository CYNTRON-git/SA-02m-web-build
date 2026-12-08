#!/usr/bin/env python3
"""SSE MQTT monitor: cache snapshot (ms) + live updates without retained flood."""
import json
import os
import sys
import time
from threading import RLock
from pathlib import Path
from uuid import uuid4

from bridge_meta import device_id_from_query, proven_live_cache
from mqtt_live_snapshot import WireObservations

try:
    import paho.mqtt.client as mqtt
except ImportError:
    sys.exit(2)

CACHE_DIR = Path(os.environ.get("SA02M_MQTT_LIVE_CACHE", "/run/sa02m-modbus-mqtt"))
_CTRL_SKIP = frozenset({"module_type", "connection"})
_FLUSH_INTERVAL_S = 0.05
_MAX_BATCH = 48
_WIRE_PROOF_TTL = 8.0


def sse_line(topic: str, value: str, ts: str | None = None) -> str:
    payload = json.dumps({
        "ts": ts or time.strftime("%H:%M:%S"),
        "topic": topic,
        "value": value,
    }, ensure_ascii=False)
    return f"data: {payload}\n\n"


class SseBatcher:
    def __init__(self) -> None:
        self._buf: list[str] = []
        self._last_flush = time.monotonic()
        self.lock = RLock()

    def push(self, topic: str, value: str, ts: str | None = None) -> None:
        with self.lock:
            self._buf.append(sse_line(topic, value, ts))
            if len(self._buf) >= _MAX_BATCH:
                self.flush(force=True)

    def flush(self, force: bool = False) -> None:
        with self.lock:
            if not self._buf:
                return
            now = time.monotonic()
            if not force and (now - self._last_flush) < _FLUSH_INTERVAL_S:
                return
            sys.stdout.write("".join(self._buf))
            sys.stdout.flush()
            self._buf.clear()
            self._last_flush = now


def seed_from_cache(device: str, batcher: SseBatcher) -> int:
    data = proven_live_cache(CACHE_DIR, device)
    if data is None:
        return 0
    base = f"/devices/{device}/controls"
    n = 0
    controls = data.get("controls") if data.get("ok") is True else {}
    for name, val in (controls or {}).items():
        if name not in _CTRL_SKIP:
            batcher.push(f"{base}/{name}", str(val))
            n += 1
    for name, val in (data.get("units") or {}).items():
        batcher.push(f"{base}/{name}/meta/units", str(val))
        n += 1
    for name, val in (data.get("errors") or {}).items():
        if val:
            batcher.push(f"{base}/{name}/meta/error", str(val))
            n += 1
    batcher.flush(force=True)
    return n


def mqtt_client_v5(client_id: str) -> mqtt.Client:
    return mqtt.Client(callback_api_version=mqtt.CallbackAPIVersion.VERSION2,
                       client_id=client_id, protocol=mqtt.MQTTv5)


def main() -> None:
    device = device_id_from_query(sys.argv[1] if len(sys.argv) > 1 else "")
    if device is None:
        print("Content-Type: text/event-stream")
        print()
        print("event: error")
        print("data: device required")
        print()
        sys.stdout.flush()
        return

    print("Content-Type: text/event-stream")
    print("Cache-Control: no-store")
    print("X-Accel-Buffering: no")
    print()
    sys.stdout.flush()

    batcher = SseBatcher()
    seeded = seed_from_cache(device, batcher)
    monitor_topic = f"/devices/{device}/_monitor"
    wire = WireObservations(device)
    approved, sub_mid, reported = False, None, False
    last_proof = 0.0

    def status(ready):
        nonlocal reported
        reported = ready
        batcher.push(monitor_topic, json.dumps({"seeded": seeded, "live": ready}))
        batcher.flush(force=True)

    status(False)
    if not hasattr(mqtt, "CallbackAPIVersion"):
        return

    def on_connect(c, _u, _flags, reason, _props):
        nonlocal approved, sub_mid, last_proof
        with batcher.lock:
            wire.reset()
            approved, sub_mid, last_proof = False, None, 0.0
            if not reason.is_failure:
                rc, mid = c.subscribe(wire.subscriptions())
                if rc == mqtt.MQTT_ERR_SUCCESS:
                    sub_mid = mid

    def on_subscribe(_c, _u, mid, reasons, _p):
        nonlocal approved
        with batcher.lock:
            approved = (sub_mid is not None and mid == sub_mid and len(reasons) == 4
                        and not any(reason.is_failure for reason in reasons))

    def on_disconnect(_c, _u, _flags, _reason, _props):
        nonlocal approved, sub_mid, last_proof
        with batcher.lock:
            approved, sub_mid, last_proof = False, None, 0.0
            wire.reset()
            status(False)

    def on_message(_c, _u, msg):
        nonlocal last_proof
        with batcher.lock:
            if not approved:
                return
            old_ready = wire.ready
            events = wire.on_message(msg)
            value_topics = {wire.prefix + name for name in wire.controls}
            if any(top in value_topics for top, _ in events):
                last_proof = time.monotonic()
            if wire.ready and not old_ready:
                # A device-level clear can follow the qualified control receipt.
                for name, val in wire.controls.items():
                    batcher.push(wire.prefix + name, val)
                events = [(top, val) for top, val in events if top not in value_topics]
            for top, val in events:
                if wire.ready or top.endswith(("/meta/units", "/meta/error")):
                    batcher.push(top, val)
            if wire.ready != reported:
                status(wire.ready)
            batcher.flush()

    client = mqtt_client_v5(uuid4().hex[:23])
    client.on_connect = on_connect
    client.on_subscribe = on_subscribe
    client.on_disconnect = on_disconnect
    client.on_message = on_message
    try:
        client.connect("127.0.0.1", 1883, 10, clean_start=True)
    except (OSError, RuntimeError, ValueError):
        return
    client.loop_start()

    try:
        while True:
            time.sleep(1)
            with batcher.lock:
                # The broker can survive its publisher. It will not close this
                # reader's connection, so readiness must still expire.
                if last_proof and time.monotonic() - last_proof > _WIRE_PROOF_TTL:
                    last_proof = 0.0
                    wire.controls.clear()
                    wire.candidates.clear()
                    if reported:
                        status(False)
                batcher.flush(force=True)
                print(": heartbeat\n")
                sys.stdout.flush()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            client.loop_stop()
            client.disconnect()
        finally:
            batcher.flush(force=True)


if __name__ == "__main__":
    main()
