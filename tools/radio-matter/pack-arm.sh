#!/bin/bash
# Build a userspace add-on from the pinned official Node.js tarball and npm lock.
# This never installs anything on a device.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
archive=${1:?official node-v22.24.0-linux-armv7l.tar.xz}
dest=${2:?new directory}
test ! -e "$dest" && test ! -L "$dest" || exit 1
digest=94948a384274ed827f2c4cdb0e1c0a903fea0dd115d3b26b7118d40df06c6eb7
python3 - "$archive" "$digest" <<'PY'
import hashlib, pathlib, sys
if hashlib.sha256(pathlib.Path(sys.argv[1]).read_bytes()).hexdigest() != sys.argv[2]:
    raise SystemExit("Wrong Node.js tarball")
PY
mkdir -p "$dest"/{opt/sa02m-matter,units}
dest=$(cd "$dest" && pwd)
target="$dest/opt/sa02m-matter"
tar -xJf "$archive" -C "$target" --strip-components=1 \
    node-v22.24.0-linux-armv7l/bin/node node-v22.24.0-linux-armv7l/LICENSE
cp "$here"/package{,-lock}.json "$target/"
cp "$here"/sa02m-matter*.service "$here"/sa02m-matter*.socket "$dest/units/"
cp "$here"/matter_admin.py "$target/"
(
    cd "$target"
    npm ci --ignore-scripts --omit=dev --omit=optional --no-audit --no-fund
)
python3.12 - "$dest" <<'PY'
from pathlib import Path
import hashlib, sys
root = Path(sys.argv[1])
with (root / "SHA256SUMS").open("x") as manifest:
    for file in sorted(root.rglob("*")):
        if file.is_symlink():
            file.resolve(strict=True).relative_to(root)
        if file.is_file() and file != root / "SHA256SUMS":
            rel = file.relative_to(root).as_posix()
            if file.suffix == ".node" or any(c in rel for c in "\r\n"):
                raise SystemExit("Unexpected platform module or path")
            with file.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            print(digest, rel, sep="  ", file=manifest)
PY
