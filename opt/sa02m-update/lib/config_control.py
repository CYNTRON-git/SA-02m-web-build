"""Streaming CGI transport for a single, session-bound configuration preview."""
from __future__ import annotations

from contextlib import ExitStack, contextmanager
from datetime import datetime, timezone
import errno
import fcntl
import hmac
import json
import os
from pathlib import Path
import re
import secrets
import shutil
import stat
import subprocess
import time

from . import PackageError, transaction
from .config_events import record
from .config_archive import ArchiveError, ConfigArchive, MAX_ARCHIVE_BYTES
from .config_archive_policy import CHUNK, STATE_DIR, directory
from .control import REBOOT_GUARD_SECONDS, REBOOT_MARKER, control_lock, reboot_pending, require_memory
from .state_security import require_secure_state

TTL = 600
HEX = re.compile("[0-9a-f]{64}")
HEADERS = "Cache-Control: private, no-store\r\nX-Content-Type-Options: nosniff\r\n"


@contextmanager
def maintenance(controller, archive, writing):
    if controller.require_secure:
        require_secure_state(controller.state)
        require_memory(48)
    with control_lock(controller.state), transaction.held_lock(controller.state), ExitStack() as locks:
        if controller.require_secure and reboot_pending():
            raise ArchiveError("E_BUSY")
        txn = transaction.load_transaction(controller.state)
        if (controller.busy(txn) or os.path.lexists(controller.state / "maintenance")
                or (txn and txn.get("stage") == "error" and txn.get("operation") == "factory_reset")):
            raise ArchiveError("E_BUSY")
        names = ["run/sa02m-install.lock"]
        if writing:
            names.append("run/sa02m-port-coordinator/maintenance.lock")
        for name in names:
            path = archive.root / name
            if not path.parent.exists():
                raise ArchiveError("E_BUSY")
            fd = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
            locks.callback(os.close, fd)
            info = os.fstat(fd)
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_uid != os.geteuid():
                raise ArchiveError("E_PATH")
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        if writing and controller.require_secure:
            # The lock bars *new* operations. Ask the coordinator about existing leases.
            try:
                subprocess.run(["/usr/bin/python3", "-I", "-c",
                                'import sys; sys.path.insert(0,"/opt/sa02m-port-coordinator"); '
                                'from sa02m_ports import assert_idle_for_maintenance; '
                                'assert_idle_for_maintenance()'], stdin=subprocess.DEVNULL,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, check=True, timeout=20)
            except (OSError, subprocess.SubprocessError):
                raise ArchiveError("E_BUSY") from None
        with directory(archive.root, STATE_DIR, create=True):
            yield


def _arguments(args):
    if len(args) != 3:
        raise ArchiveError("E_REQUEST")
    op, session, length = args
    if not HEX.fullmatch(session) or not re.fullmatch("[0-9]{1,9}", length):
        raise ArchiveError("E_REQUEST")
    size = int(length)
    if op == "preview" and size > MAX_ARCHIVE_BYTES:
        raise ArchiveError("E_LIMIT")
    if not ((op == "export" and size == 0) or (op == "preview" and size > 0)
            or (op == "restore" and 0 < size <= 512)):
        raise ArchiveError("E_REQUEST")
    return op, session, size


def _upload(archive, stream, size, session):
    state = archive.state
    ticket, upload = state/"ticket.json", state/"preview"
    ticket.unlink(missing_ok=True)
    upload.unlink(missing_ok=True)
    if shutil.disk_usage(state).free < size * 2 + 8 * 1024**2:
        raise ArchiveError("E_SPACE")
    try:
        with os.fdopen(os.open(upload, os.O_CREAT | os.O_WRONLY | os.O_EXCL, 0o600), "wb") as out:
            while size:
                chunk = stream.read(min(size, CHUNK))
                if not chunk:
                    raise ArchiveError("E_REQUEST")
                out.write(chunk)
                size -= len(chunk)
        report = archive.preview(upload)
        token = secrets.token_hex(32)
        if not report["changed"]:
            upload.unlink()
            return dict(report, preview_id=token)
        transaction.atomic_write_json(ticket, dict(session=session, token=token,
                                      expected=report["preview_id"], expires=time.time()+TTL), mode=0o600)
        return dict(report, preview_id=token)
    except BaseException:
        upload.unlink(missing_ok=True)
        raise


def _restore(archive, stream, size, session):
    raw = stream.read(size)
    if len(raw) != size:
        raise ArchiveError("E_REQUEST")
    try:
        obj = json.loads(raw)
    except (ValueError, RecursionError):
        raise ArchiveError("E_REQUEST") from None
    if (not isinstance(obj, dict) or set(obj) != {"preview_id", "confirm"} or obj["confirm"] is not True
            or not isinstance(obj["preview_id"], str) or not HEX.fullmatch(obj["preview_id"])):
        raise ArchiveError("E_REQUEST")
    ticket, upload = archive.state/"ticket.json", archive.state/"preview"
    if not ticket.is_file() or not upload.is_file():
        raise ArchiveError("E_DEVICE")
    saved = json.loads(ticket.read_bytes())
    if not 0 < saved["expires"] - time.time() <= TTL:
        ticket.unlink()
        upload.unlink()
        raise ArchiveError("E_STALE")
    if (not hmac.compare_digest(session, saved["session"]) or
            not hmac.compare_digest(obj["preview_id"], saved["token"])):
        raise ArchiveError("E_DEVICE")
    ticket.unlink()
    try:
        return dict(archive.restore(upload, saved["expected"]), preview_id=saved["token"])
    finally:
        upload.unlink(missing_ok=True)


def _admit_reboot(marker, helper):
    # Use the same fixed PID1 worker as the system panel. It waits before
    # shutdown so the browser can receive the result. Never retry an
    # uncertain dispatch or turn a committed restore into a failed write.
    try:
        transaction.atomic_write_json(marker, {"until": time.monotonic() + REBOOT_GUARD_SECONDS}, mode=0o600)
        subprocess.run([helper], check=True, timeout=15, stdin=subprocess.DEVNULL,
                       stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return True
    except (OSError, subprocess.SubprocessError):
        return False


def _finish_restore(controller, archive, result):
    if not result["changed"] or not result["reboot_required"]:
        return False
    # A disposable board tree can never reboot the host.
    if not controller.require_secure or archive.root != Path("/"):
        return False
    return _admit_reboot(REBOOT_MARKER, "/usr/local/sbin/sa02m-web-reboot.sh")


def _export(archive):
    ticket = archive.state/"ticket.json"
    if not ticket.is_file() or not 0 < json.loads(ticket.read_bytes())["expires"] - time.time() <= TTL:
        ticket.unlink(missing_ok=True)
        (archive.state/"preview").unlink(missing_ok=True)
    path = archive.state/"download"
    path.unlink(missing_ok=True)
    try:
        report = archive.export(path)
        return path.open("rb"), dict(ok=True, **report)
    finally:
        path.unlink(missing_ok=True)


def _binary(file, output):
    size = os.fstat(file.fileno()).st_size
    stamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    output.write((HEADERS + "Content-Type: application/octet-stream\r\n"
                  f'Content-Disposition: attachment; filename="sa02m-backup-{stamp}.sa02backup"\r\n'
                  f"Content-Length: {size}\r\nX-SA02M-Size: {size}\r\n\r\n").encode("ascii"))
    shutil.copyfileobj(file, output, CHUNK)


def serve(controller, args, stream, output, *, root=Path("/")):
    file = op = None
    try:
        op, session, size = _arguments(args)
        archive = ConfigArchive(root)
        with maintenance(controller, archive, op == "restore"):
            if op == "export":
                file, result = _export(archive)
                size = os.fstat(file.fileno()).st_size
            elif op == "preview":
                result = dict(ok=True, **_upload(archive, stream, size, session))
            else:
                result = dict(ok=True, **_restore(archive, stream, size, session))
                result["reboot_accepted"] = _finish_restore(controller, archive, result)
    except ArchiveError as exc:
        result = dict(ok=False, error_code=exc.code)
    except PackageError as exc:
        result = dict(ok=False, error_code=exc.code if exc.code == "E_MEMORY" else "E_BUSY")
    except BlockingIOError:
        result = dict(ok=False, error_code="E_BUSY")
    except OSError as exc:
        result = dict(ok=False, error_code="E_SPACE" if exc.errno in (errno.ENOSPC, errno.EDQUOT) else "E_IO")
    except Exception:
        result = dict(ok=False, error_code="E_CMD")
    if op:
        record(controller, op, result, size)
    if file is not None:
        # No board-wide operation lock while the browser receives its copy.
        with file:
            _binary(file, output)
    else:
        output.write((HEADERS + "Content-Type: application/json\r\n\r\n" + json.dumps(result)).encode())
    return 0
