"""Local read-only receipt view. Separate from the privileged scan/diagnostic socket."""
from __future__ import annotations

import html
import json
import logging
import os
from pathlib import Path
import pwd
import re
import socket
import stat
import struct
import threading
import time

FLAG = Path("/etc/sa02m-dtv-local-serial-web.enable")
SOCKET = Path("/run/sa02m-modbus-mqtt/dtv-web/receipt.sock")
MAX_BYTES = 256
# Must not outlive the producer's receipt (130 seconds).
MAX_AGE_MS = 129_000
log = logging.getLogger(__name__)


def peer_uid(conn):
    raw = conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, struct.calcsize("3i"))
    return struct.unpack("3i", raw)[1]


def enabled(path):
    try:
        s = path.stat(follow_symlinks=False)
        return (stat.S_ISREG(s.st_mode) and s.st_uid == 0
                and s.st_mode & 0o7777 == 0o600 and s.st_size == 0)
    except OSError:
        return False


def public(receipt):
    """Allow-list only what the panel displays; never copy internal errors/pin."""
    if not isinstance(receipt, dict) or receipt.get("ok") is not True:
        return {"ok": False}
    sn, port, address, age = (receipt.get(k) for k in ("serial", "port", "address", "age_ms"))
    if not (type(sn) is int and 0 < sn < 0xffffffff and
            isinstance(port, str) and re.fullmatch(r"/dev/COM[1-5]", port) and
            type(address) is int and 1 <= address <= 247 and
            type(age) is int and 0 <= age < MAX_AGE_MS):
        return {"ok": False}
    return {"ok": True, "serial": sn, "port": port, "address": address, "age_ms": age}


def send_receipt(conn, uid, report, flag):
    if peer_uid(conn) != uid:
        return
    conn.settimeout(.25)
    # No recv, parser, route/command dispatch, subprocess, or serial I/O.
    result = public(report()) if enabled(flag) else {"ok": False}
    conn.sendall(json.dumps(result, separators=(",", ":")).encode("ascii") + b"\n")


def serve_if_enabled(report, path=SOCKET, flag=FLAG):
    if not enabled(flag):
        return None
    www = pwd.getpwnam("www-data")
    parent = path.parent
    runtime = parent.parent.stat(follow_symlinks=False)
    if not stat.S_ISDIR(runtime.st_mode) or runtime.st_uid != 0 or runtime.st_mode & 0o022:
        raise PermissionError("unsafe diagnostic runtime directory")
    try:
        parent.mkdir(mode=0o700)
    except FileExistsError:
        pass
    d = parent.stat(follow_symlinks=False)
    if not stat.S_ISDIR(d.st_mode) or d.st_uid != 0 or d.st_mode & 0o022:
        raise PermissionError("unsafe receipt socket directory")
    os.chown(parent, 0, www.pw_gid)
    os.chmod(parent, 0o750)
    listener = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    bound = False
    try:
        # Never unlink another service's socket; systemd cleans RuntimeDirectory.
        listener.bind(str(path))
        bound = True
        os.chown(path, 0, www.pw_gid)
        os.chmod(path, 0o660)
        listener.listen(4)
    except BaseException:
        listener.close()
        if bound:
            path.unlink(missing_ok=True)
        raise

    def serve():
        with listener:
            while True:
                try:
                    conn, _ = listener.accept()
                except OSError:
                    return
                with conn:
                    try:
                        send_receipt(conn, www.pw_uid, report, flag)
                    except (OSError, ValueError):
                        pass
                    except Exception:
                        log.exception("local DTV receipt unavailable")

    threading.Thread(target=serve, name="dtv-web-receipt", daemon=True).start()
    return listener


def read_receipt(path=SOCKET):
    """CGI side; connect as the existing unprivileged user and send zero bytes."""
    started = time.monotonic()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(.25)
            conn.connect(str(path))
            if peer_uid(conn) != 0:
                return {"ok": False}
            data = bytearray()
            while b"\n" not in data:
                pending = .25 - (time.monotonic() - started)
                if pending <= 0 or len(data) >= MAX_BYTES:
                    return {"ok": False}
                conn.settimeout(pending)
                chunk = conn.recv(MAX_BYTES - len(data))
                if not chunk:
                    return {"ok": False}
                data.extend(chunk)
            candidate = json.loads(data)
            result = public(candidate)
            if result["ok"]:
                # Include IPC latency; do not extend the producer's TTL.
                result["age_ms"] += int((time.monotonic() - started) * 1000) + 1
            return public(result)
    except (OSError, ValueError):
        return {"ok": False}


def panel(result):
    item = public(result)
    content = '<p id="dtv-local-message">Нет свежего подтверждения.</p>'
    if item["ok"]:
        port, addr, sn, age = item["port"], item["address"], item["serial"], item["age_ms"]
        content += (f'<p id="dtv-local-receipt" data-age-ms="{age}" '
                    f'data-valid-ms="{MAX_AGE_MS - age}" hidden>'
                    f'{html.escape(port.removeprefix("/dev/"))}, адрес {addr}: '
                    f'<strong>{sn} (0x{sn:08X})</strong></p>')
    return ("<!doctype html><html lang=\"ru\"><head><meta charset=\"utf-8\">"
            '<meta name="viewport" content="width=device-width, initial-scale=1">'
            "<title>СА-02м: диагностика ДТВ</title>"
            '<script defer src="../static/js/dtv-local-serial.js?v=1"></script>'
            '</head><body><main><h1>Серийный номер ДТВ</h1>'
            + content + '<p>Номер показывается только после подтверждения чтением FC04.</p>'
            '<p><a href="dtv-local-serial.cgi">Обновить</a> · '
            '<a href="../">Панель СА-02м</a></p></main></body></html>')


if __name__ == "__main__":
    print(panel(read_receipt()))
