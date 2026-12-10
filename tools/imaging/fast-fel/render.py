#!/usr/bin/env python3
"""Render a carrier-specific FEL launcher using trusted build artifacts."""
import argparse
import hashlib
from pathlib import Path


def digest(path):
    checksum = hashlib.sha256()
    with path.open("rb") as source:
        for block in iter(lambda: source.read(1024 * 1024), b""):
            checksum.update(block)
    return checksum.hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--writer", type=Path, required=True)
    parser.add_argument("--manifest", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    template = Path(__file__).with_name("autorun.sh.in").read_bytes()
    for name, path in ((b"WRITER", args.writer), (b"MANIFEST", args.manifest)):
        token = b"@" + name + b"_SHA256@"
        if template.count(token) != 1:
            raise ValueError(f"unexpected template token count for {name.decode()}")
        template = template.replace(token, digest(path).encode("ascii"))
    # Bytes preserve LF on Windows commissioning stations as well as Linux/macOS.
    with args.out.open("xb") as output:
        output.write(template)
    args.out.chmod(0o700)


if __name__ == "__main__":
    main()
