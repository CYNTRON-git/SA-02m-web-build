"""Legacy origin/readback smoke with real python-opcua + MQTT, always on loopback.

Pass only the path of a local mosquitto binary. No configured host, physical
addresses, credentials or shared broker state are used.
"""
from __future__ import annotations

import importlib.metadata as md
import json
import os
from pathlib import Path
import queue
import socket
import subprocess
import sys
import tempfile
import time
import warnings

from opcua import Client, ua
import paho.mqtt.client as mqtt


def wait_for(check, seconds=15):
    deadline = time.monotonic() + seconds
    while time.monotonic() < deadline:
        if value := check():
            return value
        time.sleep(0.05)
    raise TimeoutError("fixture condition unavailable")


def local_port():
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


def run(mosquitto, root):
    broker_port, ua_port = local_port(), local_port()
    assert ua_port != broker_port
    broker_conf = root / "broker.conf"
    broker_conf.write_text(
        f"listener {broker_port} 127.0.0.1\nallow_anonymous true\npersistence false\n"
    )
    address = f"opc.tcp://127.0.0.1:{ua_port}/sa02m/"
    config = root / "gateway.json"
    config.write_text(json.dumps({
        "mqtt": {"host": "127.0.0.1", "port": broker_port},
        "opcua": {"host": "127.0.0.1", "port": ua_port, "allow_from": ["127.0.0.1/32"]},
    }))
    env = {k: v for k, v in os.environ.items() if k not in
           ("NOTIFY_SOCKET", "WATCHDOG_USEC", "SA02M_OPCUA_CONFIG")}
    broker = subprocess.Popen([mosquitto, "-c", str(broker_conf)], env=env,
                              stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    gateway = None
    ua_client = None
    observer = None
    base = "/devices/fixture/controls/switch"
    received = queue.Queue()
    try:
        def probe(port):
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.2):
                    return True
            except OSError:
                return False

        wait_for(lambda: probe(broker_port))
        with warnings.catch_warnings():
            warnings.simplefilter("ignore", DeprecationWarning)
            observer = mqtt.Client(mqtt.CallbackAPIVersion.VERSION1, client_id="opcua-local-smoke")
        authorized = []
        observer.on_subscribe = lambda _c, _u, _mid, q: authorized.append(q)
        observer.on_message = lambda _c, _u, m: received.put((m.payload.decode(), m.qos, m.retain))
        observer.connect("127.0.0.1", broker_port)
        observer.loop_start()
        observer.subscribe(base + "/on", qos=1)
        wait_for(lambda: authorized)
        gateway_log = root / "gateway.log"
        entry = Path(__file__).resolve().parents[1] / "sa02m-mqtt-opcua.py"
        with gateway_log.open("wb") as output:
            gateway = subprocess.Popen([sys.executable, "-B", str(entry), "-c", str(config)],
                                       env=env, stdout=output, stderr=subprocess.STDOUT)
        wait_for(lambda: probe(ua_port), 30)
        ua_client = Client(address, timeout=3)
        ua_client.connect()
        namespace = ua_client.get_namespace_index("urn:sa02m:mqtt-opcua")
        wait_for(lambda: "initial nodes)" in gateway_log.read_text(errors="replace"))

        def publish(suffix, value):
            info = observer.publish(base + suffix, value, qos=1, retain=True)
            info.wait_for_publish(3)
            assert info.is_published()

        def browse():
            try:
                return ua_client.get_objects_node().get_child([f"{namespace}:fixture",
                                                                f"{namespace}:switch"])
            except ua.UaStatusCodeError:
                return None

        def quiet():
            try:
                item = received.get(timeout=0.3)
            except queue.Empty:
                return
            raise AssertionError(f"Unexpected command: {item!r}")

        publish("/meta/type", "switch")
        publish("/meta/readonly", "0")
        publish("", "0")
        actual = wait_for(browse)
        assert actual.get_value() is False
        publish("", "1")
        wait_for(lambda: actual.get_value() is True)
        quiet()  # a real MQTT observation is never reflected as an /on command
        publish("", "0")
        wait_for(lambda: actual.get_value() is False)
        quiet()
        actual.set_value(True)
        actual.set_value(True)
        assert received.get(timeout=4) == ("1", 1, False)
        assert actual.get_value() is False  # still observed value, no optimistic write
        quiet()
        publish("", "1")
        wait_for(lambda: actual.get_value() is True)
        quiet()

        try:
            actual.set_value("invalid")
        except ua.UaStatusCodeError as exc:
            assert exc.code == ua.StatusCodes.BadTypeMismatch
        else:
            raise AssertionError("Expected typed rejection")
        quiet()

        broker.terminate()
        broker.wait(timeout=6)
        wait_for(lambda: "MQTT disconnected" in gateway_log.read_text(errors="replace"))
        try:
            actual.set_value(False)
        except ua.UaStatusCodeError as exc:
            assert exc.code == ua.StatusCodes.BadNoCommunication
        else:
            raise AssertionError("MQTT is down; OPC UA command must not claim success")
        assert actual.get_value() is True
        return {
            "opcua": md.version("opcua"), "paho-mqtt": md.version("paho-mqtt"),
            "telemetry_commands": 0, "distinct_external_command": 1,
            "duplicate_external_command": 0, "readback_not_optimistic": True,
            "bad_type_rejected": True, "broker_offline_rejected": True,
        }
    except Exception:
        if gateway is not None:
            print(gateway_log.read_text(errors="replace"), file=sys.stderr)
        raise
    finally:
        if ua_client is not None:
            ua_client.disconnect()
        if observer is not None:
            observer.disconnect()
            observer.loop_stop()
        for process in (gateway, broker):
            if process is not None and process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=10)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


if __name__ == "__main__":
    if len(sys.argv) != 2 or not Path(sys.argv[1]).is_absolute():
        raise SystemExit("usage: legacy_local_fixture.py /absolute/path/to/mosquitto")
    with tempfile.TemporaryDirectory(prefix="opcua-local-") as work:
        print(json.dumps(run(sys.argv[1], Path(work)), sort_keys=True))
