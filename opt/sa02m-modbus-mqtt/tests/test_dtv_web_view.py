"""Authenticated local DTV-only read: sandboxed Linux sockets and actual CGI."""
from pathlib import Path
import hashlib
import json
import os
import pwd
import socket
import subprocess
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

import bridge_dtv_web_view as web

VALUE = {"ok": True, "serial": 235586384, "port": "/dev/COM4", "address": 3,
         "age_ms": 100, "expected_serial": 235586384, "password": "do-not-export",
         "device_id": "no-device-id-export"}
ROOT = Path(__file__).resolve().parents[3]
CGI = ROOT / "www/network_config/cgi-bin/dtv-local-serial.cgi"


class Redaction(unittest.TestCase):
    def test_only_exact_fresh_allowlist_is_visible(self):
        item = web.public(VALUE)
        self.assertEqual(set(item), {"ok", "port", "address", "serial", "age_ms"})
        result = web.panel(VALUE)
        self.assertIn("235586384 (0x0E0AC350)", result)
        self.assertIn('data-valid-ms="128900" hidden', result)
        for missing in ("password", "do-not-export", "device_id", "no-device-id-export"):
            self.assertNotIn(missing, result)
        for changed in ({"age_ms": 129000}, {"age_ms": -1}, {"age_ms": True},
                        {"ok": False}, {"serial": True}, {"serial": 0xffffffff},
                        {"port": "<svg>"}, {"address": 0}):
            with self.subTest(changed=changed):
                self.assertNotIn("235586384", web.panel({**VALUE, **changed}))
                self.assertNotIn("dtv-local-receipt", web.panel({**VALUE, **changed}))

    def test_get_uses_no_payload_and_rejects_nonroot_producer(self):
        conn = Mock()
        conn.getsockopt.return_value = __import__("struct").pack("3i", 1, 1200, 1200)
        conn.__enter__ = Mock(return_value=conn)
        conn.__exit__ = Mock(return_value=False)
        with patch.object(web.socket, "socket", return_value=conn):
            self.assertEqual(web.read_receipt(), {"ok": False})
        conn.send.assert_not_called()
        conn.sendall.assert_not_called()
        conn.recv.assert_not_called()


@unittest.skipUnless(os.geteuid() == 0 and os.environ.get("DTV_WEB_CGI") == "1",
                     "opt in only inside disposable Linux sandbox with /run tmpfs")
class Cgi(unittest.TestCase):
    def setUp(self):
        self.www = pwd.getpwnam("www-data")
        self.base = tempfile.TemporaryDirectory()
        self.addCleanup(self.base.cleanup)
        home = Path(self.base.name)
        home.chmod(0o755)
        self.flag = home / "enabled"
        self.runtime = web.SOCKET.parent.parent
        self.runtime.mkdir(mode=0o755, exist_ok=True)
        self.sessions = home / "sessions"
        self.sessions.mkdir(mode=0o2750)
        os.chown(self.sessions, 0, self.www.pw_gid)
        self.token = "a" * 64
        self.session = self.sessions / hashlib.sha256(self.token.encode()).hexdigest()
        self.expiry(time.time() + 1800)
        self.report = Mock(return_value=VALUE)
        self.listener = None
        self.addCleanup(self.close_listener)

    def close_listener(self):
        if self.listener is not None:
            self.listener.close()
            web.SOCKET.unlink(missing_ok=True)

    def expiry(self, value):
        self.session.write_text(f"{int(value)} audit-fixture\n")
        os.chown(self.session, 0, self.www.pw_gid)
        self.session.chmod(0o640)

    def start(self):
        self.flag.touch(mode=0o600)
        self.listener = web.serve_if_enabled(self.report, flag=self.flag)
        self.assertIsNotNone(self.listener)

    def request(self, token=True, **env):
        args = {"REQUEST_METHOD": "GET", "SA02M_SESSION_DIR": str(self.sessions)}
        if token:
            args["HTTP_COOKIE"] = "session_token=" + self.token
        r = subprocess.run([str(CGI)], check=True, capture_output=True, timeout=4,
                           user=self.www.pw_uid, group=self.www.pw_gid, extra_groups=[],
                           env={**os.environ, **args, **env})
        return r.stdout.decode("utf-8")

    def test_default_off_then_authenticated_read_only_and_missing_or_stale(self):
        self.assertIsNone(web.serve_if_enabled(self.report, flag=self.flag))
        self.assertIn("Нет свежего подтверждения", self.request())
        self.report.assert_not_called()
        self.start()
        success = self.request()
        self.assertIn("Cache-Control: no-store", success)
        self.assertIn("frame-ancestors 'none'", success)
        self.assertIn("235586384", success)
        self.assertNotIn("do-not-export", success)
        self.report.assert_called_once_with()
        self.report.return_value = {"ok": False, "error": "stale", "serial": 235586384}
        self.assertNotIn("235586384", self.request())
        self.report.return_value = VALUE
        self.flag.unlink()
        self.assertNotIn("235586384", self.request())
        self.assertEqual(self.report.call_count, 2)

    def test_session_and_method_denials_never_reach_producer(self):
        self.start()
        self.assertIn("401 Unauthorized", self.request(token=False))
        self.assertIn("401 Unauthorized", self.request(HTTP_COOKIE="session_token=" + "b" * 64))
        self.assertIn("405 Method Not Allowed", self.request(REQUEST_METHOD="POST"))
        self.assertIn("405 Method Not Allowed", self.request(REQUEST_METHOD="HEAD"))
        for bad in ({"QUERY_STRING": "device=other"}, {"CONTENT_LENGTH": "1"},
                    {"PATH_INFO": "/other"}, {"HTTP_TRANSFER_ENCODING": "chunked"}):
            self.assertIn("400 Bad Request", self.request(**bad))
        self.expiry(time.time() - 10)
        self.assertIn("401 Unauthorized", self.request())
        self.report.assert_not_called()

    def test_socket_permission_drift_does_not_allow_another_uid(self):
        self.start()
        web.SOCKET.parent.chmod(0o755)
        web.SOCKET.chmod(0o777)
        code = ("import socket; s=socket.socket(socket.AF_UNIX); s.settimeout(1);"
                f"s.connect({str(web.SOCKET)!r}); assert s.recv(256)==b''")
        subprocess.run(["/usr/bin/python3", "-c", code], check=True, timeout=4,
                       user=65534, group=65534, extra_groups=[])
        self.report.assert_not_called()

    def test_insecure_marker_and_symlink_are_not_enabled(self):
        other = self.flag.with_suffix(".other")
        other.touch(mode=0o600)
        self.flag.symlink_to(other)
        self.assertFalse(web.enabled(self.flag))
        self.flag.unlink()
        self.flag.write_text("invalid")
        self.flag.chmod(0o600)
        self.assertFalse(web.enabled(self.flag))
        self.flag.write_text("")
        self.flag.chmod(0o666)
        self.assertFalse(web.enabled(self.flag))
