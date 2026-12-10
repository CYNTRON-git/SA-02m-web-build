#!/usr/bin/env python3
"""Pack the approved SA-02m R2 image without changing its sector layout."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import tempfile
import zlib


IMAGE_BYTES = 7818182656
IMAGE_SHA = "c14f0b2cdf28c68ef7e7e83e00f8bdb7e1905cdb5cbc1c36625ac7893e9e787b"
CHUNK_BYTES = 2 * 1024 * 1024


def pack(image, output):
    if image.stat().st_size != IMAGE_BYTES:
        raise ValueError("unexpected image size")
    output.mkdir(parents=True, exist_ok=True)
    if any(output.iterdir()):
        raise ValueError("output directory must be empty")

    whole = hashlib.sha256()
    zero = bytes(CHUNK_BYTES)
    chunks = []
    with tempfile.TemporaryDirectory(dir=output) as scratch:
        payload = Path(scratch) / "payload"
        manifest = Path(scratch) / "manifest"
        with image.open("rb") as src, payload.open("xb") as dst:
            while raw := src.read(CHUNK_BYTES):
                whole.update(raw)
                if raw == zero[:len(raw)]:
                    chunks.append({"kind": "zero"})
                    continue
                packed = zlib.compress(raw, level=6)
                kind = "zlib"
                if len(packed) >= len(raw):
                    kind, packed = "raw", raw
                raw_sha = hashlib.sha256(raw).hexdigest()
                chunks.append({"kind": kind, "size": len(packed),
                               "packed": hashlib.sha256(packed).hexdigest(),
                               "raw": raw_sha})
                dst.write(packed)
        if whole.hexdigest() != IMAGE_SHA:
            raise ValueError("source does not match the approved R2 image")
        doc = {"format": 1, "bytes": IMAGE_BYTES, "image": IMAGE_SHA,
               "chunk_bytes": CHUNK_BYTES, "chunks": chunks}
        manifest.write_bytes(json.dumps(doc, separators=(",", ":")).encode() + b"\n")
        print(f"image: {IMAGE_BYTES} bytes / {IMAGE_SHA}")
        print(f"payload: {payload.stat().st_size} bytes, "
              f"{sum(c['kind'] != 'zero' for c in chunks)}/{len(chunks)} data chunks")
        print(f"manifest: {hashlib.sha256(manifest.read_bytes()).hexdigest()}")
        os.rename(payload, output / "payload")
        os.rename(manifest, output / "manifest")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image", type=Path)
    parser.add_argument("output", type=Path)
    args = parser.parse_args()
    pack(args.image, args.output)
