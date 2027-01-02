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
import discover
import registry
import settings

CAM = {"id": "front", "name": "Двор", "room": "Улица", "host": "192.168.5.10", "path": "/live/1"}
TOKEN = "a" * 64
CSRF = "b" * 64
NEW = dict(CAM, host="192.168.50.40", path="/sub")
FOUND = {
    "host": NEW["host"], "name": "Test Camera", "recommended": "/sub", "error": None,
    "profiles": [{"path": "/sub", "codec": "H264", "supported": True},
                 {"path": "/main", "codec": "H265", "supported": False}],
}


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
        self.server = server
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

    def detect(self, status=200, body=None, **headers):
        if body is None:
            body = {"host": NEW["host"]}
        return self.request(status, body, method="POST", path=settings.DISCOVER, **headers)

    def test_discovery_requires_csrf_and_one_nonlocal_private_address(self):
        with mock.patch.object(settings, "_probe") as probe:
            for method in ("GET", "PUT", "DELETE"):
                self.request(405, method=method, path=settings.DISCOVER)
            self.detect(401, Cookie="")
            self.assertEqual(self.detect(**{"X-SA02M-CSRF": ""})["error_code"], "E_CSRF")
            for host in ("127.0.0.1", "169.254.0.1", "8.8.8.8", "192.168.0.255", "192.168.0.0",
                         "10.0.0.2:80", "rtsp://192.168.50.20/live", "192.168.1.1/24", "localhost",
                         "fe80::1", "10.0.0.2\n", ["10.1.1.1"], None):
                self.assertEqual(self.detect(400, {"host": host}), {"error": "invalid_host"})
            for body in ({"host": NEW["host"], "path": "/custom"}, {}, [NEW["host"]]):
                self.detect(400, body)
            with mock.patch.object(discover, "_local", return_value=True):
                self.detect(400)
            probe.assert_not_called()

    def test_worker_socket_only_receives_address_and_has_a_reply_limit(self):
        endpoint = str(self.root / "probe.sock")
        received = []
        with socket.socket(socket.AF_UNIX) as listener, mock.patch.object(settings, "PROBE_SOCKET", endpoint):
            listener.bind(endpoint)
            listener.listen()
            listener.settimeout(3)
            def respond():
                for reply in (json.dumps(FOUND).encode(), b"a" * (configure.MAX_BYTES + 1)):
                    with listener.accept()[0] as client:
                        with client.makefile("rb") as stream:
                            received.append(stream.read())
                            client.sendall(reply)
            thread = threading.Thread(target=respond, daemon=True)
            thread.start()
            self.assertEqual(self.detect(), FOUND)
            with self.assertRaises(ValueError):
                settings._probe(NEW["host"])
            thread.join(4)
        self.assertEqual(received, [NEW["host"].encode()] * 2)

    def test_probe_uses_unprivileged_socket_activation(self):
        units = settings.HERE.parents[1] / "etc/systemd"
        worker = (units / "sa02m-camera-probe@.service").read_text().splitlines()
        sock = (units / "sa02m-camera-probe.socket").read_text().splitlines()
        for line in ("DynamicUser=yes", "CapabilityBoundingSet=", "StandardInput=socket",
                     "StandardOutput=inherit", "RuntimeMaxSec=10", "NoNewPrivileges=yes"):
            self.assertIn(line, worker)
        for line in ("Accept=yes", "SocketMode=0600", "SocketUser=root", "ListenStream=" + settings.PROBE_SOCKET):
            self.assertIn(line, sock)
        self.assertIn("Requires=sa02m-camera-probe.socket", (units / "sa02m-camera-settings.service").read_text())

    def test_explicit_empty_install_new_source_survives_restart_and_recovery(self):
        self.config = self.root / "empty"
        subprocess.run([sys.executable, "-IB", str(settings.HERE / "configure.py"), "--empty", str(self.config)],
                       check=True, timeout=5)
        self.registry.directory = self.config
        self.assertEqual(self.request()["allowed_hosts"], [])
        self.assertEqual(self.request()["cameras"], [])
        with mock.patch.object(settings, "_probe", return_value=FOUND):
            self.detect()
        result = self.request(body=self.update([NEW]))
        self.assertEqual(result["allowed_hosts"], [NEW["host"]])
        self.assertEqual((self.config / "allowed-hosts").read_bytes(), b"")
        fresh = registry.Registry(self.config, self.lock)
        self.assertEqual(fresh.request(), result)
        pending = {key: (self.config / key).read_text() for key in (registry.RELAY, registry.CATALOG)}
        fresh._replace(registry.PENDING, json.dumps(pending).encode())
        (self.config / registry.RELAY).write_text("{}")
        fresh.recover()
        self.assertEqual(fresh.request(), result)
        self.server.discoveries = settings.Discoveries()
        self.request(body=self.update([dict(NEW, name="North")]))
        self.request(403, self.update([dict(NEW, path="/unknown")]))
        self.request(body=self.update([]))
        self.assertEqual(self.request()["allowed_hosts"], [])
        self.request(403, self.update([NEW]))

    def test_discovery_tied_to_session_host_and_supported_path(self):
        before = self.state()
        other = "c" * 64
        auth = self.root / hashlib.sha256(other.encode()).hexdigest()
        auth.write_bytes(self.auth.read_bytes())
        auth.with_suffix(".csrf").write_text(CSRF)
        with mock.patch.object(settings, "_probe", return_value=FOUND):
            self.detect()
        self.request(403, self.update([NEW]), Cookie="session_token=" + other)
        self.request(403, self.update([dict(NEW, host="192.168.50.41")]))
        self.request(403, self.update([dict(NEW, path="/main")]))
        self.request(403, self.update([dict(NEW, path="/extra")]))
        with mock.patch.object(discover, "_local", return_value=True):
            self.request(403, self.update([NEW]))
        self.assertEqual(before, self.state())
        stale = self.update([NEW])
        self.request(body=self.update([dict(CAM, name="North")]))
        self.assertEqual(self.request(409, stale), {"error": "stale_revision"})
        self.request(body=self.update([NEW]))
        self.assertEqual(self.request()["allowed_hosts"], sorted([CAM["host"], NEW["host"]]))
        self.request(body=self.update([]))
        self.request(403, self.update([NEW]))  # deletion revokes the earlier probe

    def test_discovery_ttl_and_rate_limit(self):
        with mock.patch.object(settings, "_probe", return_value=FOUND) as probe, \
                mock.patch.object(settings, "monotonic", return_value=0) as now:
            self.detect()
            self.assertEqual(self.detect(429), {"error": "rate_limited"})
            for i in range(1, 12):
                now.return_value = i * 2
                self.detect()
            now.return_value = 40
            self.detect(429)
            self.assertEqual(probe.call_count, 12)
            now.return_value = 60
            self.detect()
            now.return_value = 360
            self.request(403, self.update([NEW]))
            self.assertFalse(self.server.discoveries.entries)

    def test_recheck_failure_revokes_old_grant(self):
        with mock.patch.object(settings, "_probe", return_value=FOUND) as probe, \
                mock.patch.object(settings, "monotonic", return_value=0) as now:
            self.detect()
            now.return_value = 3
            probe.side_effect = TimeoutError()
            self.assertEqual(self.detect(504), {"error": "timeout"})
            self.request(403, self.update([NEW]))
            now.return_value = 6
            probe.side_effect = None
            probe.return_value = dict(FOUND, host="192.168.1.1")
            self.detect(503)
            now.return_value = 9
            probe.return_value = dict(FOUND, profiles=[dict(FOUND["profiles"][0], path="/other?user=x")])
            self.detect(503)
            self.request(403, self.update([NEW]))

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

    def check_profile(self, path, now=0, recommend=True):
        result = dict(FOUND, host=CAM["host"], recommended=path if recommend else "",
                      profiles=[dict(FOUND["profiles"][0], path=path)])
        with mock.patch.object(settings, "_probe", return_value=result), mock.patch.object(
                settings, "monotonic", return_value=time.monotonic() + now):
            self.detect(body={"host": CAM["host"]})

    def test_known_address_never_silently_authorizes_a_new_profile(self):
        main = dict(CAM, path="/live/0")
        self.request(403, self.update([main]))
        self.check_profile(main["path"], recommend=False)
        self.request(403, self.update([dict(main, path="/other")]))
        self.assertEqual(self.request(body=self.update([main]))["cameras"], [main])
        self.request(403, self.update([CAM]))

    def test_add_remove_all_and_readd_with_same_credential(self):
        initial = self.state()
        others = [CAM, dict(CAM, id="rear", path="/live/2")]
        self.check_profile("/live/2")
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
        self.request(403, self.update([CAM]))
        self.check_profile("/live/1", now=3)
        self.assertEqual(self.request(body=self.update([CAM]))["cameras"], [CAM])
        for filename, expected in ((registry.RELAY, 0o600), (registry.CATALOG, 0o640)):
            self.assertEqual(stat.S_IMODE((self.config / filename).stat().st_mode), expected)
        self.assertEqual(self.restart.call_count, 3)
        self.assertEqual(self.validate.call_count, 3)
        self.assertEqual(set(self.state()), set(initial))

    def test_auth_socket_checks_expiry_and_revocation_without_registry_access(self):
        sock = self.root / "s.sock"
        with settings.Server(sock, None, str(self.root), settings.SessionCheck) as auth:
            thread = threading.Thread(target=auth.serve_forever, args=(0.01,), daemon=True)
            thread.start()
            def check(path="/_camera_session", token=TOKEN):
                with socket.socket(socket.AF_UNIX) as client:
                    client.settimeout(2)
                    client.connect(str(sock))
                    client.sendall(f"GET {path} HTTP/1.0\r\nCookie: session_token={token}\r\n\r\n".encode())
                    return int(client.recv(512).split()[1])
            try:
                self.assertEqual(check(), 204)
                self.assertEqual(check(token=""), 401)
                self.assertEqual(check(settings.RESOURCE), 401)
                self.auth.write_text("1 expired")
                self.assertEqual(check(), 401)
                self.auth.unlink()
                self.assertEqual(check(), 401)
            finally:
                auth.shutdown()
                thread.join(2)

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
