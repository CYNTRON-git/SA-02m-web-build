#!/bin/bash
# Fail closed if invoked outside the systemd sandbox.
set -euo pipefail
export PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
test "$(id -u)" = 0
test "$(readlink /proc/self/ns/net)" != "$(readlink /proc/1/ns/net)"
test "$(readlink /proc/self/ns/mnt)" != "$(readlink /proc/1/ns/mnt)"
test ! -e /sys/class/net/eth0
test ! -e /sys/class/net/eth1
test "$(ip -o link show |wc -l)" = 1
test -z "$(nft list tables)"
test ! -e /dev/ttyS0
test ! -e /dev/mmcblk2
test -z "$(find /dev -maxdepth 1 \( -name 'ttyUSB*' -o -name 'ttyACM*' \) -print -quit)"
if [ -f /mnt/ot-daemon ];then test -c /dev/net/tun;fi
cd /mnt
sha256sum --quiet --strict -c LAB.sha256
mount --make-rprivate /
for dir in /run /var/lib /etc/network/interfaces.d; do
  dev_before=$(stat -c %d "$dir")
  mount -t tmpfs -o mode=0755,size=5M,nosuid,nodev,noexec tmpfs "$dir"
  test "$(stat --file-system -c %T "$dir")" = tmpfs
  test "$(stat -c %d "$dir")" != "$dev_before"
  test "$(stat -c %u:%g:%a "$dir")" = 0:0:755
done
cd /run
exec /usr/bin/python3.12 -IBu /mnt/lan_lab.py
