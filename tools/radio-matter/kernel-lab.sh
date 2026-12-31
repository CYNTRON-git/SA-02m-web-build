#!/bin/bash
# Create a private ARM initramfs; arguments: deps, Node and libs, output, optional module directory.
set -euo pipefail
here=$(cd "$(dirname "$0")" && pwd)
deps=$(cd "${1:?path to node_modules}" && pwd)
arm=$(cd "${2:?path to Node and ARM sysroot}" && pwd)
out=${3:?new initramfs}
test ! -e "$out"
flags=('--exclude=*.map')
if [[ $(uname) == Darwin ]]; then flags+=(--no-xattrs); fi
if [[ -n "${4:-}" ]]; then flags+=(-C "$4" ipv6.ko tun.ko); fi
export COPYFILE_DISABLE=1
tar -cf - --exclude='*.ts' --exclude='*/dist/cjs*' "${flags[@]}" \
    -C "$here" kernel-init.c kernel-probe.mjs fixture.mjs \
    -C "$arm" arm-libs.tar node-v22.24.0-linux-armv7l/bin/node -C "$deps" node_modules \
  | docker run -i --rm --platform linux/amd64 --network none --tmpfs /lab:size=540m,exec \
      -v cyntron-sa-bsp-work:/work:ro cyntron-build:sa-bsp-ubuntu22 bash -euc '
cd /lab
tar -xf -
mkdir -p root/{lab,lib,tmp,dev,sys,proc,etc,run}
mv node_modules node-v22.24.0-linux-armv7l/bin/node kernel-probe.mjs fixture.mjs root/lab
tar -C root -xf arm-libs.tar
find root/lib -type f -name "*.a" -delete
if test -f tun.ko; then mv tun.ko ipv6.ko root; fi
echo "root:x:0:0:Guest:/lab:/bin/false" >root/etc/passwd
echo "root:x:0:" >root/etc/group
echo "127.0.0.1 localhost" >root/etc/hosts
cc=/work/profiles/rt/output/host/opt/ext-toolchain/bin/arm-none-linux-gnueabihf-gcc
"$cc" -O2 -static -s -Wall -Wextra -Werror kernel-init.c -o root/init
cd root
find . -exec touch -h -d @0 {} +
find . -print0 | LC_ALL=C sort -z | cpio --null --reproducible -o -Hnewc | gzip -1n
' >"$out"
gzip -t "$out"
