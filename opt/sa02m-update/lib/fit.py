"""Canonical single-image FIT for the signed SA-02m application update.

Never interpret offsets, names, commands or configuration from a supplied FDT.
The only accepted header is the one reconstructed from the verified package.
"""
from __future__ import annotations

from datetime import datetime, timezone
import hashlib
import os
from pathlib import Path
import stat
import struct
import tarfile
import tempfile

from . import PackageError
from .validate_package import DEFAULT_TRUSTED_KEYS_DIR, check_version_file_match, validate_package

MAGIC = b"\xd0\x0d\xfe\xed"
HEADER_SIZE = 4096
_CHUNK = 256 * 1024
_VERSION = "www/network_config/VERSION"


def _u32(*words: int) -> bytes:
    return struct.pack(f">{len(words)}I", *words)


def _padded(data: bytes) -> bytes:
    return data + bytes(-len(data) % 4)


def _text(value: str) -> bytes:
    if not value.isascii() or "\0" in value or len(value) > 128:
        raise PackageError("E_MANIFEST", "invalid FIT string")
    return value.encode("ascii") + b"\0"


def _header(manifest: dict, size: int, digest: bytes) -> bytes:
    # FDT v17: header, empty reservation map, structure, strings, zero fill.
    # The single external data section begins at the absolute data-position.
    try:
        built = datetime.strptime(manifest["built_at"], "%Y-%m-%dT%H:%M:%SZ")
        timestamp = int(built.replace(tzinfo=timezone.utc).timestamp())
        if not 0 <= timestamp < 2**32:
            raise ValueError
    except (OverflowError, ValueError) as exc:
        raise PackageError("E_MANIFEST", "invalid FIT timestamp") from exc

    names = bytearray()
    offsets = {}

    def node(name, properties=(), children=()):
        body = bytearray(_u32(1) + _padded(_text(name)))  # FDT_BEGIN_NODE
        for key, value in properties:
            if key not in offsets:
                offsets[key] = len(names)
                names.extend(_text(key))
            raw = _text(value) if isinstance(value, str) else value
            body.extend(_u32(3, len(raw), offsets[key]) + _padded(raw))  # FDT_PROP
        for child in children:
            body.extend(child)
        return bytes(body) + _u32(2)  # FDT_END_NODE

    checksum = node("hash-1", [("algo", "sha256"), ("value", digest)])
    image = node("update", [
        ("description", "Signed SA-02m application package"),
        ("type", "firmware"), ("arch", "arm"), ("os", "linux"),
        ("compression", "none"), ("data-position", _u32(HEADER_SIZE)),
        ("data-size", _u32(size)),
    ], [checksum])
    config = node("conf-1", [("description", "SA-02m A40i"), ("firmware", "update")])
    tree = node("", [
        ("description", "SA-02m application update v1"),
        ("compatible", "cyntron,sa02m-update-v1"), ("#address-cells", _u32(1)),
        ("timestamp", _u32(timestamp)), ("firmware-version", manifest["version"]),
        ("sa02m,product", manifest["product"]), ("sa02m,model", manifest["model"]),
        ("sa02m,arch", manifest["arch"]), ("sa02m,commit", manifest["repo_commit"]),
        ("sa02m,min-version", manifest["min_version"]),
        ("sa02m,min-updater", manifest["min_updater"]),
        ("sa02m,key-id", manifest["signing_key_id"]),
    ], [node("images", children=[image]),
        node("configurations", [("default", "conf-1")], [config])]) + _u32(9)  # FDT_END
    tree_start = 40 + 16
    header = MAGIC + _u32(HEADER_SIZE, tree_start, tree_start + len(tree), 40,
                          17, 16, 0, len(names), len(tree))
    result = header + bytes(16) + tree + names
    if len(result) > HEADER_SIZE:
        raise PackageError("E_MANIFEST", "FIT metadata too large")
    return result.ljust(HEADER_SIZE, b"\0")


def _open(path: Path):
    # Both upload and download use private staging. Avoid following a final
    # symlink or blocking on a special file even when invoked from the CLI.
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        os.close(fd)
        raise PackageError("E_UPLOAD", "expected a regular update file")
    return os.fdopen(fd, "rb")


def is_fit(path: Path) -> bool:
    """Routing hint only, including when the upload is still named .partial."""
    with _open(path) as src:
        return src.read(len(MAGIC)) == MAGIC


def _copy_package(path: Path, staged: Path, *, wrapped: bool):
    # Import on demand so the multipart receiver can route to this module.
    from .upload_receive import DEFAULT_MAX_FILE

    with _open(path) as src:
        total = os.fstat(src.fileno()).st_size
        size = total - (HEADER_SIZE if wrapped else 0)
        if size <= 0 or size + HEADER_SIZE > DEFAULT_MAX_FILE:
            raise PackageError("E_UPLOAD", "FIT exceeds size limit or has no payload")
        supplied = src.read(HEADER_SIZE) if wrapped else b""
        if wrapped and not supplied.startswith(MAGIC + _u32(HEADER_SIZE)):
            raise PackageError("E_MANIFEST", "expected an SA-02m application FIT")
        sha = hashlib.sha256()
        with staged.open("xb") as out:
            os.fchmod(out.fileno(), 0o600)
            while chunk := src.read(_CHUNK):
                if out.tell() + len(chunk) > size:
                    raise PackageError("E_UPLOAD", "update grew while reading")
                out.write(chunk)
                sha.update(chunk)
            if out.tell() != size:
                raise PackageError("E_UPLOAD", "short update read")
            out.flush()
            os.fsync(out.fileno())
    return supplied, size, sha.digest()


def _check_version(package: Path, manifest: dict) -> None:
    # validate_package checks VERSION upon extraction. The FIT inspector also
    # needs the same check without extracting a full overlay into board RAM.
    with tarfile.open(package, "r:") as outer:
        payload = next(m for m in outer if m.name.removeprefix("./") == "payload.tar.gz")
        with outer.extractfile(payload) as stream, tarfile.open(fileobj=stream, mode="r|gz") as inner:
            for item in inner:
                if item.name.removeprefix("./") == _VERSION:
                    if not item.isreg() or item.size > 4096:
                        break
                    with inner.extractfile(item) as version:
                        check_version_file_match(manifest, version.read().decode("utf-8"))
                    return
    raise PackageError("E_COMPAT", "missing or invalid payload VERSION")


def _publish(staged: Path, destination: Path) -> None:
    # Staging lives on the destination filesystem. Never replace a previous
    # package or follow an existing link, including a concurrent creation.
    os.link(staged, destination)
    fd = os.open(destination.parent, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _check_application_scope(manifest: dict) -> None:
    """Reject prebuilt installer-only changes before creating an application FIT."""
    paths = [entry["dst"] for entry in manifest["deploy"]] + manifest["delete"]
    for path in paths:
        dst = Path(path).as_posix()
        if dst in ("/opt/sa02m-export", "/opt/sa02m-matter-bridge", "/etc/tmpfiles.d/sa02m-pmg24.conf",
                   "/opt/sa02m-usb", "/usr/local/sbin/sa02m-recovery", "/etc/udev/rules.d/80-sa02m-usb-ssh.rules",
                   "/opt/sa02m-radio", "/opt/sa02m-wifi5", "/etc/udev/rules.d/79-sa02m-wifi5.rules",
                   "/etc/udev/rules.d/78-sa02m-radio.rules") or dst.startswith((
            "/opt/sa02m-export/", "/opt/sa02m-matter-bridge/", "/etc/systemd/system/sa02m-export.",
            "/etc/systemd/system/sa02m-matter-lan.", "/opt/sa02m-usb/", "/etc/systemd/system/sa02m-usb-ssh.",
            "/opt/sa02m-wifi5/", "/etc/systemd/system/sa02m-wifi5.",
            "/opt/sa02m-radio/", "/opt/sa02m-radio-", "/etc/systemd/system/sa02m-radio.",
            "/etc/systemd/system/sa02m-radio@", "/etc/systemd/system/sa02m-radio-",
        )):
            raise PackageError("E_COMPAT", "radio installation requires the complete ARM bundle")
    services = manifest["services"]
    units = set(services["health"]["units_active"])
    for action in ("enable", "stop_before_apply", "restart", "restart_if_active", "restart_if_changed"):
        units.update(services.get(action) or ())
    if any(name in ("sa02m-export", "sa02m-matter-lan", "sa02m-radio", "sa02m-wifi5", "sa02m-usb-ssh") or name.startswith(("sa02m-export.", "sa02m-matter-lan.", "sa02m-usb-ssh.", "sa02m-wifi5.", "sa02m-radio.", "sa02m-radio@", "sa02m-radio-"))
           for name in units):
        raise PackageError("E_COMPAT", "radio unit policy belongs to the ARM installer")


def _process(source, *, wrapped, destination, **validator_options):
    target = Path(destination) if destination is not None else None
    if target is not None and (target.exists() or target.is_symlink()):
        raise FileExistsError(f"output must be new: {target}")
    with tempfile.TemporaryDirectory(prefix=".sa02m-fit-", dir=target.parent if target else None) as tmp:
        package = Path(tmp) / "update.sa02m"
        supplied, size, digest = _copy_package(source, package, wrapped=wrapped)
        try:
            info = validate_package(package, **validator_options)
            manifest = info["manifest"]
            if not info["signature_ok"] or info["signature_key"] != manifest["signing_key_id"]:
                raise PackageError("E_SIG", "unexpected package signing key")
            if not wrapped:
                _check_application_scope(manifest)
            expected = _header(manifest, size, digest)
            if wrapped and supplied != expected:
                raise PackageError("E_HASH", "FIT metadata or package digest mismatch")
            _check_version(package, manifest)
        except (tarfile.TarError, EOFError, UnicodeError, StopIteration) as exc:
            raise PackageError("E_TAR", "invalid signed package data") from exc

        sha = hashlib.sha256(expected)
        if wrapped:
            with package.open("rb") as src:
                while chunk := src.read(_CHUNK):
                    sha.update(chunk)
            if target is not None:
                _publish(package, target)
        else:
            image = Path(tmp) / "release.fit"
            with package.open("rb") as src, image.open("xb") as out:
                out.write(expected)
                while chunk := src.read(_CHUNK):
                    sha.update(chunk)
                    out.write(chunk)
                out.flush()
                os.fsync(out.fileno())
            _publish(image, target)
        return dict(info, fit_sha256=sha.hexdigest(), fit_size=HEADER_SIZE + size,
                    package_sha256=digest.hex(), package_size=size)


def build_fit(package: Path, destination: Path, *, trusted_keys_dir=DEFAULT_TRUSTED_KEYS_DIR) -> dict:
    """Write one reproducible FIT from a verified, signed application package."""
    return _process(package, wrapped=False, destination=destination, trusted_keys_dir=trusted_keys_dir)


def validate_fit(path: Path, *, package_out=None, trusted_keys_dir=DEFAULT_TRUSTED_KEYS_DIR,
                 installed_version=None, runner_version=None, check_compat=False) -> dict:
    """Check the complete FIT and optionally publish the unchanged inner package."""
    return _process(path, wrapped=True, destination=package_out, trusted_keys_dir=trusted_keys_dir,
                    installed_version=installed_version, runner_version=runner_version,
                    check_compat=check_compat)
