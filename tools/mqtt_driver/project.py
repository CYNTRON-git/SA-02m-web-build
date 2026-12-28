#!/usr/bin/env python3
"""Offline source project for the SA-02m Modbus/MQTT driver."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import io
import json
import os
import re
import subprocess
import sys
import tarfile
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
BASE = Path("opt/sa02m-modbus-mqtt")
TOOLS = Path("tools/mqtt_driver")
LOCK = TOOLS / "snapshot.json"
TESTS = (
    "bridge_meta", "meta_blob", "pub_error_stale", "template_poller",
    "wb_factory_catalog", "wb_profile_runtime", "wb_dali", "fmb_wire_wb",
    "fmb_template_wire", "fmb_event_parsers", "port_cycle",
)
SHARED = (
    "sa02m-carel/sa02m_carel", "sa02m-led/sa02m_led",
    "sa02m-spodes/sa02m_spodes", "sa02m-port-coordinator/sa02m_ports",
)
EXTERNAL = BASE / "devices_tables.py"


def digest(data):
    return hashlib.sha256(data).hexdigest()


def version_key(version):
    if not isinstance(version, str) or not re.fullmatch(r"(?:0|[1-9][0-9]*)(?:\.(?:0|[1-9][0-9]*)){3}", version):
        raise ValueError("expected four numeric version fields")
    return tuple(map(int, version.split(".")))


def read(root, name):
    path = root / name
    if any((root / part).is_symlink() for part in (name, *name.parents)):
        raise ValueError(f"symlink in MQTT source: {name}")
    if not path.is_file():
        raise ValueError(f"missing MQTT source: {name}")
    return path.read_bytes()


def inventory(root, *, overlay=False):
    # Only fixed paths and narrow source globs can become import targets.
    # No paths from an external manifest are followed.
    names = {BASE / f for f in ("modbus_mqtt_bridge.py", "mqtt_bus_scan.py",
                                 "wb_profile.py", "wb_profiles.json", "templates/README.md")}
    board_modules = {"sa02m_telemetry.py", "mqtt_live_snapshot.py",
                     "mqtt_monitor_poll.py", "mqtt_monitor_stream.py"}
    names.update(file.relative_to(root) for file in (root / BASE).glob("*.py")
                 if file.name not in board_modules and file.name != EXTERNAL.name)
    names.update(BASE / "tests" / f"test_{name}.py" for name in TESTS)
    imports = {EXTERNAL}
    for directory, pattern, target in [
        (BASE / "templates", "*.json", names),
        *((Path("opt") / path, "*.py", imports) for path in SHARED),
    ]:
        paths = list((root / directory).glob(pattern))
        if not paths:
            raise ValueError(f"empty MQTT source directory: {directory}")
        target.update(path.relative_to(root) for path in paths)
    if not overlay:
        imports.update(TOOLS / name for name in ("project.py", "test_project.py"))
        imports.update(Path("tools/wb_profiles") / name for name in ("products.json", "selection.json"))
    files = {p.as_posix(): read(root, p) for p in sorted(names | imports)}
    if not overlay:
        # The parent project's README stays in place on import.
        manual = TOOLS / "README.md"
        files["README.md"] = read(root, manual if (root / manual).exists() else Path("README.md"))
    return files


def manifest(version, files):
    version_key(version)
    obj = {"project": "sa02m-modbus-mqtt", "version": version,
           "sha256": {path: digest(data) for path, data in files.items()}}
    return (json.dumps(obj, indent=2, sort_keys=True) + "\n").encode()


def check(root, *, overlay=False):
    lock = read(ROOT if overlay else root, LOCK)
    meta = json.loads(lock)
    files = inventory(root, overlay=overlay)
    expected = meta["sha256"]
    if overlay:
        expected = {p: sha for p, sha in expected.items() if p.startswith("opt/")}
    for path in sorted(set(expected) | set(files)):
        if path not in files or digest(files[path]) != expected.get(path):
            raise ValueError(f"MQTT driver snapshot mismatch: {path}")
    if not overlay:
        if manifest(meta["version"], files) != lock:
            raise ValueError("invalid MQTT driver lock")
        files[LOCK.as_posix()] = lock
    return files


def verify_package(overlay, deploy):
    check(ROOT)
    files = check(overlay, overlay=True)
    remaining = set(files)
    for item in deploy:
        path = item["src"]
        if path in files or item["dst"].lstrip("/") in files:
            if path not in remaining or item["dst"] != "/" + path:
                raise ValueError(f"unexpected MQTT deployment: {path}")
            remaining.remove(path)
    if remaining:
        raise ValueError(f"missing MQTT deployment: {min(remaining)}")


def replace(root, name, data):
    path = root / name
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        f.write(data)
    os.chmod(f.name, path.stat().st_mode & 0o777)
    os.replace(f.name, path)


def freeze(root, version):
    previous = json.loads(read(root, LOCK))
    if version_key(version) <= version_key(previous["version"]):
        raise ValueError("the driver version must increase")
    files = inventory(root)
    if set(files) != set(previous["sha256"]):
        raise ValueError("change the reviewed source inventory and installer together")
    replace(root, LOCK, manifest(version, files))


def import_project(root, source, sha256):
    current, candidate = check(root), check(source)
    lock = LOCK.as_posix()
    if digest(candidate[lock]) != sha256:
        raise ValueError("unexpected MQTT lock SHA-256")
    if candidate == current:
        return
    if version_key(json.loads(candidate[lock])["version"]) <= version_key(json.loads(current[lock])["version"]):
        raise ValueError("driver rollback or changed release")
    if set(current) != set(candidate):
        raise ValueError("driver file set changed")
    changed = [p for p in current if p != lock and current[p] != candidate[p]]
    for p in changed:
        if BASE not in Path(p).parents or Path(p) == EXTERNAL:
            raise ValueError(f"shared dependency must be reviewed in SA-02m: {p}")
    # Switch the lock last. An interrupted import cannot pass the packer.
    for path in changed + [lock]:
        replace(root, path, candidate[path])
    check(root)


def write_tree(files, dest):
    dest.mkdir()
    for path, data in files.items():
        target = dest / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def export(root, dest):
    write_tree(check(root), dest)


def archive(files):
    sink = io.BytesIO()
    with gzip.GzipFile(fileobj=sink, mode="wb", mtime=0) as stream:
        with tarfile.open(fileobj=stream, mode="w") as tar:
            for path, data in sorted(files.items()):
                info = tarfile.TarInfo(path)
                info.size = len(data)
                tar.addfile(info, io.BytesIO(data))
    return sink.getvalue()


def test(files):
    for path, data in files.items():
        if path.endswith(".py"):
            compile(data, path, "exec")
        elif path.endswith(".json"):
            json.loads(data)
    with tempfile.TemporaryDirectory() as tmp:
        dest = Path(tmp) / "driver"
        write_tree(files, dest)
        subprocess.run([sys.executable, "-I", "-S", "-B", "-m", "unittest",
                        "discover", "-s", str(BASE / "tests")], cwd=dest, check=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="cmd", required=True)
    commands.add_parser("check")
    commands.add_parser("test")
    commands.add_parser("export").add_argument("dest", type=Path)
    commands.add_parser("build").add_argument("dest", type=Path)
    commands.add_parser("freeze").add_argument("version")
    incoming = commands.add_parser("import")
    incoming.add_argument("source", type=Path)
    incoming.add_argument("--sha256", required=True)
    args = parser.parse_args()
    if args.cmd == "import":
        import_project(ROOT, args.source, args.sha256)
    elif args.cmd == "freeze":
        freeze(ROOT, args.version)
    files = check(ROOT)
    lock = files[LOCK.as_posix()]
    print(f"sa02m-modbus-mqtt {json.loads(lock)['version']} lock SHA-256 {digest(lock)}")
    if args.cmd in ("build", "test"):
        test(files)
    if args.cmd == "export":
        write_tree(files, args.dest)
    if args.cmd == "build":
        data = archive(files)
        with args.dest.open("xb") as out:
            out.write(data)
        print(f"{args.dest} SHA-256 {digest(data)}")


if __name__ == "__main__":
    try:
        main()
    except (OSError, KeyError, TypeError, ValueError, subprocess.CalledProcessError) as exc:
        sys.exit(f"MQTT driver: {exc}")
