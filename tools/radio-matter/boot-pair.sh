#!/bin/bash
# Consume only the two verified board kernels and one private, diskless fixture.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
pair=$(cd "${1:?kernel output containing rt and smp}" && pwd)
dtb=${2:?test dtb}
initramfs=${3:?fixture cpio.gz}
out=${4:?new result directory}
test ! -e "$out" && test ! -L "$out" || exit 1
mkdir -p "$out"
out=$(cd "$out" && pwd)
for profile in rt smp; do
    (cd "$pair/$profile" && shasum -a 256 -c SHA256SUMS) >"$out/$profile.manifest.log"
    shasum -a 256 "$pair/$profile/zImage" "$dtb" "$initramfs" >"$out/$profile.inputs.sha256"
    "$here/boot.sh" "$pair/$profile/zImage" "$dtb" "$initramfs" "$out/$profile.log" lamp 512
    grep -F "Linux $(cat "$pair/$profile/release") armv7l" "$out/$profile.log"
    grep -F 'MemTotal:' "$out/$profile.log"
done
