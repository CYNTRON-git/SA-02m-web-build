#!/bin/sh
set -eu
test "$$" = 1
export PATH=/usr/sbin:/bin:/usr/bin:/sbin LC_ALL=C
/bin/busybox --install -s /bin
trap 'reboot -f' EXIT
mount -t proc proc /proc
mount -t sysfs sys /sys
mount -t devtmpfs dev /dev
mkdir -p /dev/pts
mount -t devpts devpts /dev/pts
ln -s /proc/self/fd/0 /dev/stdin
for dir in /run /var/lib /etc/network/interfaces.d;do mount -t tmpfs -o mode=0755 tmpfs "$dir";done
grep -aq 'sa_ot_lan_qa=1' /proc/cmdline
echo "KERNEL $(uname -r)"
for x in 0 1; do
 if test -e /sys/class/net/eth$x; then /usr/sbin/ip link set eth$x down; /usr/sbin/ip link set eth$x name phy$x; fi
done
cd /run
python3.12 -IBu /mnt/lan_lab.py
echo LAB_FULL_PASS
