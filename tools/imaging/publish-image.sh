#!/bin/bash
# SA-02m — publish make-image artifact as stand current.img.xz
set -euo pipefail
LC_ALL=C

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
IMAGES_DIR="${IMAGES_DIR:-$SCRIPT_DIR/stand-data/images}"

usage() {
    cat <<'EOF'
Usage:
  publish-image.sh --image PATH [--dest DIR]

Copies shrunk .img.xz + .sha256 into stand images dir as:
  current.img.xz
  current.img.xz.sha256

Also keeps a dated copy of the source basename.

Example:
  ./publish-image.sh --image ./out/sa02m-1eth-v1.0.0-shrunk.img.xz
EOF
}

IMAGE=""
DEST="$IMAGES_DIR"

while [ $# -gt 0 ]; do
    case "$1" in
        --image) IMAGE="$2"; shift 2 ;;
        --dest)  DEST="$2"; shift 2 ;;
        -h|--help) usage; exit 0 ;;
        *) echo "unknown: $1" >&2; usage; exit 2 ;;
    esac
done

[ -n "$IMAGE" ] || { echo "ERROR: --image required" >&2; usage; exit 2; }
[ -f "$IMAGE" ] || { echo "ERROR: not found: $IMAGE" >&2; exit 1; }

case "$IMAGE" in
    *.img.xz) ;;
    *) echo "ERROR: expected *.img.xz (not raw 3–4G .img)" >&2; exit 1 ;;
esac

SHA_FILE="${IMAGE}.sha256"
BASE="$(basename "$IMAGE")"
private=$(mktemp -d "${TMPDIR:-/tmp}/sa02m-publish.XXXXXXXX")
stage=''
trap 'rm -rf -- "$private"; if [ -n "$stage" ]; then rm -rf -- "$stage"; fi' EXIT
cp -- "$IMAGE" "$private/$BASE"
python3 -I -B "$SCRIPT_DIR/release_ticket_scan.py" --image "$private/$BASE"
SHA=$(sha256sum < "$private/$BASE" | awk '{print $1}')
if [ -f "$SHA_FILE" ]; then
    expected=$(awk 'NR == 1 {print $1}' "$SHA_FILE")
    [ "$expected" = "$SHA" ] || { echo 'ERROR: image checksum mismatch' >&2; exit 1; }
else
    printf '%s  %s\n' "$SHA" "$BASE" > "$SHA_FILE"
fi

# Publish the exact private copy that was inspected, including its dated name.
mkdir -p "$DEST"
stage=$(mktemp -d "$DEST/.publish-image.XXXXXXXX")
cp -- "$private/$BASE" "$stage/$BASE"
published_sha=$(sha256sum < "$stage/$BASE" | awk '{print $1}')
[ "$SHA" = "$published_sha" ] || { echo 'ERROR: staged image checksum mismatch' >&2; exit 1; }
cp -- "$stage/$BASE" "$stage/current-copy"
printf '%s  %s\n' "$SHA" "$BASE" > "$stage/dated.sha256"
printf '%s  current.img.xz\n' "$SHA" > "$stage/current.sha256"
mv -f "$stage/$BASE" "$DEST/$BASE"
mv -f "$stage/dated.sha256" "$DEST/${BASE}.sha256"
mv -f "$stage/current-copy" "$DEST/current.img.xz"
mv -f "$stage/current.sha256" "$DEST/current.img.xz.sha256"

# Symlink convenience (may fail on FAT dest — ignore)
ln -sfn "$BASE" "$DEST/current.img.xz.link" 2>/dev/null || true

echo "PUBLISHED: $DEST/current.img.xz"
echo "  sha256: $SHA"
echo "  source copy: $DEST/$BASE"
ls -lh "$DEST/current.img.xz" "$DEST/current.img.xz.sha256"
