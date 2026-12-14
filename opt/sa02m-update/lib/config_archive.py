"""Streaming, same-board configuration snapshots. No tar or shell import."""
from __future__ import annotations

from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
import errno
import fcntl
from functools import wraps
import hashlib
import hmac
import json
import os
from pathlib import Path
import re
import shutil
import stat
import struct
import tempfile

from .config_archive_policy import (
    ArchiveError, CHUNK, LIVE_PATHS, MAX_ARCHIVE_BYTES, MAX_FILES, MQTT_TEMPLATES, STATE_DIR, candidates,
    directory, group, new_file, permissions, regular, validate_content,
)

MAGIC = b"SA02M-CONFIG\x00\x02"
NONCE = 12
TAG = 16
MAX_META = 512 * 1024
RESERVE = 8 * 1024 * 1024
DATE = "%Y-%m-%dT%H:%M:%SZ"


def _guard(method):
    @wraps(method)
    def call(self, *args, **kwargs):
        try:
            with directory(self.root, STATE_DIR, create=True) as fd:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                if method.__name__ != "recover" and self.pending.exists():
                    raise ArchiveError("E_RECOVERY")
                with ExitStack() as locks:
                    if method.__name__ in ("restore", "recover"):
                        # Match the scenario command writers' directory lock.
                        rules = locks.enter_context(directory(self.root, "/etc/sa02m-rules"))
                        if rules is not None:
                            fcntl.flock(rules, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    return method(self, *args, **kwargs)
        except ArchiveError:
            raise
        except BlockingIOError:
            raise ArchiveError("E_LOCK") from None
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR, errno.EMLINK, errno.ENXIO):
                raise ArchiveError("E_PATH") from None
            if exc.errno in (errno.ENOSPC, errno.EDQUOT):
                raise ArchiveError("E_SPACE") from None
            raise ArchiveError("E_IO") from None
        except ImportError:
            raise ArchiveError("E_DEPENDENCY") from None
        except (ValueError, TypeError, KeyError, OverflowError, RecursionError):
            raise ArchiveError("E_FORMAT") from None
    return call


def _sync(folder):
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _space(folder, count):
    if shutil.disk_usage(folder).free < count + RESERVE:
        raise ArchiveError("E_SPACE")


def _new(path):
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
    return os.fdopen(fd, "wb")


def _finish(out):
    out.flush()
    os.fsync(out.fileno())


def _json(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":")).encode("ascii")


def _read(source, size):
    data = source.read(size)
    if len(data) != size:
        raise ArchiveError("E_FORMAT")
    return data


def _copy(source, size, write=None):
    digest = hashlib.sha256()
    while size:
        data = _read(source, min(CHUNK, size))
        digest.update(data)
        if write:
            write(data)
        size -= len(data)
    return digest.hexdigest()


def _snapshot(parent, path, write=None, *, exporting=False):
    if parent is None:
        return None
    try:
        source = regular(path.rsplit("/", 1)[1], dir_fd=parent)
    except FileNotFoundError:
        return None
    with source:
        info = os.fstat(source.fileno())
        rights = permissions(path, info)
        if info.st_size > MAX_ARCHIVE_BYTES:
            raise ArchiveError("E_LIMIT")
        validate_content(path, source, info.st_size, live=not exporting)
        digest = _copy(source, info.st_size, write)
        if os.fstat(source.fileno()).st_ctime_ns != info.st_ctime_ns:
            raise ArchiveError("E_STALE")
        return {"sha256": digest, "size": info.st_size, "rights": list(rights)}


def _cipher(key, nonce, aad, tag=None):
    from cryptography.hazmat.primitives.ciphers import Cipher, algorithms, modes
    cipher = Cipher(algorithms.AES(key), modes.GCM(nonce, tag))
    ctx = cipher.decryptor() if tag is not None else cipher.encryptor()
    ctx.authenticate_additional_data(aad)
    return ctx


def _parse(body):
    length = struct.unpack(">I", _read(body, 4))[0]
    if not 0 < length <= MAX_META:
        raise ArchiveError("E_LIMIT")
    raw = _read(body, length)
    doc = json.loads(raw)
    if (not isinstance(doc, dict) or set(doc) != {"files", "created_at"} or
            not isinstance(doc["files"], list) or not 1 <= len(doc["files"]) <= MAX_FILES or
            _json(doc) != raw):
        raise ArchiveError("E_FORMAT")
    created = datetime.strptime(doc["created_at"], DATE)
    if created.strftime(DATE) != doc["created_at"]:
        raise ArchiveError("E_FORMAT")
    previous = ""
    for item in doc["files"]:
        if not isinstance(item, dict) or set(item) != {"path", "size", "sha256"}:
            raise ArchiveError("E_FORMAT")
        path = item["path"]
        group(path)
        if (path <= previous or type(item["size"]) is not int or
                not 0 <= item["size"] <= MAX_ARCHIVE_BYTES or
                not re.fullmatch("[0-9a-f]{64}", item["sha256"])):
            raise ArchiveError("E_FORMAT")
        previous = path
        item["offset"] = body.tell()
        validate_content(path, body, item["size"])
        if _copy(body, item["size"]) != item["sha256"]:
            raise ArchiveError("E_FORMAT")
    if body.read(1):
        raise ArchiveError("E_FORMAT")
    return doc


class ConfigArchive:
    def __init__(self, root=Path("/")):
        self.root = Path(root)
        self.state = self.root / STATE_DIR.lstrip("/")
        self.pending = self.state / "pending"
        self.prepare = self.state / "prepare"
        self.retired = self.state / "retired"

    def _key(self, *, create=False):
        with directory(self.root, "/etc") as fd:
            if fd is None:
                raise ArchiveError("E_AUTH")
            with regular("machine-id", dir_fd=fd) as source:
                board = source.read(64).strip()
        if not re.fullmatch(b"[0-9a-f]{32}", board):
            raise ArchiveError("E_AUTH")
        key_path = self.state / "key"
        if not key_path.exists():
            if not create:
                raise ArchiveError("E_AUTH")
            tmp = self.state / "key.new"
            tmp.unlink(missing_ok=True)
            with _new(tmp) as out:
                out.write(os.urandom(32))
                _finish(out)
            os.replace(tmp, key_path)
            _sync(self.state)
        with regular(key_path, private=True) as source:
            key = source.read(33)
        if len(key) != 32:
            raise ArchiveError("E_AUTH")
        return key, MAGIC + board

    def _live(self, path, write=None, *, exporting=False):
        folder = path.rpartition("/")[0]
        with directory(self.root, folder) as parent:
            if not exporting and parent is None and folder in (MQTT_TEMPLATES, "/var/lib/sa02m-stand"):
                raise ArchiveError("E_PATH")
            return _snapshot(parent, path, write, exporting=exporting)

    def _inventory(self):
        files = []
        total = 0
        for path in candidates(self.root):
            info = self._live(path, exporting=True)
            if info is None:
                continue
            total += info["size"]
            if total > MAX_ARCHIVE_BYTES or len(files) >= MAX_FILES:
                raise ArchiveError("E_LIMIT")
            files.append({"path": path, "size": info["size"], "sha256": info["sha256"]})
        if not files:
            raise ArchiveError("E_EMPTY")
        return {"files": files, "created_at": datetime.now(timezone.utc).strftime(DATE)}, total

    def _report(self, doc, digest):
        changes, live = [], {}
        total = 0
        groups = set()
        for item in doc["files"]:
            path = item["path"]
            groups.add(group(path))
            old = self._live(path)
            if old is None:
                new_file(self.root, path)  # Check required local service accounts before preview.
            live[path] = old
            if old is None or old["sha256"] != item["sha256"]:
                changes.append(path)
                total += old["size"] if old else 0
                if total > MAX_ARCHIVE_BYTES:
                    raise ArchiveError("E_LIMIT")
        preview_id = hashlib.sha256(digest + _json(live)).hexdigest()
        return {
            "files": len(live), "changed": len(changes), "created_at": doc["created_at"],
            "groups": sorted(groups), "preview_id": preview_id, "changes": changes,
            "reboot_required": any(path not in LIVE_PATHS for path in changes),
        }, live

    @_guard
    def export(self, destination: Path) -> dict:
        destination = Path(destination)
        doc, total = self._inventory()
        raw = _json(doc)
        if (len(raw) > MAX_META or
                total + len(raw) + 4 + len(MAGIC) + NONCE + TAG > MAX_ARCHIVE_BYTES):
            raise ArchiveError("E_LIMIT")
        _space(destination.parent, total + len(raw) + CHUNK)
        key, aad = self._key(create=True)
        nonce = os.urandom(NONCE)
        enc = _cipher(key, nonce, aad)
        digest = hashlib.sha256()
        try:
            out = _new(destination)
        except FileExistsError:
            fd = os.open(destination, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
            info = os.fstat(fd)
            if (not stat.S_ISREG(info.st_mode) or info.st_size or info.st_nlink != 1 or
                    info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o600):
                os.close(fd)
                raise ArchiveError("E_PATH")
            out = os.fdopen(fd, "wb")
        try:
            with out:
                def emit(block):
                    digest.update(block)
                    out.write(block)

                emit(MAGIC + nonce)
                emit(enc.update(struct.pack(">I", len(raw)) + raw))
                for entry in doc["files"]:
                    info = self._live(entry["path"], lambda block: emit(enc.update(block)))
                    if not info or info["sha256"] != entry["sha256"]:
                        raise ArchiveError("E_STALE")
                emit(enc.finalize() + enc.tag)
                _finish(out)
            result, _ = self._report(doc, digest.digest())
            if result["changed"]:
                raise ArchiveError("E_STALE")
            return result
        except BaseException:
            destination.unlink(missing_ok=True)
            raise

    @contextmanager
    def _open(self, path):
        from cryptography.exceptions import InvalidTag
        with regular(path) as source, tempfile.TemporaryFile(dir=self.state) as body:
            size = os.fstat(source.fileno()).st_size
            if size > MAX_ARCHIVE_BYTES:
                raise ArchiveError("E_LIMIT")
            header = _read(source, len(MAGIC) + NONCE)
            length = size - len(header) - TAG
            if not header.startswith(MAGIC) or length < 4:
                raise ArchiveError("E_FORMAT")
            _space(self.state, size)
            key, aad = self._key()
            source.seek(-TAG, os.SEEK_END)
            tag = _read(source, TAG)
            dec = _cipher(key, header[-NONCE:], aad, tag)
            source.seek(len(header))
            digest = hashlib.sha256(header)
            while length:
                block = _read(source, min(length, CHUNK))
                length -= len(block)
                digest.update(block)
                body.write(dec.update(block))
            digest.update(tag)
            try:
                body.write(dec.finalize())
            except InvalidTag:
                raise ArchiveError("E_AUTH") from None
            # Only authenticated bytes can select paths or influence allocation.
            body.seek(0)
            doc = _parse(body)
            report, live = self._report(doc, digest.digest())
            yield report, live, doc["files"], body

    @_guard
    def preview(self, path: Path) -> dict:
        with self._open(path) as (report, *_):
            return report

    def _prepare(self, entries, live, body):
        required = 0
        records = []
        for item in entries:
            path = item["path"]
            old = live[path]
            required += item["size"] + (old["size"] if old else 0) + 8192
            rights = old["rights"] if old else list(new_file(self.root, path))
            new = {"sha256": item["sha256"], "size": item["size"], "rights": rights}
            records.append({"path": path, "old": old, "new": new})
        _space(self.state, required)
        self.prepare.mkdir(0o700)
        for i, (item, record) in enumerate(zip(entries, records)):
            path = item["path"]
            if record["old"]:
                with _new(self.prepare / f"old-{i}") as out:
                    if self._live(path, out.write) != record["old"]:
                        raise ArchiveError("E_STALE")
                    _finish(out)
            body.seek(item["offset"])
            with _new(self.prepare / f"new-{i}") as out:
                if _copy(body, item["size"], out.write) != item["sha256"]:
                    raise ArchiveError("E_FORMAT")
                _finish(out)
        raw = _json(records)
        if len(raw) > 2 * MAX_META:
            raise ArchiveError("E_LIMIT")
        with _new(self.prepare / "journal") as out:
            out.write(raw)
            _finish(out)
        _sync(self.prepare)
        return records

    def _replace(self, parent, leaf, staged, expected):
        # The private stage and destination must share a filesystem. Keep the
        # journal's old inode until rollback, even if the disk becomes full.
        with regular(staged) as source:
            info = os.fstat(source.fileno())
            if (info.st_size != expected["size"] or
                    _copy(source, info.st_size) != expected["sha256"]):
                raise ArchiveError("E_RECOVERY")
            mode, uid, gid = expected["rights"]
            if mode & ~0o664 or uid < 0 or gid < 0:
                raise ArchiveError("E_RECOVERY")
            os.fchown(source.fileno(), uid, gid)
            os.fchmod(source.fileno(), mode)
            os.fsync(source.fileno())
        os.replace(staged, leaf, dst_dir_fd=parent)
        os.fsync(parent)
        _sync(self.pending)

    def _retire(self):
        os.replace(self.pending, self.retired)
        _sync(self.state)
        shutil.rmtree(self.retired)

    def _cleanup(self):
        for leftover in (self.retired, self.prepare):
            if leftover.exists():
                shutil.rmtree(leftover)

    def _rollback(self):
        with regular(self.pending / "journal", private=True) as source:
            raw = source.read(2 * MAX_META + 1)
        if len(raw) > 2 * MAX_META:
            raise ArchiveError("E_RECOVERY")
        records = json.loads(raw)
        if not isinstance(records, list) or not 1 <= len(records) <= MAX_FILES:
            raise ArchiveError("E_RECOVERY")
        for i in reversed(range(len(records))):
            record = records[i]
            path = record["path"]
            group(path)
            if (self.pending / f"new-{i}").exists():
                continue  # No rename yet, leave concurrent writers alone.
            parent, _, leaf = path.rpartition("/")
            with directory(self.root, parent) as fd:
                current = _snapshot(fd, path)
                if current == record["old"]:
                    continue  # Already undone before an interrupted recovery.
                if current != record["new"]:
                    raise ArchiveError("E_RECOVERY")
                if record["old"] is None:
                    os.unlink(leaf, dir_fd=fd)
                    os.fsync(fd)
                else:
                    self._replace(fd, leaf, self.pending / f"old-{i}", record["old"])
        self._retire()

    @_guard
    def recover(self) -> bool:
        # Boot invalidates panel sessions. Reclaim any interrupted transfer.
        for name in ("ticket.json", "preview", "download"):
            (self.state/name).unlink(missing_ok=True)
        self._cleanup()
        if not self.pending.exists():
            return False
        try:
            self._rollback()
        except Exception:
            raise ArchiveError("E_RECOVERY") from None
        return True

    @_guard
    def restore(self, path: Path, expected: str) -> dict:
        with self._open(path) as (report, live, entries, body):
            if (not isinstance(expected, str) or not re.fullmatch("[0-9a-f]{64}", expected)
                    or not hmac.compare_digest(expected, report["preview_id"])):
                raise ArchiveError("E_STALE")
            changes = set(report["changes"])
            if not changes:
                return report
            self._cleanup()
            try:
                records = self._prepare([e for e in entries if e["path"] in changes], live, body)
                if any(self._live(p) != old for p, old in live.items()):
                    raise ArchiveError("E_STALE")
                os.replace(self.prepare, self.pending)
                _sync(self.state)
                for i, record in enumerate(records):
                    target = record["path"]
                    parent, _, leaf = target.rpartition("/")
                    with directory(self.root, parent, create=True) as fd:
                        if _snapshot(fd, target) != record["old"]:
                            raise ArchiveError("E_STALE")
                        self._replace(fd, leaf, self.pending / f"new-{i}", record["new"])
                if any(self._live(r["path"]) != r["new"] for r in records):
                    raise ArchiveError("E_STALE")
                self._retire()
            except Exception:
                if self.pending.exists():
                    try:
                        self._rollback()
                    except Exception:
                        raise ArchiveError("E_RECOVERY") from None
                raise
            finally:
                if self.prepare.exists():
                    shutil.rmtree(self.prepare)
            return report
