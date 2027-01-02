#!/bin/bash
set -euo pipefail
cd /trial
tar xf -
tar xf runtime.tar
tar xf nft.tar
tar xf dhcp.tar
mkdir -p root/{bin,etc,lib,root,sys,run,tmp,proc,dev,usr/bin,usr/sbin,opt/sa02m-radio,var/lib,usr/lib}
cp -a files/usr/lib/arm-linux-gnueabihf files/usr/lib/ld-linux-armhf.so.3 root/lib/
if [ -d files/lib/arm-linux-gnueabihf ]; then cp -a files/lib/arm-linux-gnueabihf/. root/lib/arm-linux-gnueabihf/; fi
cp files/usr/sbin/nft files/bin/ip root/usr/sbin/
cp files/usr/bin/busybox root/bin/
ln -s busybox root/bin/sh
cp init root/
chmod 0755 root/init
cp -a files/usr/lib/python3.12 root/usr/lib/
cp files/usr/bin/python3.12 root/usr/bin/
mkdir -p root/mnt root/etc/network/interfaces.d
cp -R lab/. root/mnt/
tar xf thread-libs.tar -C root

echo 'root:x:0:0:root:/root:/bin/sh' >root/etc/passwd
echo 'root:x:0:' >root/etc/group
echo 'sa02m-radio:x:400:' >>root/etc/group
ln -s /run root/var/run
cd root
find . -print0 |LC_ALL=C sort -z |xargs -0 touch -h -t 197001010000.00
find . |LC_ALL=C sort |cpio --reproducible --owner=0:0 -o -H newc |gzip -n
