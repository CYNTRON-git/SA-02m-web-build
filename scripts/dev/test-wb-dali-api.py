#!/usr/bin/env python3
"""Offline WB-DALI API contract tests. Run with python3.12 -IB."""

import contextlib
import importlib.util
import json
import os
import secrets
from pathlib import Path
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
from unittest import mock
from urllib.parse import urlencode


ROOT = Path(__file__).resolve().parents[2]
CGI = ROOT / "www/network_config/cgi-bin/wb_dali.cgi"
SERVER = ROOT / "opt/sa02m-wb-ui/wb_server.py"
SOCKET_PATH = "/run/sa02m-wb-ui/control.sock"
DEVICE = "WB.3_C-146"
JOB = "a123456789abcdef0123456789abcdef"
GET = {"method": "GET", "device": DEVICE}
READ = dict(GET, method="POST", op="read", bus="1", short="0", request=JOB)
SET = dict(READ, op="set", level="147")
ARM = {"boot_id": "f8e116b1-5539-44f5-98a7-d31ce93ff18f", "serial": 486846,
       "port": "/dev/COM1", "wb_disconnected": True, "da3_single": True}
ENTRY = {"id": DEVICE, "type": "template", "template": "wb-dali", "transport": "rtu",
         "port": "/dev/COM1", "address": 146, "baudrate": 9600, "stopbits": 2,
         "wb_serial": 486846}


def error(code):
    return {"ok": False, "error": code}


def form(payload):
    return urlencode({key: value for key, value in payload.items() if key != "method"})


AUTH_STUB = """
web_session_check_cookie() { [[ "${HTTP_COOKIE:-}" == "session_token=${TEST_SESSION:?}" ]]; }
web_csrf_validate() { [[ "${HTTP_X_CSRF_TOKEN:-}" == "${TEST_CSRF:?}" ]]; }
web_csrf_error_body() { printf '%s\n' '{"ok":false,"error":"csrf","error_code":"E_CSRF"}'; }
"""

PYTHON_STUB = """
python3() {
    [[ "$#" == 2 && "$1" == -IB && "$2" == - ]] || return 1
    "$TEST_PYTHON" -IB -c "$TEST_SOCKET_ADAPTER"
}
"""

SOCKET_ADAPTER = """
import os, socket, sys
class Peer(socket.socket):
    def __init__(self, family, kind):
        assert family == socket.AF_UNIX and kind == socket.SOCK_STREAM
        super().__init__(family, kind, fileno=os.dup(int(os.environ["TEST_FD"])))
    def connect(self, path):
        assert path == os.environ["TEST_SOCKET"]
        with open("connects", "a") as log:
            log.write("1")
socket.socket = Peer
exec(compile(sys.stdin.buffer.read(), "<cgi>", "exec"), {"__name__": "__main__"})
"""


class CgiFixture:
    def prepare_cgi(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        self.root = Path(scratch.name)
        self.session = secrets.token_hex(16)
        self.csrf = secrets.token_hex(16)
        self.script = self.root / CGI.name
        self.socket_path = str(self.root / "control.sock")
        source = CGI.read_text()
        self.assertIn(SOCKET_PATH, source)
        self.script.write_text(source.replace(SOCKET_PATH, self.socket_path))
        (self.root / "lib_web_auth.sh").write_text(AUTH_STUB)
        (self.root / "bash-env").write_text(PYTHON_STUB)

    def call(self, method="GET", query="", body=b"", reply=b'{"ok":false,"error":"busy"}\n',
             expected_wire=None, **overrides):
        marker = self.root / "connects"
        marker.unlink(missing_ok=True)
        local, remote = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        with local, remote:
            env = {"PATH": "/usr/bin:/bin", "BASH_ENV": str(self.root / "bash-env"),
                   "TEST_PYTHON": sys.executable, "TEST_SOCKET_ADAPTER": SOCKET_ADAPTER,
                   "TEST_FD": str(remote.fileno()), "TEST_SOCKET": self.socket_path,
                   "REQUEST_METHOD": method, "QUERY_STRING": query, "CONTENT_LENGTH": str(len(body)),
                   "TEST_SESSION": self.session, "TEST_CSRF": self.csrf,
                   "CONTENT_TYPE": "application/x-www-form-urlencoded", "HTTP_X_CSRF_TOKEN": self.csrf,
                   "HTTP_COOKIE": f"session_token={self.session}", **overrides}
            local.sendall(reply)
            local.shutdown(socket.SHUT_WR)
            completed = subprocess.run(["/bin/bash", str(self.script)], cwd=self.root, env=env,
                                       input=body, capture_output=True, timeout=7,
                                       pass_fds=(remote.fileno(),))
            remote.close()
            local.settimeout(1)
            # Linux may report ECONNRESET after the peer rejects an oversized
            # response. Keep the request received before that terminal error.
            wire = b""
            while len(wire) < 1025:
                try:
                    chunk = local.recv(1025 - len(wire))
                except ConnectionResetError:
                    break
                if not chunk:
                    break
                wire += chunk
        self.assertEqual(completed.returncode, 0, completed.stderr)
        self.assertEqual(completed.stderr, b"")
        headers, separator, response = completed.stdout.replace(b"\r\n", b"\n").partition(b"\n\n")
        self.assertTrue(separator)
        self.assertIn(b"application/json", headers.lower())
        if expected_wire is None:
            self.assertFalse(marker.exists(), "validation made an IPC connection")
            self.assertEqual(wire, b"")
        else:
            self.assertEqual(marker.read_text(), "1")
            self.assertLessEqual(len(wire), 1024)
            self.assertTrue(wire.endswith(b"\n"))
            self.assertEqual(wire.count(b"\n"), 1)
            self.assertEqual(json.loads(wire.decode("ascii")), expected_wire)
        return json.loads(response)

    def cgi_reply(self, payload, reply):
        method = payload["method"]
        encoded = form(payload)
        return self.call(method, query=encoded if method == "GET" else "",
                         body=encoded.encode() if method == "POST" else b"",
                         reply=json.dumps(reply).encode("ascii") + b"\n", expected_wire=payload)


class CgiTests(CgiFixture, unittest.TestCase):
    def setUp(self):
        self.prepare_cgi()

    def test_valid_frames(self):
        for payload in (GET, dict(GET, job=JOB), READ, SET, dict(READ, bus="3", short="none"),
                        dict(SET, short="1", level="254"), dict(SET, level="0"),
                        dict(GET, device="A" * 64)):
            with self.subTest(payload=payload):
                encoded = form(payload)
                method = payload["method"]
                actual = self.call(method, query=encoded if method == "GET" else "",
                                   body=encoded.encode() if method == "POST" else b"",
                                   expected_wire=payload)
                self.assertEqual(actual, error("busy"))

    def test_auth_and_csrf(self):
        for method in ("GET", "POST"):
            self.assertEqual(self.call(method, HTTP_COOKIE=""), error("unauthorized"))
            self.assertEqual(self.call(method, HTTP_COOKIE=f"session_token={self.csrf}"),
                             error("unauthorized"))
        self.assertEqual(self.call("POST", body=form(SET).encode(), HTTP_X_CSRF_TOKEN=""),
                         error("csrf"))
        self.assertEqual(self.call("POST", body=form(SET).encode(), HTTP_X_CSRF_TOKEN=self.session),
                         error("csrf"))
        self.assertEqual(self.call(query=form(GET), HTTP_X_CSRF_TOKEN="", expected_wire=GET),
                         error("busy"))

    def test_invalid_forms_never_connect(self):
        for query in ("", "device=", "device=A&device=B", "device=A&job=0", "device=%ZZ",
                      "device=%00A", "device=A&op=set", "device=" + "X" * 65):
            with self.subTest(query=query):
                self.assertEqual(self.call(query=query), error("bad_request"))
        for payload in (dict(READ, request=JOB.upper()), dict(READ, bus="2"), dict(READ, short="none"),
                        dict(READ, bus="3"), dict(READ, level="0"), dict(SET, level="255"),
                        dict(SET, level="-1"), dict(SET, level=""), dict(READ, op="raw")):
            with self.subTest(payload=payload):
                self.assertEqual(self.call("POST", body=form(payload).encode()), error("bad_request"))
        body = form(SET).encode()
        for overrides in ({"CONTENT_LENGTH": "1025"}, {"CONTENT_LENGTH": str(len(body) + 1)},
                          {"CONTENT_TYPE": "application/json"}, {"query": "device=A"}):
            self.assertEqual(self.call("POST", body=body, **overrides), error("bad_request"))
        self.assertEqual(self.call("POST", body=body + b"&bus=1"), error("bad_request"))
        self.assertEqual(self.call("PUT"), error("bad_request"))

    def test_incomplete_or_invalid_reply(self):
        for reply in (b"", b"{}", b"invalid\n", b" " * 4096 + b'{"ok":true}\n'):
            with self.subTest(length=len(reply)):
                self.assertEqual(self.call(query=form(GET), expected_wire=GET, reply=reply),
                                 error("unavailable"))
                self.assertEqual(self.call("POST", body=form(SET).encode(), expected_wire=SET,
                                           reply=reply), error("uncertain"))

    def test_post_requires_a_complete_matching_job(self):
        foreign_job = {"ok": True, "device": DEVICE, "job": "b" * 32,
                       "op": "set", "bus": 1, "short": 0, "state": "running"}
        for reply in ({"ok": True}, foreign_job):
            with self.subTest(reply=reply):
                self.assertEqual(self.cgi_reply(SET, reply), error("uncertain"))


class Transport:
    def __init__(self):
        self.sessions = []
        self.commands = []
        self.writes = []
        self.checks = []
        self.on_command = lambda: None
        self.on_release = lambda: None
        self.observed = 147
        self.released = True

    @contextlib.contextmanager
    def port_session(self, *, mode, bus, short, target, budget, receipt):
        self.sessions.append((mode, bus, short, target, budget, receipt))
        self.released = False
        try:
            yield self
        finally:
            self.on_release()
            self.released = True

    def check(self):
        allowed = self.authorize()
        self.checks.append(allowed)
        if allowed is not True:
            raise RuntimeError("private simulator diagnostic")

    def read_gear(self, io, bus, short, *, single_unaddressed):
        self.commands.append(("read", bus, short, single_unaddressed, io is self))
        io.check()
        self.on_command()
        io.check()
        return {"ok": True, "level": 70, "minimum": 3, "maximum": 230, "private": "diagnostic"}

    def set_gear(self, io, bus, short, target, *, single_unaddressed):
        self.commands.append(("set", bus, short, single_unaddressed, io is self))
        for index in range(2):
            io.check()
            self.writes.append(target)
            if index == 0:
                self.on_command()
        return {"ok": True, "level": target, "minimum": 3, "maximum": 230,
                "observed": self.observed, "private": "diagnostic"}


class ServiceTests(CgiFixture, unittest.TestCase):
    def setUp(self):
        scratch = tempfile.TemporaryDirectory()
        self.addCleanup(scratch.cleanup)
        root = Path(scratch.name)
        self.transport = Transport()
        spec = importlib.util.spec_from_file_location("wb_server_test", SERVER)
        self.server = importlib.util.module_from_spec(spec)
        self.stack = contextlib.ExitStack()
        self.addCleanup(self.stack.close)
        self.stack.enter_context(mock.patch.dict(sys.modules, {
            "com1": types.SimpleNamespace(port_session=self.transport.port_session),
            "dali": types.SimpleNamespace(read_gear=self.transport.read_gear,
                                          set_gear=self.transport.set_gear),
        }))
        spec.loader.exec_module(self.server)
        self.server.CONFIG = root / "config.yaml"
        self.server.RUNTIME = root / "run"
        self.server.BOOT_ID = root / "boot_id"
        self.server.ROOT_UID = os.getuid()
        self.server.RUNTIME.mkdir(mode=0o750)
        self.server.BOOT_ID.write_text(ARM["boot_id"] + "\n")
        self.arm = self.server.RUNTIME / "armed.json"
        self.server.initialize_journal()
        self.config(ENTRY)
        self.stop = threading.Event()
        get_work = self.server.WORK.get

        def next_work():
            item = get_work()
            if item is None:
                raise SystemExit
            return item

        self.stack.enter_context(mock.patch.object(self.server.WORK, "get", next_work))
        self.addCleanup(self.stop_worker)

    def stop_worker(self):
        self.stop.set()
        worker = self.server._worker
        if worker is not None:
            self.server.WORK.put(None, timeout=2)
            worker.join(2)
            self.assertFalse(worker.is_alive())

    def config(self, *devices):
        import yaml
        self.server.CONFIG.write_text(yaml.safe_dump({"devices": list(devices)}))

    def arm_card(self, **changes):
        document = dict(ARM, expires=int(time.time()) + 600)
        document.update(changes)
        self.arm.write_text(json.dumps(document))
        self.arm.chmod(0o600)

    def handle(self, payload):
        return self.server.handle(dict(payload))

    def terminal(self, token=JOB):
        deadline = time.monotonic() + 2
        while time.monotonic() < deadline:
            result = self.handle(dict(GET, job=token))
            if result.get("state") != "running":
                return result
            time.sleep(0.005)
        self.fail("worker did not finish")

    def test_binding_and_duplicate_devices(self):
        self.arm_card()
        for key, wrong in (("wb_dali_gears", True), ("enabled", False), ("enabled", 1), ("type", "mr02m"), ("template", "wb-other"), ("transport", "tcp"),
                           ("port", "/dev/COM2"), ("address", 145), ("baudrate", 19200),
                           ("stopbits", 1), ("wb_serial", "486846"), ("wb_serial", 123)):
            with self.subTest(field=key):
                self.config(dict(ENTRY, **{key: wrong}))
                self.assertEqual(self.handle(SET), error("not_bound"))
        for other in (dict(ENTRY, wb_serial=1, address=2), dict(ENTRY, id="alias", address=2),
                      dict(ENTRY, id="alias", wb_serial=123)):
            with self.subTest(other=other):
                self.config(ENTRY, other)
                self.assertEqual(self.handle(SET), error("not_bound"))
        self.config({key: value for key, value in ENTRY.items() if key != "transport"})
        self.assertTrue(self.handle(GET)["enabled"])
        self.assertEqual(self.handle(dict(SET, device="different")), error("not_bound"))
        self.assertEqual(self.transport.sessions, [])

    def test_rtu_address_conflict_on_implicit_com1(self):
        self.arm_card()
        other = dict(ENTRY, id="second-rtu", wb_serial=123)
        del other["port"]
        for explicit_transport in (True, False):
            if not explicit_transport:
                del other["transport"]
            for port in (None, "/dev/./COM1", "/dev/ttyAlias"):
                with self.subTest(explicit_transport=explicit_transport, port=port):
                    self.config(ENTRY, other if port is None else dict(other, port=port))
                    for payload in (GET, READ, SET):
                        self.assertEqual(self.handle(payload), error("not_bound"))
                    self.assertEqual(self.transport.sessions, [])
        for port in ("/dev/COM2", "/dev/./COM2", "/dev/COM3", "/dev/COM4", "/dev/COM5"):
            with self.subTest(port=port):
                self.config(ENTRY, dict(other, port=port))
                self.assertTrue(self.handle(GET)["enabled"])

    def test_cgi_accepts_complete_service_responses(self):
        self.prepare_cgi()
        for armed in (False, True):
            if armed:
                self.arm_card()
            status = self.handle(GET)
            self.assertIs(status["enabled"], armed)
            self.assertEqual(self.cgi_reply(GET, status), status)
        for payload, state in ((dict(READ, bus="3", short="none"), "done"),
                               (dict(SET, request="b" * 32), "done"),
                               (dict(SET, request="c" * 32), "failed")):
            with self.subTest(op=payload["op"], state=state):
                if state == "failed":
                    self.transport.observed = 146
                submitted = self.handle(payload)
                self.assertEqual(submitted["state"], "running")
                self.assertEqual(self.cgi_reply(payload, submitted), submitted)
                job_query = dict(GET, job=payload["request"])
                final = self.terminal(payload["request"])
                self.assertEqual(final["state"], state)
                self.assertEqual(self.cgi_reply(job_query, final), final)

    def test_arm_validation(self):
        expected = {"ok": True, "device": DEVICE, "enabled": False, "reason": "disabled",
                    "gears": [{"bus": 1, "short": 0}, {"bus": 1, "short": 1}], "busy": False}
        self.assertEqual(self.handle(GET), expected)
        self.assertEqual(self.handle(SET), error("disabled"))
        for changes in ({"wb_disconnected": 1}, {"da3_single": 0}, {"boot_id": "old"},
                        {"wb_disconnected": False}, {"serial": "486846"}, {"extra": 0},
                        {"expires": True}, {"port": "/dev/COM2"}, {"expires": int(time.time()) + 43260}):
            with self.subTest(changes=changes):
                self.arm_card(**changes)
                self.assertEqual(self.handle(READ), error("disabled"))
        self.arm_card(expires=int(time.time()) - 1)
        self.assertEqual(self.handle(SET), error("expired"))
        self.arm_card(da3_single=False)
        status = self.handle(GET)
        self.assertTrue(status["enabled"])
        self.assertEqual(status["gears"], expected["gears"])
        self.assertEqual(self.handle(dict(SET, bus="3", short="none")), error("disabled"))
        self.arm.chmod(0o640)
        self.assertEqual(self.handle(SET), error("disabled"))
        self.arm_card()
        with mock.patch.object(self.server, "ROOT_UID", os.getuid() + 1):
            self.assertEqual(self.handle(SET), error("disabled"))
        target = self.arm.with_suffix(".fixture")
        self.arm.rename(target)
        self.arm.symlink_to(target)
        self.assertEqual(self.handle(SET), error("disabled"))
        self.assertEqual(self.transport.sessions, [])

    def test_done_after_port_release_busy_and_replay(self):
        self.arm_card()
        at_release = threading.Event()

        def hold_port():
            at_release.set()
            if not self.stop.wait(2):
                raise RuntimeError("release timeout")

        self.transport.on_release = hold_port
        header = {"ok": True, "device": DEVICE, "job": JOB, "op": "set", "bus": 1, "short": 0}
        self.assertEqual(self.handle(SET), dict(header, state="running"))
        self.assertTrue(at_release.wait(1))
        self.assertFalse(self.transport.released)
        self.assertEqual(self.handle(dict(GET, job=JOB)), dict(header, state="running"))
        self.assertTrue(self.handle(GET)["busy"])
        self.assertEqual(self.handle(dict(SET, request="b" * 32)), error("busy"))
        self.stop.set()
        self.assertEqual(self.terminal(), dict(header, state="done", result={
            "minimum": 3, "maximum": 230, "level": 147, "target": 147, "observed": 147}))
        self.assertTrue(self.transport.released)
        self.assertFalse(self.handle(GET)["busy"])
        self.assertFalse(self.handle(SET)["ok"])
        self.assertEqual(self.transport.commands, [("set", 1, 0, False, True)])
        self.assertEqual(self.transport.sessions, [("web-set", 1, 0, 147, 300.0, {})])

    def test_read_only_fields_and_single_unaddressed(self):
        self.arm_card()
        for bus, short, token in ((1, 1, JOB), (3, None, "b" * 32)):
            payload = dict(READ, bus=str(bus), short="none" if short is None else str(short),
                           request=token)
            self.assertEqual(self.handle(payload)["state"], "running")
            self.assertEqual(self.terminal(token), {"ok": True, "device": DEVICE, "job": token,
                "op": "read", "bus": bus, "short": short, "state": "done",
                "result": {"minimum": 3, "maximum": 230, "level": 70}})
            self.assertEqual(self.transport.sessions[-1], ("web-read", bus, short, None, 300.0, {}))
            self.assertEqual(self.transport.commands[-1], ("read", bus, short, short is None, True))
        self.assertEqual(self.transport.writes, [])

    def test_busy_before_first_frame_does_not_block_a_new_request(self):
        self.arm_card()
        with mock.patch.object(sys.modules["com1"], "port_session", side_effect=BlockingIOError()):
            self.assertEqual(self.handle(SET)["state"], "running")
            self.assertEqual(self.terminal()["error"], "busy")
        self.assertEqual(self.handle(SET), error("expired"))
        self.assertTrue(self.handle(GET)["enabled"])
        self.assertEqual(self.handle(dict(READ, request="c"*32))["state"], "running")
        self.assertEqual(self.terminal("c"*32)["state"], "done")

    def test_revoke_mid_operation(self):
        self.arm_card()
        self.transport.on_command = self.arm.unlink
        self.assertEqual(self.handle(SET)["state"], "running")
        failed = self.terminal()
        self.assertEqual((failed["state"], failed["error"]), ("failed", "uncertain"))
        self.assertNotIn("result", failed)
        self.assertEqual(self.transport.checks, [True, False])
        self.assertEqual(self.transport.writes, [147])
        self.arm_card()
        self.assertEqual(self.handle(dict(SET, request="c" * 32)), error("uncertain"))
        self.assertEqual(len(self.transport.sessions), 1)

    def test_mismatched_readback_and_uncertain_journal(self):
        self.arm_card()
        self.transport.observed = 146
        self.assertEqual(self.handle(SET)["state"], "running")
        failed = self.terminal()
        self.assertEqual((failed["state"], failed["error"]), ("failed", "uncertain"))
        self.assertNotIn("result", failed)
        for token in (JOB, "b" * 32):
            self.assertEqual(self.handle(dict(SET, request=token)), error("uncertain"))
        self.assertEqual(len(self.transport.sessions), 1)

    def test_damaged_journal(self):
        self.arm_card()
        with (self.server.RUNTIME / self.server.LOGS[0]).open("ab") as stream:
            stream.write(b"+partial")
        self.assertEqual(self.handle(SET), error("uncertain"))
        self.assertFalse(self.handle(GET)["enabled"])
        self.assertEqual(self.transport.sessions, [])

    def test_ipc_peer_identity_and_frames(self):
        self.arm_card()
        web_uid = 40123
        frame = json.dumps(GET).encode("ascii") + b"\n"
        for uid, message, expected in ((web_uid, frame, self.handle(GET)),
                                       (self.server.ROOT_UID, frame, self.handle(GET)),
                                       (web_uid + 1, frame, error("unauthorized")),
                                       (web_uid, frame[:-1], error("bad_request")),
                                       (web_uid, b'{"method":"GET","device":"A","device":"B"}\n',
                                        error("bad_request")),
                                       (web_uid, frame + frame, error("bad_request")),
                                       (web_uid, b" " * 1024 + frame, error("bad_request"))):
            with self.subTest(uid=uid, length=len(message)):
                peer = mock.Mock()
                peer.getsockopt.return_value = struct.pack("3i", 999, uid, web_uid)
                peer.recv.side_effect = [message, b""]
                with mock.patch.object(socket, "SO_PEERCRED", 17, create=True):
                    self.server.serve_client(peer, web_uid)
                peer.getsockopt.assert_called_once_with(socket.SOL_SOCKET, 17, 12)
                peer.sendall.assert_called_once()
                response = peer.sendall.call_args.args[0]
                self.assertLessEqual(len(response), 4096)
                self.assertTrue(response.endswith(b"\n"))
                self.assertEqual(json.loads(response.decode("ascii")), expected)
        self.assertEqual(self.transport.sessions, [])


if __name__ == "__main__":
    if importlib.util.find_spec("yaml") is None:
        wheelhouse = ROOT / "opt/sa02m-python-manager/wheelhouse"
        wheel, = wheelhouse.glob("*/pyyaml-6.0.1-py3-none-any.whl")
        sys.path.insert(0, str(wheel))
    unittest.main(verbosity=2)
