"""Cold-read acceptance: real Mosquitto/bridge/reader child processes, inert bus."""
import json
import os
from pathlib import Path
import runpy
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_mqtt_reconnect_broker import (BIN, Broker, BRIDGE, BRIDGE_EPOCH, DEV_ERROR,
                                       HoldOneAck, ID, QUALITY, VALUE, retained, wait_until)
from bridge_meta import LIVE_PROPERTY, live_receipt
from mqtt_live_snapshot import WireObservations

SOURCE = Path(__file__).resolve().parents[1]
THIS = Path(__file__).resolve()
OLD, NEW = "235596386", "235596389"


def msg(topic, value, proof=None, *, replay=False):
    return SimpleNamespace(topic=topic, payload=value.encode(), retain=replay,
                           properties=SimpleNamespace(UserProperty=[(LIVE_PROPERTY, proof)] if proof else []))


class WitnessUnit(unittest.TestCase):
    def test_retained_wrong_receipt_later_observation_error_disconnect_and_owner(self):
        reader = WireObservations(ID)
        a, b = "a" * 32 + ".1", "a" * 32 + ".2"
        reader.on_message(msg(VALUE, OLD, a, replay=True))
        reader.on_message(msg(QUALITY, "", live_receipt(a, OLD)))
        self.assertFalse(reader.ready)
        reader.on_message(msg(VALUE+"-neighbor", OLD, a))
        reader.on_message(msg(VALUE, OLD, a))
        reader.on_message(msg(VALUE, OLD, b))
        reader.on_message(msg(QUALITY, "", live_receipt(a, OLD)))  # delayed, same digits
        self.assertFalse(reader.ready)
        reader.on_message(msg(QUALITY, "", live_receipt(b, NEW)))  # wrong bytes
        self.assertFalse(reader.ready)
        self.assertEqual(reader.on_message(msg(QUALITY, "", live_receipt(b, OLD))),
                         [(VALUE, OLD), (QUALITY, "")])
        self.assertEqual(reader.controls, {"serial": OLD})
        reader.on_message(msg(DEV_ERROR, "r"))
        reader.on_message(msg(DEV_ERROR, ""))
        self.assertFalse(reader.ready)
        reader.on_message(msg(VALUE, OLD, "b" * 32 + ".1"))
        reader.reset()
        reader.on_message(msg(QUALITY, "", live_receipt("b" * 32 + ".1", OLD)))
        self.assertFalse(reader.ready)


class CachePartialRecovery(unittest.TestCase):
    def test_partial_read_after_outage_never_reuses_other_control_or_ui_receipt(self):
        import bridge_mqtt
        import mqtt_live_snapshot
        import mqtt_monitor_poll
        cache = bridge_mqtt.DeviceLiveCache
        did = "fixture-partial-recovery"
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp)
            with patch.object(bridge_mqtt, "LIVE_CACHE_DIR", path), \
                    patch.object(mqtt_live_snapshot, "CACHE_DIR", path), \
                    patch.object(mqtt_monitor_poll, "CACHE_DIR", path):
                cache.open_read_witness()
                try:
                    cache.set_online(did, True)
                    cache.set_control(did, "serial", OLD)
                    cache.set_sensor_type(did, 1, 37)
                    cache.confirm_sensor_type(did, 1, 37, "first")
                    cache.flush_file(did)
                    before = mqtt_live_snapshot.read_cache_file(did)
                    self.assertEqual(before["controls"], {"serial": OLD})
                    self.assertEqual(before["sensor_types"], {"ai_1": "37"})

                    cache.set_online(did, False)
                    cache.flush_file(did)  # No units/diagnostics keep this file alive.
                    offline = mqtt_live_snapshot.read_cache_file(did)
                    self.assertFalse(offline["ok"])
                    self.assertEqual(offline["controls"], {})
                    self.assertNotEqual(offline["generation"], before["generation"])
                    self.assertEqual(cache.get_sensor_type(did, 1), 37)  # Driver unchanged.

                    # Events received while device was declared offline cannot
                    # carry over just because its temperature later answers.
                    cache.set_control(did, "serial", NEW)
                    cache.set_sensor_type(did, 2, 41)
                    cache.confirm_sensor_type(did, 1, 37, "offline")
                    cache.set_online(did, False)
                    cache.set_online(did, True)
                    cache.set_control(did, "temperature", "22.5")
                    cache.flush_file(did)
                    recovered = mqtt_live_snapshot.read_cache_file(did)
                    self.assertEqual(recovered["generation"], offline["generation"])
                    self.assertEqual(recovered["controls"], {"temperature": "22.5"})
                    self.assertEqual(recovered["sensor_types"], {})
                    self.assertEqual(recovered["sensor_type_confirmations"], {})
                    monitor = mqtt_monitor_poll.poll(did)
                    self.assertEqual(monitor["generation"], recovered["generation"])
                    self.assertEqual([event["topic"] for event in monitor["events"]],
                                     [f"/devices/{did}/controls/temperature"])

                    # Re-reading identical digits is new evidence, and normal
                    # healthy polls preserve other observed controls.
                    cache.set_online(did, True)
                    cache.set_control(did, "serial", OLD)
                    cache.set_sensor_type(did, 1, 37)
                    cache.flush_file(did)
                    now = mqtt_live_snapshot.read_cache_file(did)
                    self.assertEqual(now["generation"], recovered["generation"])
                    self.assertEqual(now["controls"], {"temperature": "22.5", "serial": OLD})
                    self.assertEqual(now["sensor_types"], {"ai_1": "37"})
                finally:
                    cache.close_read_witness()


@unittest.skipUnless(BIN and sys.platform.startswith("linux") and os.geteuid() != 0,
                     "unprivileged Linux and SA02M_TEST_MOSQUITTO with persistence required")
class ProcessReadFence(unittest.TestCase):
    def setUp(self):
        self.broker = Broker()
        self.bridge = None
        self.root = self.broker.path
        self.addCleanup(self.broker.close)
        self.addCleanup(self.stop_bridge)
        self.cache = self.root / "live"
        self.state = self.root / "physical"
        self.env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1",
                    "SA02M_MQTT_LIVE_CACHE": str(self.cache),
                    "SA02M_MQTT_CONFIG": str(self.root / "bridge.json"),
                    "SA02M_WB_TEMPLATES_DIR": str(self.root),
                    "SA02M_MQTT_SCAN_LEASE_SOCK": str(self.root / "scan.sock"),
                    "WATCHDOG_USEC": "0", "NOTIFY_SOCKET": ""}
        (self.root / "config-freshness.json").write_text(json.dumps({"device": {"channels": [
            {"name": "serial", "reg_type": "input", "address": 10, "format": "u32", "type": "text"}
        ]}}))

    def physical(self, value):
        stage = self.state.with_suffix(".stage")
        stage.write_text(value)
        stage.replace(self.state)

    def start_bridge(self, port=None):
        (self.root / "bridge.json").write_text(json.dumps({"mqtt": {
            "broker": "127.0.0.1", "port": port or self.broker.port,
            "bridge_device_id": "fixture-bridge", "reconnect_delay_s": 1,
            "max_unchanged_interval": 0.18,
        }, "devices": [{
            "id": ID, "type": "template", "template": "freshness",
            "port": "/dev/COM2", "address": 1, "fast_modbus": False,
            "poll_s": .09, "offline_after_fails": 1, "backoff_base_s": .1,
        }]}))
        with (self.root / "bridge.log").open("a") as log:
            self.bridge = subprocess.Popen([sys.executable, "-B", str(THIS), "--bridge", str(self.state)],
                                           env=self.env, stdout=log, stderr=log)

    def stop_bridge(self):
        if self.bridge is not None:
            self.bridge.kill()
            self.assertEqual(self.bridge.wait(timeout=4), -signal.SIGKILL)
            self.bridge = None

    def stop_broker(self):
        proc = self.broker.proc
        proc.kill()
        self.assertEqual(proc.wait(timeout=4), -signal.SIGKILL)
        self.broker.proc = None

    def checkpoint(self):
        target = self.root / "mosquitto.db"
        prev = target.stat().st_mtime_ns if target.is_file() else 0
        self.broker.proc.send_signal(signal.SIGUSR1)
        wait_until(lambda: target.is_file() and target.stat().st_size > 64
                   and target.stat().st_mtime_ns != prev)

    def read(self, source, timeout=".6"):
        # A fresh exec means no reader-side cache and no reusable MQTT session.
        result = subprocess.run([sys.executable, "-B", str(THIS), "--reader", source,
                                 str(self.broker.port), timeout], env=self.env, text=True,
                                capture_output=True, timeout=4)
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def confirmed(self, number, medium):
        def read():
            self.assertIsNone(self.bridge.poll(), (self.root / "bridge.log").read_text())
            got = self.read(medium)
            if got.get("ok") and got.get("controls", {}).get("serial") == number:
                return got
        return wait_until(read, timeout=8)

    def test_broker_first_retains_false_ready_only_for_unqualified_reader(self):
        self.broker.start()
        self.physical(OLD)
        self.start_bridge()
        before = self.confirmed(OLD, "wire")
        cache_before = self.confirmed(OLD, "cache")
        self.assertEqual(self.read("poll")["events"][0]["value"], OLD)
        self.checkpoint()
        self.stop_broker()  # broker cannot deliver the old producer Will
        self.stop_bridge()
        self.assertTrue((self.cache / f"{ID}.json").is_file(), "do not clean /run")
        self.broker.start()
        raw = retained(self.broker.port)
        self.assertEqual((raw.get(VALUE), raw.get(BRIDGE+"/controls/connection")), (OLD, "1"))
        self.assertEqual(raw[BRIDGE_EPOCH], before["generation"])
        self.assertFalse(any(t in raw for t in (QUALITY, DEV_ERROR, BRIDGE+"/meta/error")))
        for medium in ("wire", "cache", "poll"):
            data = self.read(medium)
            self.assertFalse(data["ok"], (medium, data))
            self.assertFalse(data.get("controls") or data.get("events"), (medium, data))
        self.physical("missing")
        self.start_bridge()
        wait_until(lambda: retained(self.broker.port).get(QUALITY) == "r")
        self.assertFalse(self.read("wire")["ok"])
        self.assertFalse(self.read("cache")["ok"])
        self.physical(NEW)
        self.assertNotEqual(self.confirmed(NEW, "wire")["generation"], before["generation"])
        self.assertNotEqual(self.confirmed(NEW, "cache")["generation"], cache_before["generation"])

    def test_bridge_first_does_not_make_old_digits_current(self):
        self.broker.start()
        self.physical(OLD)
        self.start_bridge()
        before = self.confirmed(OLD, "wire")
        self.checkpoint()
        self.stop_broker()
        self.stop_bridge()
        self.physical("missing")
        witness = self.cache / ".read-witness"
        previous = witness.read_bytes()
        self.start_bridge()
        wait_until(lambda: witness.read_bytes() != previous)
        self.assertFalse(self.read("cache")["ok"])
        self.broker.start()
        wait_until(lambda: retained(self.broker.port).get(QUALITY) == "r")
        self.assertFalse(self.read("wire")["ok"])
        self.physical(OLD)
        self.assertNotEqual(self.confirmed(OLD, "wire")["generation"], before["generation"])

    def test_real_puback_held_keeps_live_packet_unconfirmed(self):
        self.broker.start()
        self.physical("missing")
        proxy = HoldOneAck(self.broker.port)
        self.addCleanup(proxy.close)
        self.start_bridge(proxy.port)
        wait_until(lambda: retained(self.broker.port).get(QUALITY) == "r")
        proxy.armed.set()
        markers = ("wire-subscribed", "wire-seen")
        writer = subprocess.Popen([sys.executable, "-B", str(THIS), "--reader", "wire",
                                   str(self.broker.port), "1.25", *(str(self.root / f) for f in markers)],
                                  env=self.env, text=True, stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        try:
            wait_until(lambda: (self.root / markers[0]).exists(), timeout=3)
            self.physical(OLD)
            self.assertTrue(proxy.dropped.wait(2), "withhold actual broker value PUBACK")
            observed, errors = writer.communicate(timeout=3)
            self.assertEqual(writer.returncode, 0, errors)
            self.assertFalse(json.loads(observed)["ok"])
            self.assertEqual((self.root / markers[1]).read_text(), OLD)
            self.assertEqual(retained(self.broker.port).get(VALUE), OLD)
            self.stop_bridge()
            self.assertFalse(self.read("wire")["ok"])
        finally:
            if writer.poll() is None:
                writer.kill()
                writer.wait(timeout=4)


def child():
    from pathlib import Path
    sys.path.insert(0, str(SOURCE))
    if sys.argv[1] == "--reader":
        from mqtt_live_snapshot import read_cache_file, snapshot_paho, unconfirmed
        medium, tcp, timeout, *markers = sys.argv[2:]
        if markers:
            # Observe the actual SUBACK and the actual live value without
            # changing either MQTT packet or the reader's decision.
            import mqtt_live_snapshot as live
            on_value = live.WireObservations.on_message
            def record_value(self, message):
                if message.topic == VALUE and not message.retain:
                    Path(markers[1]).write_bytes(message.payload)
                return on_value(self, message)
            live.WireObservations.on_message = record_value
            class ObservedClient(live.mqtt.Client):
                def subscribe(self, *args, **kwargs):
                    callback = self.on_subscribe
                    def record_ack(c, u, mid, reasons, props):
                        callback(c, u, mid, reasons, props)
                        if reasons and not any(r.is_failure for r in reasons):
                            Path(markers[0]).touch()
                    self.on_subscribe = record_ack
                    return super().subscribe(*args, **kwargs)
            live.mqtt.Client = ObservedClient
        if medium == "wire":
            decision = snapshot_paho(ID, port=int(tcp), timeout_s=float(timeout))
        elif medium == "poll":
            from mqtt_monitor_poll import poll
            decision = poll(ID)
        else:
            decision = read_cache_file(ID) or unconfirmed(ID, source="cache")
        print(json.dumps(decision))
        return

    import bridge_serial
    class Inert:
        def read_input_registers(self, unit, start, qty):
            answer = Path(sys.argv[2]).read_text()
            if answer == "missing":
                raise OSError("no fixture answer")
            assert (unit, start, qty) == (1, 10, 2)
            n = int(answer)
            return [n >> 16, n & 0xFFFF]

    bridge_serial.get_port = lambda *a, **k: Inert()
    runpy.run_path(str(SOURCE / "modbus_mqtt_bridge.py"), run_name="__main__")


if __name__ == "__main__":
    child()
