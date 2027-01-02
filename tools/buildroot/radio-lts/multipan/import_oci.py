#!/usr/bin/env python3
"""Read only pinned ARMv7 layers from an administrator-supplied OCI layout."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import stat
import struct
import sys
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parents[3]/"opt/sa02m-radio"))
from multipan_bundle import LAYERS, MANIFEST
from multipan_host import PROGRAMS


def check(ok, message):
    if not ok:
        raise ValueError(message)


def verified(path, size, sha):
    st = path.lstat()
    check(stat.S_ISREG(st.st_mode) and st.st_size == size, "invalid size or path")
    with path.open("rb") as src:
        check(hashlib.file_digest(src, "sha256").hexdigest() == sha, "digest mismatch")


def check_elf(data):
    check(data[:7] == b"\x7fELF\x01\x01\x01" and len(data) >= 52, "not ELF32 little-endian")
    check(struct.unpack_from("<H", data, 18)[0] == 40 and
          struct.unpack_from("<I", data, 36)[0] & 0x400, "not ARM hard-float")


def inspect(oci, target=None):
    folder = oci / "blobs/sha256"
    ref = folder / MANIFEST
    verified(ref, 2961, MANIFEST)
    manifest = json.loads(ref.read_bytes())
    indexed = {(r["digest"], r["size"]) for r in manifest["layers"]}
    for sha, size, files in LAYERS:
        path = folder / sha
        check(("sha256:" + sha, size) in indexed, "layer not referenced")
        verified(path, size, sha)
        todo = {key:(dest, digest) for key,dest,digest in files}
        with tarfile.open(path, mode="r|gz") as archive:
            for member in archive:
                if member.name not in todo:
                    continue
                name, expected = todo.pop(member.name)
                check(member.isreg() and 0 < member.size <= 8 * 1024 * 1024, "unexpected member")
                with archive.extractfile(member) as f:
                    data = f.read(member.size + 1)
                check(hashlib.sha256(data).hexdigest() == expected, "invalid " + name)
                if name in PROGRAMS or ".so" in name:
                    check_elf(data)
                if target is not None:
                    with (target / name).open("xb") as out:
                        out.write(data)
                    (target / name).chmod(0o755 if name in PROGRAMS else 0o644)
                print("OK", name, len(data), expected)
        check(not todo, "missing required member")


def build(oci, out):
    check(not out.exists() and not out.is_symlink() and out.parent.resolve() == out.parent,
          "expected a new path in a real directory")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        root = Path(tmp)/"overlay"
        dest = root/"opt/sa02m-multipan"
        dest.mkdir(parents=True)
        inspect(oci, dest)
        unit = root/"etc/systemd/system/sa02m-thread.service.d/40-multipan.conf"
        unit.parent.mkdir(parents=True)
        shutil.copyfile(HERE / unit.name, unit)
        for path in root.rglob("*"):
            if path.is_dir():
                path.chmod(0o755)
        root.chmod(0o755)
        root.rename(out)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("layout", type=Path)
    parser.add_argument("--out", type=Path, help="Optional new offline overlay for licensed use")
    args = parser.parse_args()
    if args.out:
        build(args.layout, args.out.absolute())
    else:
        inspect(args.layout)
