"""Exercise the same binary interface as the installed sudo command."""
from __future__ import annotations

import fcntl
import io
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib.config_control import serve, MAX_ARCHIVE_BYTES  # noqa: E402
from lib.control import Controller, control_lock, require_memory  # noqa: E402
from lib import transaction, PackageError  # noqa: E402


class TransportTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        (self.root/"etc").mkdir()
        (self.root/"run/sa02m-port-coordinator").mkdir(parents=True)
        (self.root/"etc/machine-id").write_text("b"*32)
        self.target = self.root/"etc/sa02m-modbus-mqtt.yaml"
        self.target.write_text("old")
        self.c = Controller(statedir=self.root/"update", require_secure=False)
        self.state = self.root/"var/lib/sa02m-config-archive"

    def call(self, op, data=b"", session="a"*64, length=None):
        output = io.BytesIO()
        self.assertEqual(serve(self.c, [op, session, str(len(data) if length is None else length)],
                               io.BytesIO(data), output, root=self.root), 0)
        headers, body = output.getvalue().split(b"\r\n\r\n", 1)
        self.assertIn(b"no-store", headers)
        if b"application/json" in headers:
            return json.loads(body)
        self.assertIn(b"application/octet-stream", headers)
        self.assertIn(b"Content-Length: %d\r\n" % len(body), headers)
        self.assertIn(b"X-SA02M-Size: %d" % len(body), headers)
        self.assertIn(b".sa02backup", headers)
        return body

    def consent(self, **kwargs):
        self.file = self.call("export")
        self.target.write_text("change")
        preview = self.call("preview", self.file)
        self.assertEqual(preview["changes"], ["/etc/sa02m-modbus-mqtt.yaml"])
        return json.dumps(dict(confirm=True, preview_id=preview["preview_id"], **kwargs)).encode()

    def test_preview_binds_same_session_and_is_consumed_once(self):
        msg = self.consent()
        self.assertEqual(self.call("restore", msg, session="d"*64)["error_code"], "E_DEVICE")
        self.assertEqual(self.call("restore", msg.replace(b"true", b"1"))["error_code"], "E_REQUEST")
        self.assertEqual(self.target.read_text(), "change")
        result = self.call("restore", msg)
        self.assertTrue(result["ok"] and result["reboot_required"])
        self.assertEqual(result["preview_id"], json.loads(msg)["preview_id"])
        self.assertEqual(self.target.read_text(), "old")
        self.assertEqual(self.call("restore", msg)["error_code"], "E_DEVICE")
        self.assertEqual(set(x.name for x in self.state.iterdir()), {"key"})

    def test_reclaim_preview_when_identical_expired_or_rebooted(self):
        from lib.config_archive import ConfigArchive
        result = self.call("preview", self.call("export"))
        self.assertEqual(result["changed"], 0)
        self.assertEqual([f.name for f in self.state.iterdir()], ["key"])
        self.consent()
        with patch("lib.config_control.time.time", return_value=10**10):
            self.call("export")
        self.assertEqual([f.name for f in self.state.iterdir()], ["key"])
        self.call("preview", self.file)
        self.assertTrue((self.state/"preview").exists())
        self.assertFalse(ConfigArchive(self.root).recover())
        self.assertEqual([f.name for f in self.state.iterdir()], ["key"])

    def test_log_keeps_details_without_secrets(self):
        from lib.config_events import NAME
        msg = self.consent()
        self.assertTrue(self.call("restore", msg)["ok"])
        path = self.c.state/NAME
        entries = path.read_text()
        self.assertEqual(len(entries.splitlines()), 3)
        self.assertIn("MQTT", entries)
        self.assertIn("/etc/sa02m-modbus-mqtt.yaml", entries)
        self.assertIn("требуется перезагрузка", entries)
        self.assertNotIn("a"*64, entries)
        self.assertNotIn(json.loads(msg)["preview_id"], entries)
        self.assertNotIn("change", entries)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        with patch("lib.config_events.MAX_LOG", 64):
            self.assertEqual(self.call("preview", b"bad")["ok"], False)
        self.assertEqual((self.c.state/(NAME+".1")).read_text(), entries)
        self.assertIn("отказ E_", path.read_text())

    def test_log_failure_never_repeats_write(self):
        msg = self.consent()
        with patch("lib.config_events._open", side_effect=OSError), patch("sys.stderr", io.StringIO()):
            self.assertTrue(self.call("restore", msg)["ok"])
        self.assertEqual(self.target.read_text(), "old")
        self.assertEqual(self.call("restore", msg)["error_code"], "E_DEVICE")

    def test_late_change_survives(self):
        msg = self.consent()
        self.target.write_text("new")
        self.assertEqual(self.call("restore", msg)["error_code"], "E_STALE")
        self.assertEqual(self.target.read_text(), "new")

    def test_expired_and_replaced_preview(self):
        msg = self.consent()
        again = self.call("preview", self.file)
        self.assertEqual(self.call("restore", msg)["error_code"], "E_DEVICE")
        with patch("lib.config_control.time.time", return_value=10**10):
            result = self.call("restore", json.dumps(dict(confirm=True, preview_id=again["preview_id"])).encode())
        self.assertEqual(result["error_code"], "E_STALE")
        self.assertEqual(self.target.read_text(), "change")
        self.assertFalse((self.state/"preview").exists())

    def test_refusals_and_short_body(self):
        self.assertEqual(self.call("preview", length=MAX_ARCHIVE_BYTES+1)["error_code"], "E_LIMIT")
        self.assertEqual(self.call("preview", b"test", length=6)["error_code"], "E_REQUEST")
        self.assertFalse((self.state/"preview").exists())
        for op, data in (("export", b"x"), ("restore", b"x"*513), ("restore", b"[1]"), ("recover", b"")):
            self.assertEqual(self.call(op, data)["error_code"], "E_REQUEST")
        self.assertEqual(self.call("export", session="")["error_code"], "E_REQUEST")

    def test_ram_reserve_ignores_swap_and_fails_closed(self):
        path = self.root/"stats"
        for ram in (None, 98303, "bad"):
            if ram is not None:
                path.write_text(f"MemAvailable: {ram} kB\nSwapFree: 9999999 kB\n")
            with self.assertRaises(PackageError) as refusal:
                require_memory(96, path)
            self.assertEqual(refusal.exception.code, "E_MEMORY")
        path.write_text("MemAvailable:   98304 kB")
        require_memory(96, path)

    def test_maintenance_requires_idle_coordinator(self):
        import subprocess
        msg = self.consent()
        self.c.require_secure = True
        with patch("lib.config_control.require_secure_state"), patch("lib.config_control.require_memory"), \
                patch("lib.config_control.subprocess.run", side_effect=subprocess.TimeoutExpired("check", 20)):
            self.assertEqual(self.call("restore", msg)["error_code"], "E_BUSY")
        self.assertEqual(self.target.read_text(), "change")

    def test_maintenance_excludes_parallel_jobs(self):
        with control_lock(self.c.state):
            self.assertEqual(self.call("export")["error_code"], "E_BUSY")
        msg = self.consent()
        for path in ["sa02m-install.lock", "sa02m-port-coordinator/maintenance.lock"]:
            with (self.root/"run"/path).open("ab") as lock:
                fcntl.flock(lock, fcntl.LOCK_EX)
                self.assertEqual(self.call("restore", msg)["error_code"], "E_BUSY")
        transaction.save_transaction(transaction.default_transaction(stage="validating"), self.c.state)
        self.assertEqual(self.call("export")["error_code"], "E_BUSY")
        self.assertEqual(self.target.read_text(), "change")
