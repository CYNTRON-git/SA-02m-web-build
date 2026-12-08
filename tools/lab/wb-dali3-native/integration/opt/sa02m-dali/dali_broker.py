"""Private, ephemeral Mosquitto sidecar for this one foreground bench.
No connection to the SA system broker. No arbitrary mosquitto.conf inputs.
"""
from __future__ import annotations

import contextlib
import os
from pathlib import Path
import pwd
import re
import secrets
import socket
import stat
import sys
import struct
import subprocess
import tempfile
import time

from dali_owner import Denied, root_file

DRIVER, OPERATOR, VIEWER = "dali_driver", "dali_operator", "dali_viewer"


def checked_hashes(text):
    """Only three preprovisioned, salted PBKDF2-SHA512 Mosquitto entries."""
    names = set()
    for line in text.splitlines():
        # Reject empty principals, plaintext, rich ACL/input syntax and old SHA512.
        m = re.fullmatch(r"(dali_driver|dali_operator|dali_viewer):\$7\$([0-9]{2,6})\$"
                         r"([A-Za-z0-9+/]{16}={0,2})\$([A-Za-z0-9+/]{86}==)", line)
        if not m or m[1] in names or not 100 <= int(m[2]) <= 500000:
            raise Denied("invalid dedicated broker password file")
        names.add(m[1])
    if names != {DRIVER, OPERATOR, VIEWER}:
        raise Denied("exactly three dedicated principals are required")
    return text if text.endswith("\n") else text + "\n"


def make_acl(lights):
    for name in lights:
        if not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+){0,3}", name) or len(name) > 48:
            raise Denied("invalid ACL component")
    prefix = "/cyntron/dali/v1/sa02m"
    rules = [f"user {DRIVER}", f"topic write {prefix}/availability"]
    for name in lights:
        rules += [f"topic write /devices/{name}/#",
                  *(f"topic write {prefix}/{name}/{leaf}" for leaf in ("reply", "observation")),
                  *(f"topic read {prefix}/{name}/{leaf}" for leaf in ("prepare", "commit"))]
    for user in (OPERATOR, VIEWER):
        rules += ["", f"user {user}", f"topic read {prefix}/availability"]
        for name in lights:
            rules += [f"topic read /devices/{name}/#",
                      f"topic read {prefix}/{name}/observation"]
            if user == OPERATOR:
                rules += [f"topic read {prefix}/{name}/reply",
                          *(f"topic write {prefix}/{name}/{leaf}" for leaf in ("prepare", "commit"))]
    return "\n".join(rules) + "\n"


class PrivateBroker:
    def __init__(self, names, hashes, *, physical=True, fixture_executable=None):
        self.names, self.hashes = tuple(names), checked_hashes(hashes)
        self.physical = physical
        if physical and fixture_executable is not None:
            raise Denied("board broker executable is fixed")
        self.exe = "/usr/sbin/mosquitto" if physical else fixture_executable
        self.proc = self._tmp = None

    def __enter__(self):
        if self.physical:
            if os.geteuid() != 0:
                raise Denied("isolated board broker requires root and a dedicated OS account")
            st = os.stat(self.exe, follow_symlinks=False)
            if not stat.S_ISREG(st.st_mode) or st.st_uid or st.st_mode & 0o022:
                raise Denied("unsafe system mosquitto executable")
            user = pwd.getpwnam("sa02m-dali-broker")
            if user.pw_uid == 0 or user.pw_gid == 0:
                raise Denied("dedicated broker uid/gid must not be root")
            uid, gid = user.pw_uid, user.pw_gid
            self._proc_args = dict(user=uid, group=gid, extra_groups=[])
        else:
            if os.geteuid() == 0 or not self.exe or not os.path.isabs(self.exe):
                raise Denied("fixture broker must be an unprivileged process with an explicit binary")
            uid, gid = os.getuid(), os.getgid()
            self._proc_args = {}
        self.uid = uid
        self._tmp = tempfile.TemporaryDirectory(prefix="sa-dali-", dir="/run" if self.physical else None)
        home = Path(self._tmp.name)
        try:
            def file(name, content):
                target = home / name
                target.write_text(content, encoding="utf-8")
                if self.physical:
                    os.chown(target, 0, gid)
                target.chmod(0o640)
                return target

            if self.physical:
                os.chown(home, 0, gid)
            home.chmod(0o750)
            socket_dir = home / "socket"
            socket_dir.mkdir(mode=0o700)
            if self.physical:
                os.chown(socket_dir, uid, gid)
                socket_dir.chmod(0o750)
            self.path = str(socket_dir / "mqtt.sock")
            acl = file("acl", make_acl(self.names))
            passwd = file("passwords", self.hashes)
            cfg = file("broker.conf", f"listener 0 {self.path}\nallow_anonymous false\n"
                       f"persistence false\npassword_file {passwd}\nacl_file {acl}\n"
                       "max_packet_size 16384\nmax_connections 24\n")
            helper = str(Path(__file__).with_name("dali_child.py").resolve())
            self.proc = subprocess.Popen([sys.executable, "-I", helper, str(os.getpid()), self.exe, str(cfg)],
                cwd=home, close_fds=True,
                env={"PATH":"/usr/bin:/bin", "LC_ALL":"C"}, stdin=subprocess.DEVNULL,
                stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, **self._proc_args)
            until = time.monotonic() + 4
            while self.proc.poll() is None and not os.path.exists(self.path) and time.monotonic() < until:
                time.sleep(.025)
            s = os.lstat(self.path)
            if not stat.S_ISSOCK(s.st_mode) or s.st_uid != uid or self.proc.poll() is not None:
                raise Denied("dedicated broker failed to start")
            # Operator processes still need local group membership AND credentials.
            os.chmod(self.path, 0o660)
            with socket.socket(socket.AF_UNIX) as probe:
                probe.settimeout(1)
                probe.connect(self.path)
                self.attest_peer(probe)
            return self
        except BaseException:
            self.__exit__(None, None, None)
            raise

    def attest_peer(self, sock):
        pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        if self.proc is None or self.proc.poll() is not None or (pid, uid) != (self.proc.pid, self.uid):
            raise Denied("not the exact freshly started dedicated broker")

    def __exit__(self, *_):
        try:
            if self.proc is not None:
                if self.proc.poll() is None:
                    self.proc.terminate()
                    try:
                        self.proc.wait(timeout=2)
                    except subprocess.TimeoutExpired:
                        self.proc.kill()
                        self.proc.wait(timeout=2)
        finally:
            self.proc = None
            if self._tmp:
                self._tmp.cleanup()
                self._tmp = None


@contextlib.contextmanager
def publish_session(backend, lights, owner, driver_password, allow_commands, invalidate):
    """Wrap the exact bridge + client, not the old WB route. Drains before return."""
    import paho.mqtt.client as paho
    from dali_mqtt import Light, DaliMqttService, PahoBridge
    from sa02m_dali_engine import DaliError
    service = DaliMqttService(backend, [Light(*t) for t in lights],
                              enable_commands=allow_commands, trusted_error_type=DaliError)
    client = paho.Client(paho.CallbackAPIVersion.VERSION2, client_id="sa02m_dali_" + secrets.token_hex(4),
                         protocol=paho.MQTTv5, transport="unix",
                         reconnect_on_failure=False)
    client.username_pw_set(DRIVER, driver_password)
    bridge = PahoBridge(service, client, command_acl_verified=True)
    # Paho calls on_socket_open prior to writing CONNECT/credentials.
    def opening(_client, _userdata, sock):
        owner.attest_peer(sock)
    client.on_socket_open = opening
    previous = client.on_disconnect
    def disconnected(*args):
        invalidate()   # no subsequent Modbus transmission, including deferred jobs
        previous(*args)
    client.on_disconnect = disconnected
    bridge.start()
    try:
        if client.connect(owner.path, keepalive=10, clean_start=True) != 0 or client.loop_start() != 0:
            raise Denied("broker connection refused")
        if not bridge.ready.wait(4):
            raise Denied("broker authentication/subscriptions were not accepted")
        yield bridge
    finally:
        bridge.disarm()
        # The worker may already be inside a bounded physical call: never release
        # the UART while a queued worker can still address that line.
        invalidate()
        try:
            while not bridge.stop(timeout=1):
                pass
        finally:
            client.disconnect()
            client.loop_stop()

