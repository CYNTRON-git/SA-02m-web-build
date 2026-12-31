#!/usr/bin/env python3
"""Validate the complete Matter runtime and normalize numeric owners for armhf."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import tarfile


def package(folder, output):
    root = folder.resolve(strict=True)
    manifest = root / "SHA256SUMS"
    expected = {}
    for line in manifest.read_text().splitlines():
        digest, name = line.split("  ", 1)
        if name in expected:
            raise ValueError("duplicate entry")
        expected[name] = digest
    expected["SHA256SUMS"] = hashlib.sha256(manifest.read_bytes()).hexdigest()
    members = {}
    for path in sorted(root.rglob("*")):
        name = path.relative_to(root).as_posix()
        if path.is_symlink():
            if path.readlink().is_absolute():
                raise ValueError("absolute link")
            path.resolve(strict=True).relative_to(root)
        if path.is_file():
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if expected.get(name) != digest:
                raise ValueError("manifest mismatch")
            members[name] = digest
        elif path.is_symlink() or not path.is_dir():
            raise ValueError("invalid package file")
    if members != expected:
        raise ValueError("missing package files")
    with output.open("xb") as stream, gzip.GzipFile(fileobj=stream, filename="", mtime=0,
                                                    mode="wb", compresslevel=5) as packed:
        with tarfile.open(fileobj=packed, mode="w") as tar:
            for path in sorted(root.rglob("*")):
                name = path.relative_to(root).as_posix()
                if name not in members and not path.is_dir():
                    raise ValueError("unexpected file")
                info = tar.gettarinfo(str(path), name)
                info.uid = info.gid = info.mtime = 0
                info.uname = info.gname = "root"
                info.pax_headers.clear()
                if info.issym():
                    info.mode = 0o777
                else:
                    info.mode = 0o755 if info.isdir() or os.access(path, os.X_OK) else 0o644
                if info.isreg():
                    with path.open("rb") as src:
                        tar.addfile(info, src)
                elif info.isdir() or info.issym():
                    tar.addfile(info)
                else:
                    raise ValueError("unexpected archive type")
    with output.open("rb") as stream:
        digest = hashlib.file_digest(stream, "sha256").hexdigest()
    output.with_name(output.name + ".sha256").write_text(f"{digest}  {output.name}\n")
    print("Verified", len(members)-1, "payload files. SHA-256", digest)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("folder", type=Path)
    parser.add_argument("output", type=Path)
    options = parser.parse_args()
    package(options.folder, options.output)
