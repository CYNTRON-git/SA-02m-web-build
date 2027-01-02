#!/usr/bin/env python3
"""Prepare the optional serial-only flasher wheels beside the normal radio vendor/."""
import argparse
import hashlib
import io
from pathlib import Path, PurePosixPath
import re
import stat
import tempfile
import urllib.request
import zipfile

LOCK = Path(__file__).with_name("wheels.lock")


def prepare(target, cache=None):
    """Build a fresh offline tree. Never merge with or overwrite an older install."""
    destination = target / "pmg24-vendor"
    if destination.is_symlink() or destination.exists():
        raise FileExistsError(destination)
    target.mkdir(parents=True, exist_ok=True)
    sources = LOCK.read_text("ascii").splitlines()
    with tempfile.TemporaryDirectory(dir=target) as folder:
        tree = Path(folder) / "staging"
        for row in sources:
            digest, url = row.split()
            if not url.startswith("https://files.pythonhosted.org/packages/"):
                raise ValueError("unexpected wheel source")
            name = url.rsplit("/", 1)[-1]
            if not re.fullmatch(r"[A-Za-z0-9_+.\-]+-py3-none-any\.whl", name):
                raise ValueError("only universal Python wheels are admitted")
            local = cache / name if cache else None
            if local and local.is_file():
                data = local.read_bytes()
            else:
                with urllib.request.urlopen(url, timeout=60) as stream:
                    data = stream.read(4 * 1024 * 1024)
            if hashlib.sha256(data).hexdigest() != digest:
                raise ValueError("wheel checksum mismatch: " + name)
            with zipfile.ZipFile(io.BytesIO(data)) as wheel:
                # Only its Python library is required. Never deploy the standalone readelf utility.
                members = [e for e in wheel.infolist() if e.filename != "pyelftools-0.33.data/scripts/readelf.py"]
                for entry in members:
                    path = PurePosixPath(entry.filename)
                    if (path.is_absolute() or ".." in path.parts or "\\" in entry.filename
                            or entry.filename.endswith(".pth") or ".data/" in entry.filename
                            or stat.S_ISLNK(entry.external_attr >> 16)):
                        raise ValueError("unreviewed wheel member")
                wheel.extractall(tree, members)
        (tree / "pmg24-ready").write_text(hashlib.sha256(LOCK.read_bytes()).hexdigest() + "\n", "ascii")
        tree.rename(destination)
    return len(sources)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("destination", type=Path)
    parser.add_argument("--cache", type=Path)
    args = parser.parse_args()
    print(prepare(args.destination, args.cache), "verified PMG24 wheels")
