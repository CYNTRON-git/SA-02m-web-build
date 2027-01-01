"""Root recovery CLI, with an isolated PTY, disposable credentials and no host account writes."""
from contextlib import redirect_stdout
import fcntl
import hashlib
import importlib.machinery
import io
import json
import os
from pathlib import Path
import pty
import select
import subprocess
import sys
import tempfile
import termios
import time
import types
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
CLI = ROOT / "usr/local/sbin/sa02m-recovery"
HASHER = ROOT / "etc/sa02m-web-auth-lib.sh"
OPENSSL = "/opt/homebrew/opt/openssl@3/bin"
SESSION = "a" * 64


def load():
    module = types.ModuleType("test_recovery_cli")
    importlib.machinery.SourceFileLoader(module.__name__, str(CLI)).exec_module(module)
    return module


class Console(unittest.TestCase):
    def setUp(self):
        self.cli = load()
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = Path(tmp.name)
        self.cli.SESSIONS = self.dir / "sessions"
        self.cli.SESSIONS.mkdir()
        self.cli.VARIANT = self.dir / "variant"
        self.cli.VERSION = self.dir / "version"
        self.cli.USB = self.dir / "usb"
        self.cli.USB.mkdir()
        self.cli.UDC = self.dir / "udc"
        self.cli.LIB = str(HASHER)
        self.cli.COMMIT = str(self.dir / "commit")
        if sys.platform == "darwin":
            self.cli.ENV["PATH"] = OPENSSL + ":" + self.cli.ENV["PATH"]

    def test_no_operations_as_nonroot_or_mixed_identity(self):
        for real, effective in ((1000, 1000), (1000, 0), (0, 1000)):
            with patch("os.getuid", return_value=real), patch("os.geteuid", return_value=effective), \
                 patch.object(self.cli, "run") as run:
                for args in (["web"], ["logs"], ["status"]):
                    with self.assertRaises(self.cli.Failure):
                        self.cli.main(args)
                run.assert_not_called()

    def test_web_rejects_pipes_and_cli_password(self):
        with patch("os.getuid", return_value=0), patch("os.geteuid", return_value=0), \
             patch.object(self.cli, "run") as run, patch("os.isatty", return_value=False):
            for args in (["web"], ["web", "ignored"], ["logs", "--all"], ["logs", "nginx", "-f"]):
                with self.assertRaises(self.cli.Failure):
                    self.cli.main(args)
            run.assert_not_called()

    def test_mixed_terminals_refuse_before_reading_credentials(self):
        with patch("os.isatty", return_value=True), \
             patch("os.fstat", side_effect=lambda n: types.SimpleNamespace(st_rdev=n)), \
             patch.object(self.cli, "prompt") as prompt, self.assertRaises(self.cli.Failure):
            self.cli.credentials()
        prompt.assert_not_called()

    def test_logs_have_fixed_scope_and_no_pager_or_credentials(self):
        logs = b"worker started\nPASSWORD=private-data\nsecret=private-data\n\x1b[0mready"
        out = io.StringIO()
        with patch("os.getuid", return_value=0), patch("os.geteuid", return_value=0), \
             patch.object(self.cli, "run", return_value=logs) as run, redirect_stdout(out):
            self.cli.main(["logs", "nginx.service"])
        args = run.call_args[0]
        self.assertIn("--no-pager", args)
        self.assertEqual(args[-2:], ("-u", "nginx.service"))
        self.assertIn("worker started", out.getvalue())
        self.assertNotIn("private-data", out.getvalue())
        self.assertNotIn("\x1b", out.getvalue())

    def test_status_displays_only_selected_values(self):
        self.cli.VARIANT.write_text("SA02M_HW_VARIANT='sa02m-2eth'\nPRIVATE=do-not-print\n")
        self.cli.VERSION.write_text("# do-not-print\n1.0.8.71\n")
        device = self.cli.USB / "1-1.2"
        device.mkdir()
        (self.cli.UDC / "controller").mkdir(parents=True)
        (self.cli.UDC / "controller" / "state").write_text("configured\n")
        for field, val in (("idVendor", "10c4"), ("idProduct", "ea60"), ("serial", "do-not-print")):
            (device / field).write_text(val)
        ip = [dict(ifname="eth0", flags=["UP", "LOWER_UP"], alias="do-not-print",
                   addr_info=[dict(family="inet", local="192.0.2.23", prefixlen=24)])]
        ip.append(dict(ifname="eth1", flags=["NO-CARRIER", "UP"], operstate="DOWN", addr_info=[]))
        fp = "SHA256:" + "q" * 43
        raw = {"ssh-keygen": "256 " + fp + " do-not-print (ED25519)", "ip": json.dumps(ip),
               "systemctl": "Id=sa02m-usb-ssh.service\nLoadState=loaded\nActiveState=active\n"
                            "SubState=running\nEnvironment=do-not-print\n"}
        out = io.StringIO()
        with patch.object(self.cli, "query", side_effect=lambda cmd, *args: raw[cmd]), redirect_stdout(out):
            self.cli.status()
        for value in ("sa02m-2eth", "1.0.8.71", "configured", "10c4:ea60", "eth0 UP · есть линк 192.0.2.23/24",
                      "eth1 UP · нет линка —", fp, "active / running"):
            self.assertIn(value, out.getvalue())
        self.assertNotIn("do-not-print", out.getvalue())

    def test_missing_tools_and_ambiguous_profile(self):
        self.cli.VARIANT.write_text("SA02M_HW_VARIANT=sa02m-2eth\nSA02M_HW_VARIANT=sa02m-1eth\n")
        out = io.StringIO()
        with patch.object(self.cli, "run", side_effect=OSError("fixture")), redirect_stdout(out):
            self.cli.status()
        self.assertIn("неизвестен", out.getvalue())
        self.assertIn("SSH ED25519 —", out.getvalue())
        self.assertIn("Нет данных", out.getvalue())

    def test_session_cleanup_never_follows_symlinks(self):
        other = self.dir / "other"
        other.write_text("outside")
        (self.cli.SESSIONS / SESSION).symlink_to(other)
        (self.cli.SESSIONS / "README").touch()
        self.cli.revoke()
        self.assertEqual(other.read_text(), "outside")
        self.assertTrue((self.cli.SESSIONS / "README").exists())
        saved = self.dir / "actual"
        self.cli.SESSIONS.rename(saved)
        (saved / SESSION).touch()
        self.cli.SESSIONS.symlink_to(saved, target_is_directory=True)
        with self.assertRaises(OSError):
            self.cli.revoke()
        self.assertTrue((saved / SESSION).exists())

    def test_hash_and_commit_failures_preserve_sessions(self):
        (self.cli.SESSIONS / SESSION).touch()
        record = b"SA02M_WEB_USER='tester'\nSA02M_WEB_PASS_HASH='$6$salt$" + b"a"*86 + b"'\n"
        for output in ([b"plaintext"], [record, subprocess.CalledProcessError(1, "fixture")]):
            with patch.object(self.cli, "credentials", return_value=("tester", "dummy-text")), \
                 patch.object(self.cli, "run", side_effect=output) as run, \
                 self.assertRaises((self.cli.Failure, subprocess.CalledProcessError)):
                self.cli.web()
            self.assertTrue((self.cli.SESSIONS / SESSION).exists())
            self.assertEqual(len(output), run.call_count)
            for call in run.call_args_list:
                self.assertNotIn("dummy-text", str(call[0]))
                self.assertNotIn("$6$", str(call[0]))

    def test_revoke_error_never_claims_success(self):
        record = b"SA02M_WEB_USER='tester'\nSA02M_WEB_PASS_HASH='$6$salt$" + b"a"*86 + b"'\n"
        with patch.object(self.cli, "credentials", return_value=("tester", "dummy-text")), \
             patch.object(self.cli, "run", side_effect=[record, b""]), \
             patch.object(self.cli, "revoke", side_effect=OSError("fixture")), \
             self.assertRaisesRegex(self.cli.Failure, "Не удалось завершить"):
            self.cli.web()

    def test_timeout_with_uncertain_commit_invalidates_sessions(self):
        (self.cli.SESSIONS / SESSION).touch()
        record = b"SA02M_WEB_USER='tester'\nSA02M_WEB_PASS_HASH='$6$salt$" + b"a"*86 + b"'\n"
        with patch.object(self.cli, "credentials", return_value=("tester", "dummy-text")), \
             patch.object(self.cli, "run", side_effect=[record, subprocess.TimeoutExpired("test", 1)]), \
             self.assertRaises(subprocess.TimeoutExpired):
            self.cli.web()
        self.assertFalse((self.cli.SESSIONS / SESSION).exists())

    def test_incomplete_session_cleanup_does_not_skip_other_sessions(self):
        (self.cli.SESSIONS / SESSION).mkdir()
        other = self.cli.SESSIONS / ("b"*64)
        other.touch()
        with self.assertRaises(OSError):
            self.cli.revoke()
        self.assertFalse(other.exists())

    def test_first_boot_provisions_the_session_store(self):
        self.cli.SESSIONS.rmdir()
        user = types.SimpleNamespace(pw_uid=os.getuid(), pw_gid=os.getgid())
        with patch("pwd.getpwnam", return_value=user) as account:
            fd = self.cli.open_sessions()
            self.addCleanup(os.close, fd)
        account.assert_called_once_with("www-data")
        self.assertEqual(os.fstat(fd).st_mode & 0o7777, 0o2750)
        self.assertEqual(os.fstat(fd).st_uid, user.pw_uid)

    def test_usb_refuses_concurrent_credential_change(self):
        record = b"SA02M_WEB_USER='tester'\nSA02M_WEB_PASS_HASH='$6$salt$" + b"a"*86 + b"'\n"
        fd = os.open(self.cli.SESSIONS, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_SH)
        with patch.object(self.cli, "credentials", return_value=("tester", "dummy-text")), \
             patch.object(self.cli, "run", return_value=record) as run, self.assertRaises(self.cli.Failure):
            self.cli.web()
        self.assertEqual(run.call_count, 1)

    def race(self, login=False):
        # Pause the real web code exactly at its shared lock. Publish a different
        # password and revoke the old cookie while the writer still owns the lock.
        cgi = ROOT / "www/network_config/cgi-bin"
        marker = self.dir / "waiting"
        lib = (cgi / "lib_web_auth.sh").read_text().replace(
            "web_session_lock() {", 'web_session_lock() {\n    : > "$TEST_WAITING"')
        (self.dir / "lib_web_auth.sh").write_text(lib)
        auth = self.dir / "account"
        auth.write_text("SA02M_WEB_USER='tester'\nSA02M_WEB_PASS='dummy-old'\n")
        session = self.cli.SESSIONS / hashlib.sha256(SESSION.encode()).hexdigest()
        session.write_text(str(int(time.time())+1800) + " tester\n")
        body = b"username=tester&password=dummy-old"
        env = dict(self.cli.ENV, TEST_WAITING=str(marker), HTTP_COOKIE="session_token="+SESSION,
                   CONTENT_LENGTH=str(len(body)), SA02M_LOGIN_DIR=str(self.dir / "login"),
                   SA02M_SESSION_DIR=str(self.cli.SESSIONS))
        if sys.platform == "darwin":
            env["PATH"] = "/opt/homebrew/opt/coreutils/libexec/gnubin:" + env["PATH"]
        if login:
            src = (cgi / "login.cgi").read_text().replace("/etc/sa02m_web.env", str(auth))
        else:
            src = '. "$(dirname "$0")/lib_web_auth.sh"\nweb_session_check_cookie\n'
        child = self.dir / "request.cgi"
        child.write_text(src)
        fd = os.open(self.cli.SESSIONS, os.O_RDONLY | os.O_DIRECTORY)
        self.addCleanup(os.close, fd)
        fcntl.flock(fd, fcntl.LOCK_EX)
        with subprocess.Popen(["/bin/bash", str(child)], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=env) as proc:
            try:
                proc.stdin.write(body)
                proc.stdin.flush()
                for _ in range(200):
                    if marker.exists() or proc.poll() is not None:
                        break
                    time.sleep(.01)
                self.assertTrue(marker.exists(), "request did not reach the shared lock")
                self.assertIsNone(proc.poll())
                self.cli.revoke()
                auth.write_text("SA02M_WEB_USER='tester'\nSA02M_WEB_PASS='dummy-new'\n")
                fcntl.flock(fd, fcntl.LOCK_UN)
                out = proc.communicate(timeout=4)[0]
            finally:
                if proc.poll() is None:
                    proc.kill()
            if login:
                self.assertIn(b"error=1", out)
                self.assertNotIn(b"Set-Cookie:", out)
            else:
                self.assertEqual(proc.returncode, 1)
        self.assertEqual(list(self.cli.SESSIONS.iterdir()), [])

    def test_revoked_session_cannot_renew_after_writer_unlocks(self):
        self.race()

    def test_login_rechecks_credentials_after_writer_unlocks(self):
        self.race(login=True)

    def terminal(self, answers):
        # The executable has no fixture flags. Patch a private copy in memory.
        child = """
import os, sys, types, importlib.machinery
from pathlib import Path
m = types.ModuleType('console')
importlib.machinery.SourceFileLoader('console', sys.argv[1]).exec_module(m)
m.COMMIT, m.LIB = sys.argv[2:4]
m.SESSIONS = Path(sys.argv[4])
m.ENV['PATH'] = sys.argv[5]
os.getuid = os.geteuid = lambda: 0
try:
    m.main(['web'])
except m.Failure as exc:
    sys.exit(str(exc))
"""
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        data = b""
        with subprocess.Popen([sys.executable, "-IB", "-c", child, str(CLI), self.cli.COMMIT,
                               self.cli.LIB, str(self.cli.SESSIONS), self.cli.ENV["PATH"]],
                              stdin=slave, stdout=slave, stderr=slave) as proc:
            try:
                for i, answer in enumerate(answers):
                    while data.count(b" > ") <= i:
                        self.assertTrue(select.select([master], [], [], 5)[0], "missing prompt")
                        data += os.read(master, 4096)
                    self.assertEqual(bool(termios.tcgetattr(slave)[3] & termios.ECHO), i == 0)
                    os.write(master, answer.encode() + b"\n")
                proc.wait(timeout=8)
                while select.select([master], [], [], 0.05)[0]:
                    data += os.read(master, 4096)
            finally:
                if proc.poll() is None:
                    proc.kill()
        self.assertTrue(termios.tcgetattr(slave)[3] & termios.ECHO)
        for secret in answers[1:]:
            self.assertFalse(secret.encode() in data, "password appeared on the terminal")
        self.assertFalse(b"$6$" in data)
        return proc.returncode

    def test_real_pty_rejects_invalid_name_length_characters_and_mismatch(self):
        for inputs in (["a/b"], ["test", "xyz"], ["test", "abc$123"], ["test", "x"*129],
                       ["test", "first-value", "second-value"]):
            self.assertEqual(1, self.terminal(inputs))
            self.assertFalse(Path(self.cli.COMMIT).exists())

    def test_real_pty_authoritative_hash_commit_and_invalidation(self):
        # Exercise the actual root helper with only installation paths/owner changed.
        target = self.dir / "panel.env"
        target.write_text("unavailable old record\n")
        helper = (ROOT / "etc/sa02m-commit-web-env.sh").read_text()
        helper = helper.replace("LIB=/usr/local/lib/sa02m-web-auth-lib.sh", 'LIB="' + str(HASHER) + '"')
        helper = helper.replace("install -m 640 -o root -g www-data", "install -m 640")
        helper = helper.replace("/etc/sa02m_web.env", '"' + str(target) + '"')
        helper = helper.replace("/run/sa02m-web-sessions", '"' + str(self.cli.SESSIONS) + '"')
        self.assertNotIn("/run/sa02m-web-sessions", helper)
        self.assertNotIn("/etc/sa02m_web.env", helper)
        self.assertNotIn("-o root", helper)
        Path(self.cli.COMMIT).write_text(helper)
        Path(self.cli.COMMIT).chmod(0o700)
        for name in (SESSION, SESSION+".csrf", "b"*64):
            (self.cli.SESSIONS / name).touch()
        original = target.stat().st_ino
        secret = "fixture, Веб 02"
        self.assertEqual(0, self.terminal(["operator", secret, secret]))
        self.assertNotEqual(target.stat().st_ino, original)
        self.assertFalse(list(self.cli.SESSIONS.iterdir()))
        self.assertFalse(secret.encode() in target.read_bytes())
        self.assertTrue(target.read_bytes().startswith(b"SA02M_WEB_USER='operator'\nSA02M_WEB_PASS_HASH='$6$"))
        check = '. "$1"; web_auth_read_safe "$2" && IFS= read -r p && web_auth_verify "$p" "$(web_auth_stored_secret)"'
        lib = str(ROOT / "www/network_config/cgi-bin/lib_web_auth.sh")
        self.cli.run("/bin/bash", "-p", "-c", check, "test", lib, str(target), data=(secret+"\n").encode())
