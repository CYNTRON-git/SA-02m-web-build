#!/usr/bin/env python3
"""Compare Home, Modbus/MQTT bridge and MAC/MPLC files in a signed FIT or offline FULL with source bytes."""
from __future__ import annotations

import argparse
from contextlib import ExitStack
import json
import os
from pathlib import Path, PurePosixPath
import re
import runpy
import shutil
import stat
import subprocess
import sys
import tarfile
import tempfile

ROOT = Path(__file__).resolve().parents[2]
TRUSTED_KEYS = ROOT / "etc/sa02m-update/trusted-keys"
sys.path.insert(0, str(ROOT / "opt/sa02m-update"))
from lib import PackageError, validate_package as package  # noqa: E402
from lib.fit import validate_fit  # noqa: E402

# Keep the expected live locations independent of the candidate's deploy map.
_DIRECT = (
    "opt/sa02m-alice/sa02m_alice/client/auto_provision.py",
    "opt/sa02m-alice/sa02m_alice/client/converters.py",
    "opt/sa02m-alice/sa02m_alice/client/device_registry.py",
    "opt/sa02m-alice/sa02m_alice/client/main.py",
    "opt/sa02m-alice/sa02m_alice/client/state_sender.py",
    "opt/sa02m-rules/sa02m_rules/engine.py",
    "opt/sa02m-rules/sa02m_rules/logic_templates.py",
    "opt/sa02m-modbus-mqtt/bridge_mr02m.py",
    "opt/sa02m-modbus-mqtt/bridge_dtv_ce.py",
    "opt/sa02m-update/lib/config_archive_policy.py",
    "etc/systemd/system/sa02m-iface-canonical-retry.service",
)
VERSION = "www/network_config/VERSION"
REQUIRED = {
    **{src: ("/" + src, "0644") for src in _DIRECT},
    **package._MAC_INPUTS,
    "usr/local/sbin/sa02m-eth-early.sh": ("/usr/local/sbin/sa02m-eth-early.sh", "0755"),
    "etc/systemd/sa02m-eth-early.service": ("/etc/systemd/system/sa02m-eth-early.service", "0644"),
    "etc/sa02m-update-runner.sh": ("/usr/local/libexec/sa02m-update-runner", "0755"),
    "etc/fix-eth.sh": ("/usr/local/bin/fix-eth.sh", "0755"),
    "etc/sa02m-iface-conf-write.sh": ("/usr/local/sbin/sa02m-iface-conf-write.sh", "0755"),
    "etc/sa02m-restore-backup.sh": ("/usr/local/sbin/sa02m-restore-backup.sh", "0755"),
    "etc/sa02m-web-backup.sh": ("/usr/local/sbin/sa02m-web-backup.sh", "0755"),
    "etc/sa02m-factory-reset-runner.sh": ("/usr/local/libexec/sa02m-factory-reset-runner", "0755"),
    VERSION: ("/var/www/network_config/VERSION", "0644"),
}


def _read(root: Path, name: str, size: int | None = None) -> bytes:
    """Do not follow a link out of an extracted root, including in a parent directory."""
    parts = PurePosixPath(name.lstrip("/")).parts
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
    try:
        with ExitStack() as stack:
            parent = os.open(root, flags | os.O_DIRECTORY)
            stack.callback(os.close, parent)
            for index, part in enumerate(parts):
                # A case-insensitive host must not turn MAIN.py into a Linux main.py.
                if part not in os.listdir(parent):
                    raise ValueError(f"missing exact path {name} under {root}")
                if index == len(parts) - 1:
                    break
                parent = os.open(part, flags | os.O_DIRECTORY, dir_fd=parent)
                stack.callback(os.close, parent)
            with os.fdopen(os.open(parts[-1], flags, dir_fd=parent), "rb") as stream:
                info = os.fstat(stream.fileno())
                if not stat.S_ISREG(info.st_mode) or not info.st_size:
                    raise ValueError(f"expected a nonempty regular file: {name}")
                if size is not None and info.st_size != size:
                    raise ValueError(f"size mismatch: {name}")
                return stream.read(info.st_size + 1)
    except OSError as exc:
        raise ValueError(f"cannot read {name} under {root}: {exc.strerror}") from exc


def _compare(source_root, read_delivery, version=None) -> list[str]:
    checked = []
    for src, (dst, _) in REQUIRED.items():
        expected = _read(source_root, src)
        if read_delivery(src, dst, len(expected)) != expected:
            raise ValueError(f"content mismatch: {src} -> {dst}")
        if src == VERSION and version is not None:
            # health_check strips CR and takes the first strictly numeric
            # version line. The FIT inspector also accepts surrounding spaces.
            got = re.search(rb"^[0-9]+(?:\.[0-9]+){1,3}$", expected.replace(b"\r", b""), re.M)
            if not got or got[0].decode("ascii") != version:
                raise ValueError("VERSION does not match the runner health check")
        checked.append(dst)
    return checked


def _check_deploy(manifest: dict) -> None:
    if manifest["services"]["health"]["version_file"] != REQUIRED[VERSION][0]:
        raise ValueError("health check must read the deployed VERSION")
    deleted = {PurePosixPath(path) for path in manifest["delete"]}
    for src, (dst, mode) in REQUIRED.items():
        entries = [item for item in manifest["deploy"]
                   if PurePosixPath(item["src"]) == PurePosixPath(src)
                   or PurePosixPath(item["dst"]) == PurePosixPath(dst)]
        owner = "www-data:www-data" if src == VERSION else "root:root"
        if entries != [dict(src=src, dst=dst, mode=mode, owner=owner)]:
            raise ValueError(f"missing, ambiguous or incorrect deployment: {src} -> {dst}")
        if deleted.intersection((PurePosixPath(dst), *PurePosixPath(dst).parents)):
            raise ValueError(f"deployment conflicts with delete: {dst}")


def _check_migration(manifest: dict, overlay: Path) -> None:
    # The device validator owns both the applicable version and the descriptor.
    try:
        expected = package.mac_pin_descriptor(manifest, overlay)
    except PackageError as exc:
        if exc.code == "E_COMPAT" and not manifest["migrations"]:
            return
        raise
    if manifest["migrations"] != [expected]:
        raise ValueError("missing or incorrect MAC pin migration")


def _stage_selected(verified: Path, overlay: Path) -> None:
    # Extract only exact Linux names. On a case-insensitive host a later MAIN.py
    # could overwrite a stale main.py during extraction of the entire package.
    with tarfile.open(verified, "r:") as outer:
        payload = next(item for item in outer if item.name.removeprefix("./") == "payload.tar.gz")
        with outer.extractfile(payload) as data, tarfile.open(fileobj=data, mode="r|gz") as inner:
            for item in inner:
                name = item.name.removeprefix("./")
                src = str(PurePosixPath(name))
                if src not in REQUIRED:
                    continue
                target = overlay / src
                if name != src or not item.isreg() or target.exists():
                    raise ValueError(f"invalid or ambiguous signed payload path: {src}")
                target.parent.mkdir(parents=True, exist_ok=True)
                with inner.extractfile(item) as stream, target.open("xb") as output:
                    shutil.copyfileobj(stream, output)


def verify_fit(path: Path, source_root: Path = ROOT, *, trusted_keys_dir: Path = TRUSTED_KEYS) -> list[str]:
    with tempfile.TemporaryDirectory(prefix="sa02m-delivery-") as tmp:
        verified = Path(tmp) / "verified.sa02m"
        info = validate_fit(path, package_out=verified, trusted_keys_dir=trusted_keys_dir)
        overlay = Path(tmp) / "overlay"
        _check_deploy(info["manifest"])
        _stage_selected(verified, overlay)
        checked = _compare(source_root, lambda src, dst, size: _read(overlay, src, size), info["manifest"]["version"])
        _check_migration(info["manifest"], overlay)
        return checked


def verify_full_root(path: Path, source_root: Path = ROOT) -> list[str]:
    if path.resolve() == Path("/"):
        raise ValueError("expected an offline FULL root")
    return _compare(source_root, lambda src, dst, size: _read(path, dst, size))


def verify_full_image(path: Path, source_root: Path = ROOT) -> list[str]:
    """Read an uncompressed eMMC image through debugfs without mounting or copying it."""
    path = path.absolute()
    if "?" in str(path) or not stat.S_ISREG(path.lstat().st_mode):
        raise ValueError("expected a regular raw FULL image without debugfs options")
    imaging = runpy.run_path(str(ROOT / "tools/imaging/assemble-sealed-fel.py"))
    p1, p2 = imaging["read_mbr"](path)[:2]
    if (p1[0] not in (11, 12) or p1[1] < 1 or p1[2] < 1 or p2[0] != 131
            or p2[1] < p1[1] + p1[2] or p2[2] < 1 or (p2[1] + p2[2]) * 512 > path.stat().st_size):
        raise ValueError("expected FAT p1 and Linux p2 inside the FULL image")
    disk = f"{path}?offset={p2[1] * 512}"

    def debugfs(command):
        return subprocess.check_output(["debugfs", "-R", command, disk], stderr=subprocess.PIPE,
                                       env=dict(os.environ, LC_ALL="C"), timeout=30)

    # debugfs can return zero even for an unreadable filesystem or a missing inode.
    stats = debugfs("stats")
    blocks = re.search(rb"^Block count:\s+(\d+)", stats, re.M)
    block_size = re.search(rb"^Block size:\s+(\d+)", stats, re.M)
    if not blocks or not block_size or int(blocks[1]) * int(block_size[1]) > p2[2] * 512:
        raise ValueError("cannot verify the FULL filesystem within p2")

    directories = set()

    def read_image(src, dst, size):
        for parent in reversed(PurePosixPath(dst).parents):
            if parent not in directories:
                if b"Type: directory" not in debugfs(f"stat {parent}"):
                    raise ValueError(f"missing or invalid directory for {dst}")
                directories.add(parent)
        info = debugfs("stat " + dst)
        if b"Type: regular" not in info or not re.search(rb"\bSize:\s+" + str(size).encode() + rb"\b", info):
            raise ValueError(f"missing, invalid or wrong size: {dst}")
        return debugfs("cat " + dst)

    return _compare(source_root, read_image)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source-root", type=Path, default=ROOT, help="reference tree (default: this checkout)")
    parser.add_argument("--fit", type=Path, help="signed SA-02m application FIT")
    full = parser.add_mutually_exclusive_group()
    full.add_argument("--full-root", type=Path, help="extracted offline FULL root")
    full.add_argument("--full-image", type=Path, help="raw FULL sdcard.img (requires debugfs)")
    args = parser.parse_args(argv)
    if not (args.fit or args.full_root or args.full_image):
        parser.error("provide --fit, --full-root or --full-image")
    checked = {}
    try:
        if args.fit:
            checked["fit"] = verify_fit(args.fit, args.source_root, trusted_keys_dir=TRUSTED_KEYS)
        if args.full_root:
            checked["full_root"] = verify_full_root(args.full_root, args.source_root)
        if args.full_image:
            checked["full_image"] = verify_full_image(args.full_image, args.source_root)
    except (PackageError, OSError, ValueError, tarfile.TarError, EOFError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"Delivery check failed: {exc}\n")
    print(json.dumps(checked, indent=2))
    return 0


if __name__ == "__main__":
    sys.exit(main())
