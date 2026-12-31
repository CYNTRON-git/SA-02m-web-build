#!/bin/bash
# Invoked by run.py in a clean, offline BSP container.
set -euo pipefail
profile=$1
release=$2
id=$3
case "$profile" in smp|rt) ;; *) exit 2;; esac
[[ "$id" =~ ^[a-f0-9]{40}$ && "$release" =~ ^[a-z0-9.-]+$ ]] || exit 2
cc=/work/profiles/$profile/output/host/opt/ext-toolchain/bin/arm-none-linux-gnueabihf-gcc
mkdir -p /tmp/root/{dev,sys,proc,etc,run/mesh,lib,usr/bin,var/lib/dbus,tmp}
cd /tmp/root
tar --no-same-owner -xf /inputs/runtime.tar
sha256sum --strict -c /inputs/runtime.sha256
for file in /inputs/{bluez-meshd,libell0}_*.deb; do dpkg-deb -x "$file" /tmp/bluetooth; done
cp /tmp/bluetooth/usr/libexec/bluetooth/bluetooth-meshd .
cp -L /tmp/bluetooth/usr/lib/arm-linux-gnueabihf/libell.so.0 lib/
cp /scripts/dbus.conf .
# D-Bus state is synthetic and private to this diskless guest.
echo 'root:x:0:0:QEMU:/:/bin/false' > etc/passwd
echo 'root:x:0:' > etc/group
echo 'd82303a401ab496daba43c7b148ca070' > etc/machine-id
cp etc/machine-id var/lib/dbus/machine-id
cp /inputs/*.ko .
for ko in *.ko; do
    [[ $(modinfo -F vermagic "$ko" | cut -d' ' -f1) == "$release" ]] || exit 1
    readelf -h "$ko" | grep -E 'Machine: +ARM$' >/dev/null
done
gzip -n -f -9 </inputs/kernel.config >config.gz
"$cc" -O2 -Wall -Wextra -Werror -static -s "-DEXPECT_RELEASE=\"$release\"" \
    "-DEXPECT_ID=\"$id\"" -I/inputs /scripts/init.c -o init
if [[ -f /inputs/ot-rcp ]]; then
    mkdir -p mesh tools
    ln -s /bluetooth-meshd mesh/bluetooth-meshd
    cp /tmp/bluetooth/usr/bin/mesh-cfgtest tools/
    tar --no-same-owner -xf /inputs/thread-libs.tar
    sha256sum --strict -c /inputs/thread-libs.sha256
    install -m 0755 /inputs/{ot-rcp,ot-daemon,ot-ctl} .
    "$cc" -O2 -Wall -Wextra -Werror -static -s /scripts/thread.c -o thread-test
fi
find . -exec touch -h -d @0 {} +
find . -print0 | LC_ALL=C sort -z | cpio --null --reproducible -o -Hnewc | gzip -n >/test.cpio.gz
