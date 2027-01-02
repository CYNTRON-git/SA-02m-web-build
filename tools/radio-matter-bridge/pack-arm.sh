#!/bin/bash
# Build a separately deployable ARMv7 package. Neither installs nor launches the bridge.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
src="$here/../../opt/sa02m-matter-bridge"
archive=${1:?node-v22.24.0-linux-armv7l.tar.xz}
out=${2:?new destination}
digest=94948a384274ed827f2c4cdb0e1c0a903fea0dd115d3b26b7118d40df06c6eb7
python3 - "$archive" "$digest" <<'PY'
import hashlib,sys
digest=hashlib.sha256()
with open(sys.argv[1],'rb') as f:
    for buf in iter(lambda:f.read(1024*1024),b''):
        digest.update(buf)
if digest.hexdigest()!=sys.argv[2]:
    raise SystemExit('Node archive checksum mismatch')
PY
mkdir "$out"
dir="$(cd "$out" && pwd)/opt/sa02m-matter-bridge"
mkdir -p "$dir"
tar -xJf "$archive" -C "$dir" --strip-components=1 \
    node-v22.24.0-linux-armv7l/bin/node node-v22.24.0-linux-armv7l/LICENSE
cp "$src"/{package.json,package-lock.json,bridge.mjs,model.mjs,attestation.mjs,identity-policy.mjs} "$dir/"
(
    cd "$dir"
    npm ci --ignore-scripts --omit=dev --omit=optional --no-audit --no-fund
)
python3 - "$out" <<'PY'
from pathlib import Path
import hashlib,sys
root=Path(sys.argv[1])
# The destination was created by this invocation. Reject links before
# pruning build-time source maps, type declarations and CJS duplicates.
deps=root/'opt/sa02m-matter-bridge/node_modules'
files=list(deps.rglob('*'))
if any(f.is_symlink() for f in files):
    raise SystemExit('Unexpected symlink')
for f in files:
    parts=f.relative_to(deps).parts
    if f.is_file() and (f.suffix in ('.ts','.mts','.cts','.map') or
                        parts[0]=='@matter' and (parts[2:3]==('src',) or parts[2:4]==('dist','cjs'))):
        f.unlink()
for directory in reversed(sorted(f for f in files if f.is_dir())):
    if not any(directory.iterdir()):
        directory.rmdir()
with (root/'SHA256SUMS').open('x') as manifest:
    for file in sorted(root.rglob('*')):
        if file.is_symlink() or file.suffix=='.node':
            raise SystemExit('Unexpected link or native module')
        if file.is_file() and file!=root/'SHA256SUMS':
            name=file.relative_to(root).as_posix()
            if any(c in name for c in '\r\n'):
                raise SystemExit('Unexpected filename')
            digest=hashlib.sha256()
            with file.open('rb') as f:
                for buf in iter(lambda:f.read(1024*1024),b''):
                    digest.update(buf)
            print(digest.hexdigest(),name,sep='  ',file=manifest)
PY
