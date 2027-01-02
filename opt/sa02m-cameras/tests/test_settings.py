"""Real local Unix HTTP, session files, revision checks and crash recovery on fixtures."""
import fcntl
import hashlib
import http.client
import json
import os
from pathlib import Path
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import configure
import registry
import settings

CAM = {"id": "front", "name": "Двор", "room": "Улица", "host": "192.168.5.10", "path": "/live/1"}
TOKEN = "a" * 64
CSRF = "b" * 64


class CameraSettings(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name)
        self.config = self.root / "conf"
        fixture = dict(CAM)
        fixture["source"] = f'rtsp://{fixture.pop("host")}:554{fixture.pop("path")}'
        configure.stage([fixture], self.config)
        self.auth = self.root / hashlib.sha256(TOKEN.encode()).hexdigest()
        self.auth.write_text(f"{int(time.time()) + 600} operator\n")
        self.auth.with_suffix(".csrf").write_text(CSRF + "\n")
        self.lock = self.root / "update.lock"
        self.registry = registry.Registry(self.config, self.lock)
        self.sock = self.root / "api.sock"
        server = settings.Server(self.sock, self.registry, str(self.root))
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join, 2)
        self.addCleanup(server.shutdown)
        self.restart = self.patched("_restart")
        self.validate = self.patched("_validate")

    def patched(self, name):
        patcher = mock.patch.object(registry, name)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def request(self, status=200, body=None, method=None, path=settings.RESOURCE, **headers):
        outgoing = {"Cookie": "session_token=" + TOKEN, "X-SA02M-CSRF": CSRF,
                    "Content-Type": "application/json", **headers}
        if body is not None and not isinstance(body, bytes):
            body = json.dumps(body).encode()
        connection = http.client.HTTPConnection("localhost", timeout=3)
        connection.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        connection.sock.settimeout(3)
        try:
            connection.sock.connect(str(self.sock))
            connection.request(method or ("PUT" if body is not None else "GET"), path, body, outgoing)
            answer = connection.getresponse()
            result = answer.read()
            self.assertEqual(answer.status, status, result)
            self.assertIn("no-store", answer.headers["Cache-Control"])
            for secret in (TOKEN.encode(), CSRF.encode(), b"rtsp://", b"Basic ", b"Bearer ", b"hlsCDNSecret", b"authInternalUsers"):
                self.assertNotIn(secret, result)
            return json.loads(result)
        finally:
            connection.close()

    def update(self, cameras):
        return {"revision": self.request()["revision"], "cameras": cameras}

    def state(self):
        return {p.name: p.read_bytes() for p in self.config.iterdir()}

    def test_unauthenticated_expired_method_and_csrf(self):
        self.request(401, Cookie="")
        self.request(401, Cookie="session_token=" + "d" * 64)
        self.request(405, method="POST")
        self.request(404, path=settings.RESOURCE + "?guide=1")
        for value in ("", "wrong"):
            error = self.request(200, b"invalid", **{"X-SA02M-CSRF": value})
            self.assertEqual(error["error_code"], "E_CSRF")
        self.auth.write_text("1 operator\n")
        self.request(401)
        self.request(401, b"{}")
        self.restart.assert_not_called()

    def test_no_templates_foreign_hosts_or_extra_settings(self):
        initial = self.state()
        self.request(400, b'{"cameras":[],"cameras":[]}')
        self.request(415, b"{}", **{"Content-Type": "text/plain"})
        self.request(413, b"", **{"Content-Length": str(configure.MAX_BYTES + 1)})
        self.request(400, self.request())  # allowed_hosts is server-controlled
        self.request(400, b"null")
        for host in ("127.0.0.1", "192.168.5.11", "10.1.2.4", "sample@192.168.5.10", "example.net"):
            result = self.request(403, self.update([dict(CAM, host=host)]))
            self.assertEqual(result, {"error": "host_not_allowed"})
        for change in ({"id": "all_others"}, {"path": "/$MTX_QUERY"}, {"path": "/live/1?x"},
                       {"path": "../"}, {"path": "/../root"}, {"path": "/\x00"},
                       {"room": ""}, {"name": "x" * 65}, {"path": "a/b"}, {"user": "x"}):
            self.request(400, self.update([dict(CAM, **change)]))
        self.request(400, self.update([CAM, CAM]))
        self.request(400, self.update([dict(CAM, id="c" + str(i), path="/" + str(i)) for i in range(5)]))
        self.assertEqual(initial, self.state())
        self.validate.assert_not_called()
        self.restart.assert_not_called()

    def test_public_fields_idempotence_stale_write_and_rename_without_restart(self):
        initial = self.request()
        self.assertEqual(initial["cameras"], [CAM])
        self.assertEqual(initial["allowed_hosts"], [CAM["host"]])
        unchanged = self.update([CAM])
        self.assertEqual(self.request(body=unchanged), initial)
        old = self.state()
        changed = self.request(body=self.update([dict(CAM, name="Терраса")]))
        self.assertNotEqual(changed["revision"], initial["revision"])
        self.assertEqual(changed, self.request())
        self.assertEqual(self.request(409, unchanged), {"error": "stale_revision"})
        self.assertEqual([k for k, data in old.items() if data != self.state()[k]], ["catalog.json"])
        self.restart.assert_not_called()

    def test_add_remove_all_and_readd_with_same_credential(self):
        initial = self.state()
        others = [CAM, dict(CAM, id="rear", path="/live/2")]
        self.assertEqual(self.request(body=self.update(others))["cameras"], others)
        self.assertEqual(self.request(body=self.update([]))["cameras"], [])
        empty = self.state()
        config = json.loads(empty[registry.RELAY])
        self.assertEqual(config["paths"], {})
        self.assertEqual(config["authInternalUsers"][0]["permissions"], [])
        self.assertEqual(json.loads(empty[registry.CATALOG]), {"cameras": []})
        self.assertEqual(empty["nginx.inc"], initial["nginx.inc"])
        self.assertEqual(empty["allowed-hosts"], initial["allowed-hosts"])
        self.assertEqual(config["authInternalUsers"][0]["pass"],
                         json.loads(initial[registry.RELAY])["authInternalUsers"][0]["pass"])
        self.assertEqual(self.request(body=self.update([CAM]))["cameras"], [CAM])
        for filename, expected in ((registry.RELAY, 0o600), (registry.CATALOG, 0o640)):
            self.assertEqual(stat.S_IMODE((self.config / filename).stat().st_mode), expected)
        self.assertEqual(self.restart.call_count, 3)
        self.assertEqual(self.validate.call_count, 3)
        self.assertEqual(set(self.state()), set(initial))

    def test_first_read_creates_panel_readable_update_lock_even_with_private_umask(self):
        old = os.umask(0o077)
        try:
            self.assertFalse(self.lock.exists())
            self.request()
            self.assertEqual(stat.S_IMODE(self.lock.stat().st_mode), 0o644)
            self.lock.chmod(0o640)
            self.request()
            self.assertEqual(stat.S_IMODE(self.lock.stat().st_mode), 0o640)
        finally:
            os.umask(old)

    def test_holds_same_lock_as_update_and_reset(self):
        change = self.update([])
        with self.lock.open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            self.assertEqual(self.request(409), {"error": "busy"})
            self.assertEqual(self.request(409, change), {"error": "busy"})
        self.restart.assert_not_called()

    def test_unsafe_host_file_or_inconsistent_catalog_fails_closed(self):
        hosts = self.config / "allowed-hosts"
        hosts.chmod(0o644)
        self.request(503)
        hosts.chmod(0o600)
        hosts.write_text("127.0.0.1\n")
        self.request(503)
        hosts.write_text(CAM["host"] + "\n")
        (self.config / registry.CATALOG).write_text('{"cameras":[]}')
        self.request(503)
        hosts.unlink()
        hosts.symlink_to(self.auth)
        self.request(503)

    def test_config_validation_failure_never_restarts_or_publishes(self):
        initial = self.state()
        self.validate.side_effect = subprocess.CalledProcessError(1, "mediamtx")
        self.assertEqual(self.request(503, self.update([])), {"error": "apply_failed"})
        self.assertEqual(initial, self.state())
        self.restart.assert_not_called()

    def test_final_sync_failure_keeps_the_committed_pair_and_does_not_restart_again(self):
        body = self.update([])
        sync = self.registry._sync
        def fail_after_unlink():
            if not (self.config / registry.PENDING).exists():
                raise OSError("directory sync failed after commit")
            sync()
        with mock.patch.object(self.registry, "_sync", side_effect=fail_after_unlink):
            self.assertEqual(self.request(503, body), {"error": "commit_uncertain"})
        self.assertEqual(self.request()["cameras"], [])
        self.assertEqual(json.loads((self.config / registry.RELAY).read_text())["paths"], {})
        self.restart.assert_called_once_with()

    def test_restart_failure_rolls_back_both_files(self):
        initial = self.state()
        self.restart.side_effect = [OSError("refused"), None]
        self.assertEqual(self.request(503, self.update([])), {"error": "apply_failed"})
        self.assertEqual(initial, self.state())
        self.assertEqual(self.restart.call_count, 2)

    def test_failed_rollback_is_gated_until_recovery(self):
        old = self.state()
        self.restart.side_effect = [OSError("refused"), OSError("unavailable"), None]
        self.assertEqual(self.request(503, self.update([])), {"error": "rollback_failed"})
        self.assertEqual(stat.S_IMODE((self.config / registry.PENDING).stat().st_mode), 0o600)
        self.registry.recover()
        self.assertEqual(self.state(), old)
        self.assertEqual(self.request()["cameras"], [CAM])

    def test_power_loss_between_renames_restores_previous_state(self):
        old = self.state()
        pending = {k: old[k].decode() for k in (registry.RELAY, registry.CATALOG)}
        self.registry._replace(registry.PENDING, json.dumps(pending).encode())
        (self.config / registry.RELAY).write_text("{}")
        (self.config / registry.TEMP).write_text("unfinished")
        self.registry.recover()
        self.assertEqual(self.state(), old)
        self.restart.assert_called_once_with()


if __name__ == "__main__":
    unittest.main()
