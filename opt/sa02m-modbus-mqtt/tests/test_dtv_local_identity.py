"""Diagnostic-only DTV identity. No physical line, broker, or web/ACL."""
import json
import os
from pathlib import Path
import pty
import select
import socket
import tempfile
import threading
import time
import unittest
from unittest.mock import patch, Mock

from test_dtv_ce_channel_flags import _dtv
import bridge_dtv_identity as di
import bridge_scan_lease as leases
from bridge_serial import ModbusSerial, crc16, ScanHold

PIN = {"device_id": "dtv-COM3-1", "port": "/dev/COM3", "address": 1,
       "baudrate": 9600, "stopbits": 2, "word_order": "legacy-low-high",
       "expected_serial": 0x80ff0001}
NODE = (1, 2, 3)


class Evidence(unittest.TestCase):
    def setUp(self):
        self.p = _dtv()
        self.p._online = True
        self.port = Mock()
        self.p.get_port = Mock(return_value=self.port)
        self.track = di.Diagnostic(dict(PIN), self.p, None, "cfg", None, "pin", NODE)
        self.track._same_route = Mock(return_value=True)
        self.read = self.port.try_diagnostic_input_registers
        self.read.return_value = [1, 0x80ff]
        self.time = 1000.
        p = patch.object(di, "clock", lambda: self.time)
        p.start()
        self.addCleanup(p.stop)

    def test_exact_profiles_and_no_main_status_mqtt_or_writes(self):
        for order, words in (("legacy-low-high", [1, 0x80ff]),
                             ("wb-high-low", [0x80ff, 1])):
            self.track.pin["word_order"] = order
            self.read.return_value = words
            self.track.sample()
            self.assertEqual(self.read.call_args.args[:3], (1, 270, 2))
            self.assertEqual(self.track.report()["serial"], PIN["expected_serial"])
            self.time += di.MIN_INTERVAL_S
        self.assertEqual(self.p.pub.mock_calls, [])
        self.assertEqual(self.p._fail_count, 0)
        self.assertTrue(self.p._online)
        self.assertTrue(all(c[0] == "try_diagnostic_input_registers" for c in self.port.mock_calls))

    def test_timeout_failed_decode_and_wrong_identity_hide_prior_sample(self):
        self.track.sample()
        for value in (TimeoutError(), [1], [True, 0x80ff], [0, 0],
                      [0xffff, 0xffff], [2, 0x80ff], [0x80ff, 1], ScanHold()):
            with self.subTest(value=value):
                self.time += di.MIN_INTERVAL_S
                self.read.side_effect = value if isinstance(value, Exception) else None
                self.read.return_value = value
                self.track.sample()
                self.assertFalse(self.track.report()["ok"])
                self.assertNotIn("serial", self.track.report())
        self.assertEqual(self.p.pub.mock_calls, [])
        self.assertEqual(self.p._fail_count, 0)

    def test_not_reissued_early_and_stop_restart_config_age_never_resurrect(self):
        self.track.sample()
        self.time += 1
        self.track.sample()
        self.read.assert_called_once()
        self.track._same_route.return_value = False
        self.assertEqual(self.track.report()["error"], "route_changed")
        self.track._same_route.return_value = True
        self.p._online = False
        self.assertEqual(self.track.report()["error"], "not_online")
        self.p._online = True
        self.time += di.AGE_LIMIT_S
        self.assertEqual(self.track.report()["error"], "stale")
        self.p._stop.set()
        self.track.sample()
        self.assertEqual(self.track.report()["error"], "stopped")
        self.assertEqual(di.Diagnostic(PIN, self.p, None, "cfg", None, "pin", NODE)._last, None)

    def test_scan_handoff_in_diagnostic_invalidates_even_successful_response(self):
        def steal(*_):
            epoch = self.track.pause()
            self.track.resume(epoch)
            return [1, 0x80ff]
        self.read.side_effect = steal
        self.track.sample()
        self.assertEqual(self.track.report()["error"], "no_sample")
        self.read.side_effect = None
        self.time += di.MIN_INTERVAL_S
        self.track.sample()
        self.assertTrue(self.track.report()["ok"])
        with patch.object(di, "active", self.track), patch.object(leases, "_pause"), \
                patch.object(leases, "_resume"):
            spec = {"via": "com", "port": PIN["port"]}
            leases.apply_hold(spec)
            leases.apply_hold(spec)
            self.assertEqual(self.track.report()["error"], "scan_hold")
            leases.release_hold(spec)
            self.track.sample()
            self.assertEqual(self.track.report()["error"], "scan_hold")
            leases.release_hold(spec)
            self.assertEqual(self.track.report()["error"], "no_sample")

    @unittest.skipUnless(os.geteuid() == 0, "real root Linux UNIX-socket fixture")
    def test_local_api_reads_once_without_a_lease_or_poll(self):
        self.track.sample()
        with tempfile.TemporaryDirectory() as tmp, patch.object(di, "active", self.track), \
                patch.object(leases, "apply_hold") as hold:
            path = str(Path(tmp) / "producer.sock")
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(path)
                server.listen(1)
                def receive():
                    with server.accept()[0] as s:
                        leases.handle(s)
                t = threading.Thread(target=receive, daemon=True)
                t.start()
                self.assertEqual(di.query(path)["serial"], PIN["expected_serial"])
                t.join(2)
                self.assertFalse(t.is_alive())
            self.read.assert_called_once()
            hold.assert_not_called()
            self.assertEqual(di.query(path)["error"], "local_producer_unavailable")


    @unittest.skipUnless(os.geteuid() == 0, "root/nonroot peer fixture")
    def test_api_denies_nonroot_even_if_socket_mode_drifted(self):
        import subprocess
        import sys

        self.track.sample()
        with tempfile.TemporaryDirectory() as tmp, patch.object(di, "active", self.track):
            path = str(Path(tmp) / "producer.sock")
            os.chmod(tmp, 0o755)
            with socket.socket(socket.AF_UNIX) as server:
                server.bind(path)
                os.chmod(path, 0o777)
                server.listen(1)
                def receive():
                    with server.accept()[0] as s:
                        leases.handle(s)
                t = threading.Thread(target=receive, daemon=True)
                t.start()
                argv = [sys.executable, "-B", str(Path(di.__file__))]
                result = subprocess.run(argv, user=65534, group=65534, extra_groups=[],
                                        env={**os.environ, "SA02M_MQTT_SCAN_LEASE_SOCK": path},
                                        capture_output=True, timeout=3, check=False)
                self.assertEqual(result.returncode, 3, msg=result.stderr)
                self.assertEqual(json.loads(result.stdout), {"ok": False, "error": "rejected"})
                t.join(2)
                self.assertFalse(t.is_alive())


class Route(unittest.TestCase):
    def test_duplicates_aliases_framing_and_default_route(self):
        row = dict(id=PIN["device_id"], port=PIN["port"], type="dtv",
                   address=1, baudrate=9600, stopbits=2)
        alias = dict(row, id="other", port="/dev/ttyAUDIT")
        with patch.object(di, "port_identity", return_value=NODE):
            self.assertTrue(di.unique_route(PIN, [row], NODE))
            self.assertFalse(di.unique_route(PIN, [row, alias], NODE))
            self.assertFalse(di.unique_route(PIN, [row, dict(alias, address=7, stopbits=1)], NODE))
            self.assertFalse(di.unique_route(PIN, [row, dict(row, port="/dev/COM4")], NODE))
            self.assertTrue(di.unique_route(PIN, [row, dict(alias, address=7)], NODE))

    @unittest.skipUnless(os.geteuid() == 0, "root-owned file fixture")
    def test_pin_must_be_explicit_valid_root_owned_and_immutable_to_other_users(self):
        with tempfile.TemporaryDirectory() as d:
            fp = Path(d) / "pin.json"
            fp.write_text(json.dumps(PIN))
            self.assertEqual(di.load_pin(fp)[0], PIN)
            for updates in ({"expected_serial": True}, {"address": 0}, {"expected_serial": 0xffffffff},
                            {"word_order": "guess"}, {"port": "/dev/ttyS1"}, {"something": 0}):
                fp.write_text(json.dumps({**PIN, **updates}))
                with self.assertRaises(ValueError):
                    di.load_pin(fp)
            fp.write_text(json.dumps(PIN))
            fp.chmod(0o666)
            with self.assertRaises(ValueError):
                di.load_pin(fp)
            link = Path(d) / "link"
            link.symlink_to(fp)
            with self.assertRaises(OSError):
                di.load_pin(link)


    @unittest.skipUnless(os.geteuid() == 0, "root-owned file fixture")
    def test_configure_and_invalidate_receipt_on_real_config_and_pin_replacement(self):
        row = dict(id=PIN["device_id"], port=PIN["port"], type="dtv",
                   address=1, baudrate=9600, stopbits=2)
        p = _dtv()
        p.baudrate, p.stopbits, p._online = 9600, 2, True
        p.get_port = Mock()
        p.get_port.return_value.try_diagnostic_input_registers.return_value = [1, 0x80ff]
        with tempfile.TemporaryDirectory() as d, patch.object(di, "port_identity", return_value=NODE), \
                patch.object(di, "active", None):
            cfg, pin = Path(d) / "bridge.yaml", Path(d) / "pin.json"
            cfg.write_text("synthetic original")
            pin.write_text(json.dumps(PIN))
            token = di.config_stamp(cfg)
            di.configure([row], [p], cfg, token, pin)
            self.assertIsNotNone(di.active)
            di.active.sample()
            self.assertEqual(di.active.report()["serial"], PIN["expected_serial"])
            cfg.write_text("synthetic changed")
            self.assertEqual(di.active.report()["error"], "route_changed")
            di.configure([row], [p], cfg, token, pin)
            self.assertIsNone(di.active)  # refuses to bind older active config
            di.configure([row], [p], cfg, di.config_stamp(cfg), pin)
            di.active.sample()
            self.assertTrue(di.active.report()["ok"])
            replacement = Path(d) / "new.json"
            replacement.write_text(json.dumps(PIN))
            replacement.replace(pin)
            self.assertEqual(di.active.report()["error"], "route_changed")


class Wire(unittest.TestCase):
    @unittest.skipUnless(os.environ.get("DTV_TEST_PTY") == "1", "opt-in synthetic UART")
    def test_exact_fc04_across_real_pty_and_never_queues_behind_busy_line(self):
        master, slave = pty.openpty()
        try:
            path = os.ttyname(slave)
            port = ModbusSerial(path, 9600, stopbits=2)
            with patch("bridge_serial._port_client", return_value=(Mock(), None)):
                with self.assertRaises(TimeoutError):
                    port.try_diagnostic_input_registers(1, 270, 2, time.monotonic() + 1)
                self.assertIsNone(port._ser)
                port._ensure_open()
                def answer():
                    result = select.select([master], [], [], 1)[0]
                    if not result:
                        return
                    frame = os.read(master, 64)
                    frames.append(frame)
                    body = bytes.fromhex("01 04 04 00 01 80 FF")
                    os.write(master, body + crc16(body).to_bytes(2, "little"))
                frames = []
                thread = threading.Thread(target=answer, daemon=True)
                thread.start()
                self.assertEqual(port.try_diagnostic_input_registers(
                    1, 270, 2, time.monotonic() + di.READ_LIMIT_S), [1, 0x80ff])
                thread.join(2)
                expected = bytes.fromhex("01 04 01 0E 00 02")
                self.assertEqual(frames, [expected + crc16(expected).to_bytes(2, "little")])
                with port._prio.writing():
                    with self.assertRaises(TimeoutError):
                        port.try_diagnostic_input_registers(1, 270, 2, time.monotonic()+1)
                self.assertFalse(select.select([master], [], [], .01)[0])
                port.close()
        finally:
            os.close(slave)
            os.close(master)
