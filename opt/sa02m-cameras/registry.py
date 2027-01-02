"""Bounded local camera settings, serialized with firmware updates and factory resets."""
from __future__ import annotations

from contextlib import contextmanager
import fcntl
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import subprocess
import time

import configure
import discover

DIRECTORY = Path("/etc/sa02m-cameras")
LOCK = Path("/var/lib/sa02m-update/update.lock")
RELAY = "mediamtx.yml"
CATALOG = "catalog.json"
PENDING = ".camera-transaction"
TEMP = ".camera-next"
MAX_DISK_BYTES = 65536


class Rejected(Exception):
    def __init__(self, status: int, code: str):
        self.status = status
        self.code = code
        super().__init__(code)


def _encode(obj) -> bytes:
    return (json.dumps(obj, ensure_ascii=False, sort_keys=True) + "\n").encode()


def _trusted_directory(path):
    attrs = path.lstat()
    if (not stat.S_ISDIR(attrs.st_mode) or attrs.st_uid != os.geteuid()
            or attrs.st_mode & 0o022):
        raise ValueError("unsafe directory")


def _regular(fd):
    attrs = os.fstat(fd)
    if (not stat.S_ISREG(attrs.st_mode) or attrs.st_uid != os.geteuid()
            or attrs.st_mode & 0o022 or attrs.st_nlink != 1):
        raise ValueError("unsafe file")
    return stat.S_IMODE(attrs.st_mode)


def _read(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as stream:
        mode = _regular(stream.fileno())
        if mode & (0o007 if path.name == CATALOG else 0o077):
            raise ValueError("private file expected")
        data = stream.read(MAX_DISK_BYTES + 1)
    if len(data) > MAX_DISK_BYTES:
        raise ValueError("file too large")
    return data.decode("utf-8")


@contextmanager
def _locked(path):
    _trusted_directory(path.parent)
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        fd = os.open(path, flags | os.O_CREAT | os.O_EXCL, 0o644)
        created = True
    except FileExistsError:
        fd = os.open(path, flags)
        created = False
    try:
        _regular(fd)
        if created:
            # The updater publishes a PID here for the panel to read. Do not
            # propagate the private settings service's 0077 umask to this file.
            os.fchmod(fd, 0o644)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise Rejected(409, "busy") from exc
        yield
    finally:
        os.close(fd)


def _hosts(directory):
    lines = _read(directory / "allowed-hosts").splitlines()
    if len(lines) > 64 or len(set(lines)) != len(lines):
        raise ValueError("invalid host list")
    return [configure.private_host(host) for host in lines]


def _unpack(files, hosts):
    config = json.loads(files[RELAY], object_pairs_hook=configure.unique_object)
    catalog = json.loads(files[CATALOG], object_pairs_hook=configure.unique_object)
    password = config["authInternalUsers"][0]["pass"]
    if not re.fullmatch(r"[a-f0-9]{64}", password):
        raise ValueError("invalid service credential")
    cameras = []
    for label in catalog["cameras"]:
        if set(label) != {"id", "name", "room"}:
            raise ValueError("invalid catalog")
        cameras.append(dict(label, source=config["paths"][label["id"]]["source"]))
    configure.check_sources(cameras, allow_empty=True)
    if config != configure.relay(cameras, password) or catalog != configure.public_catalog(cameras):
        raise ValueError("unexpected relay policy")
    public = []
    for camera in cameras:
        host = configure.SOURCE.fullmatch(camera["source"])[1]
        path = camera["source"].split(":554", 1)[1]
        public.append(dict(id=camera["id"], name=camera["name"], room=camera["room"], host=host, path=path))
    # The union is a display hint. An installed, auto-detected camera
    # authorizes only its own stream, never another path on the same host.
    known_hosts = set(hosts).union(c["host"] for c in public)
    view = {"cameras": public, "allowed_hosts": sorted(known_hosts)}
    view["revision"] = hashlib.sha256(_encode(view)).hexdigest()
    return view, password


def _submitted(body, view, verified):
    if (not isinstance(body, dict) or set(body) != {"revision", "cameras"}
            or not isinstance(body["revision"], str) or not isinstance(body["cameras"], list)
            or len(body["cameras"]) > configure.MAX_CAMERAS):
        raise Rejected(400, "invalid_settings")
    if body["revision"] != view["revision"]:
        raise Rejected(409, "stale_revision")
    existing = {(cam["host"], cam["path"]) for cam in view["cameras"]}
    cameras = []
    for item in body["cameras"]:
        if (not isinstance(item, dict) or set(item) != {"id", "name", "room", "host", "path"}
                or not all(isinstance(v, str) for v in item.values())):
            raise Rejected(400, "invalid_settings")
        pair = (item["host"], item["path"])
        source = "rtsp://" + item["host"] + ":554" + item["path"]
        if pair not in existing:
            if not discover.validate_host(item["host"]):
                raise Rejected(403, "host_not_allowed")
            if len(source) > 256 or not configure.SOURCE.fullmatch(source):
                raise Rejected(400, "invalid_settings")
            if pair not in verified:
                raise Rejected(403, "host_not_allowed")
        cameras.append(dict(id=item["id"], name=item["name"], room=item["room"], source=source))
    try:
        return configure.check_sources(cameras, allow_empty=True)
    except ValueError as exc:
        raise Rejected(400, "invalid_settings") from exc


def _run(*args, timeout):
    subprocess.run(args, check=True, timeout=timeout, stdin=subprocess.DEVNULL,
                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def _validate(path):
    _run("/opt/sa02m-cameras/mediamtx", "--validate-conf=" + str(path), timeout=4)


def _restart():
    # The unit loads a private credential snapshot. A file watcher on that
    # snapshot cannot observe a replacement of the source file in /etc.
    _run("/usr/bin/systemctl", "restart", "sa02m-cameras.service", timeout=9)
    host, port = configure.relay([], "")["hlsAddress"].split(":")
    end = time.monotonic() + 3
    while True:
        try:
            with socket.create_connection((host, int(port)), timeout=0.3):
                return
        except OSError:
            if time.monotonic() >= end:
                raise
            time.sleep(0.1)


class Registry:
    def __init__(self, directory=DIRECTORY, lock=LOCK):
        self.directory = directory
        self.lock = lock

    def _sync(self):
        fd = os.open(self.directory, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)

    def _replace(self, name, data, validate=False):
        path = self.directory / TEMP
        fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                if name == CATALOG:
                    os.fchown(fd, -1, self.directory.stat().st_gid)
                    os.fchmod(fd, 0o640)
                os.fsync(fd)
            if validate:
                _validate(path)
            os.replace(path, self.directory / name)
            self._sync()
        finally:
            path.unlink(missing_ok=True)

    def _finish(self):
        (self.directory / PENDING).unlink()
        # The catalog and the running relay already agree, and nginx can now
        # serve both. Never begin a rollback without a durable gate.
        try:
            self._sync()
        except OSError as exc:
            raise Rejected(503, "commit_uncertain") from exc

    def _restore(self, previous):
        self._replace(RELAY, previous[RELAY].encode())
        self._replace(CATALOG, previous[CATALOG].encode())
        _restart()
        self._finish()

    def _recover(self, hosts):
        (self.directory / TEMP).unlink(missing_ok=True)
        if (self.directory / PENDING).exists():
            previous = json.loads(_read(self.directory / PENDING), object_pairs_hook=configure.unique_object)
            _unpack(previous, hosts)
            self._restore(previous)

    def recover(self):
        # Do not wait on a deployment holding the update lock on a clean start.
        if (self.directory / PENDING).exists() or (self.directory / TEMP).exists():
            with _locked(self.lock):
                _trusted_directory(self.directory)
                self._recover(_hosts(self.directory))

    def request(self, *, update=False, body=None, discoveries=None, session=None):
        with _locked(self.lock):
            _trusted_directory(self.directory)
            hosts = _hosts(self.directory)
            self._recover(hosts)
            previous = {name: _read(self.directory / name) for name in (RELAY, CATALOG)}
            view, password = _unpack(previous, hosts)
            if not update:
                return view
            verified = discoveries.verified(session) if discoveries is not None else frozenset()
            cameras = _submitted(body, view, verified)
            if body["cameras"] == view["cameras"]:
                return view
            # Invalidate even if the final directory sync is inconclusive.
            if discoveries is not None:
                old = {(c["host"], c["path"]) for c in view["cameras"]}
                discoveries.forget_removed(old - {(c["host"], c["path"]) for c in body["cameras"]})
            config = configure.relay(cameras, password)
            labels = configure.public_catalog(cameras)
            if config == json.loads(previous[RELAY]):
                self._replace(CATALOG, _encode(labels))
            else:
                self._apply(previous, config, labels)
            current = {name: _read(self.directory / name) for name in (RELAY, CATALOG)}
            return _unpack(current, hosts)[0]

    def _apply(self, previous, config, labels):
        # While this durable before-image exists, nginx refuses both the
        # catalog and video. A crash between the two renames is recoverable.
        self._replace(PENDING, _encode(previous))
        try:
            self._replace(RELAY, _encode(config), validate=True)
            _restart()
            self._replace(CATALOG, _encode(labels))
            self._finish()
        except (OSError, subprocess.SubprocessError) as exc:
            try:
                if _read(self.directory / RELAY) == previous[RELAY]:
                    self._finish()
                else:
                    self._restore(previous)
            except (OSError, subprocess.SubprocessError) as rollback:
                raise Rejected(503, "rollback_failed") from rollback
            raise Rejected(503, "apply_failed") from exc
