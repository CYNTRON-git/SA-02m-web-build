"""Opt-in local LED/audio transport. Not reachable from an MQTT callback.

Linux AF_UNIX SOCK_SEQPACKET with transport-supplied peer creds, one bounded
request per connection; no server or compatibility mode unless both services
are configured. QUEUED is not evidence that the hardware changed state.
"""
from __future__ import annotations

import logging
import os
import re
import socket
import stat
import struct
import threading
import time
from pathlib import Path
from typing import Callable

CONTROL_NAMES = frozenset(("fx_aux", "music_color", "music_level"))
BEGIN = "session_begin"
MODE_ENV = "SA02M_LED_AUDIO_TRANSPORT"
DEVICES_ENV = "SA02M_LED_AUDIO_DEVICES"
MODE = "unix-peer-v1"
DEFAULT_DIR = Path("/run/sa02m-modbus-mqtt")
AUDIO_USER = "sa02m-audio"
_MAX_PACKET = 64
_TIMEOUT_S = 0.12
_UIDS = struct.Struct("=iII")
_DEVICE = re.compile(r"[A-Za-z0-9_.-]{1,64}\Z")
_INT = re.compile(r"(?:0|[1-9][0-9]{0,4})\Z")
_COLOR = re.compile(r"#[a-fA-F0-9]{6}\Z")
log = logging.getLogger(__name__)


def configured(device: str) -> bool:
    if not isinstance(device, str) or not _DEVICE.fullmatch(device):
        return False
    return (os.environ.get(MODE_ENV) == MODE
            and device in os.environ.get(DEVICES_ENV, "").split())


def payload_ok(control: str, payload: str) -> bool:
    if control == BEGIN:
        return bool(re.fullmatch(r"[01]:(?:0|43|75)", payload))
    if control == "music_color":
        return bool(_COLOR.fullmatch(payload))
    if control in ("music_level", "fx_aux"):
        return bool(_INT.fullmatch(payload) and int(payload) <= (
            100 if control == "music_level" else 65535))
    return False


def _peer_is(conn: socket.socket, uid: int) -> bool:
    _, actual, _ = _UIDS.unpack(conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, _UIDS.size))
    return actual == uid


def _path(root: Path, device: str, owner: int) -> Path:
    if not _DEVICE.fullmatch(device):
        raise ValueError("invalid private LED target")
    info = root.lstat()
    if not stat.S_ISDIR(info.st_mode) or info.st_uid != owner or info.st_mode & 0o022:
        raise PermissionError("unsafe LED socket directory")
    path = root / ("led-aux-" + device + ".sock")
    if len(os.fsencode(path)) >= 108 or not root.is_absolute():
        raise ValueError("invalid LED socket path")
    return path


def _request(root: Path, device: str, frame: bytes, *, owner: int = 0) -> bytes:
    try:
        path = _path(root, device, owner)
        info = path.lstat()
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != owner or info.st_mode & 0o007:
            return b""
        with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as conn:
            conn.settimeout(_TIMEOUT_S)
            conn.connect(str(path))
            if not _peer_is(conn, owner):
                return b""
            conn.sendall(frame)
            return conn.recv(_MAX_PACKET)
    except (AttributeError, OSError, ValueError):
        return b""


def ready(device: str) -> bool:
    return configured(device) and _request(DEFAULT_DIR, device, b"ready") == b"ready"


def submit(device: str, control: str, payload: str) -> bool:
    if not configured(device) or not payload_ok(control, payload):
        return False
    return _request(DEFAULT_DIR, device, (control + "=" + payload).encode("ascii")) == b"queued"


class _Receiver:
    def __init__(
        self, root: Path, device: str, peer_uid: int, peer_gid: int,
        ready_cb: Callable[[], bool], receive_cb: Callable[[str, str, float], bool],
        *, owner: int = 0,
    ) -> None:
        self.path = _path(root, device, owner)
        self.peer_uid = peer_uid
        self.ready_cb = ready_cb
        self.receive_cb = receive_cb
        self.closed = threading.Event()
        self.sock: socket.socket | None = None
        self.inode: tuple[int, int] | None = None
        self.thread = threading.Thread(target=self._serve, name="led-aux", daemon=True)
        self.last_admission: dict[str, float] = {}
        try:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET)
            self.sock.bind(str(self.path))  # never unlink an existing endpoint
            info = self.path.lstat()
            self.inode = (info.st_dev, info.st_ino)
            os.chown(self.path, owner, peer_gid)
            os.chmod(self.path, 0o660)
            self.sock.listen(4)
            self.sock.settimeout(_TIMEOUT_S)
            self.thread.start()
        except BaseException:
            self.close()
            raise

    def _serve(self) -> None:
        listener = self.sock
        if listener is None:
            return
        while not self.closed.is_set():
            try:
                conn, _ = listener.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            with conn:
                try:
                    conn.settimeout(_TIMEOUT_S)
                    if not _peer_is(conn, self.peer_uid):
                        continue
                    buf = conn.recv(_MAX_PACKET + 1)
                    if self.closed.is_set() or not self.ready_cb():
                        continue
                    if buf == b"ready":
                        conn.sendall(b"ready")
                        continue
                    if len(buf) > _MAX_PACKET:
                        continue
                    key, sep, payload = buf.decode("ascii").partition("=")
                    if not sep or not payload_ok(key, payload):
                        continue
                    now = time.monotonic()
                    kind = "restore" if key == "fx_aux" else "setup" if key == BEGIN else "stream"
                    spacing = 0.3 if kind != "stream" else 1 / 12
                    if now - self.last_admission.get(kind, float("-inf")) < spacing:
                        continue
                    if self.receive_cb(key, payload, now + 0.4):
                        self.last_admission[kind] = now
                        conn.sendall(b"queued")
                except (OSError, ValueError):
                    continue

    def close(self) -> None:
        self.closed.set()
        if self.sock is not None:
            self.sock.close()
        if self.thread.is_alive():
            self.thread.join(_TIMEOUT_S * 2)
        try:
            info = self.path.lstat()
            if self.inode == (info.st_dev, info.st_ino):
                self.path.unlink()
        except OSError:
            pass


def open_receiver(
    device: str, ready_cb: Callable[[], bool], receive_cb: Callable[[str, str, float], bool],
) -> _Receiver | None:
    if not configured(device):
        return None
    try:
        if not hasattr(socket, "SO_PEERCRED"):
            raise OSError("kernel peer credentials unavailable")
        if os.geteuid() != 0:
            raise PermissionError("LED bridge must own the endpoint")
        import pwd
        peer = pwd.getpwnam(AUDIO_USER)
        if peer.pw_uid == 0 or peer.pw_gid == 0:
            raise PermissionError("audio peer must be unprivileged")
        return _Receiver(DEFAULT_DIR, device, peer.pw_uid, peer.pw_gid, ready_cb, receive_cb)
    except (AttributeError, ImportError, KeyError, OSError, ValueError) as exc:
        log.error("private LED transport unavailable for %s: %s", device, exc)
        return None
