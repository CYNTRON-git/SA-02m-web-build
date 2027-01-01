#!/bin/bash
set -euo pipefail
cd /trial
tar xf -
tar xf runtime.tar
tar xf nft.tar
/work/profiles/rt/output/host/bin/arm-none-linux-gnueabihf-gcc -Werror -Wall -Os -static -s netprobe.c -o netprobe
mkdir -p root/{bin,etc,lib,root,sys,run,tmp,proc,dev,usr/sbin}
cp -a files/lib/firmware root/lib/
cp -a files/usr/lib/arm-linux-gnueabihf files/usr/lib/ld-linux-armhf.so.3 root/lib/
if [ -d files/lib/arm-linux-gnueabihf ]; then cp -a files/lib/arm-linux-gnueabihf/. root/lib/arm-linux-gnueabihf/; fi
cp files/usr/sbin/{nft,iw,wpa_supplicant,wpa_cli,hostapd,hostapd_cli} files/bin/ip root/usr/sbin/
cp files/usr/bin/busybox root/bin/
ln -s busybox root/bin/sh
cp station.conf *.nft table ap*.conf root/root/
chmod 0600 root/root/*.conf
cp init modes netprobe mac80211_hwsim.ko root/
chmod 0755 root/init
cd root
find . -print0 |LC_ALL=C sort -z |xargs -0 touch -h -t 197001010000.00
find . |LC_ALL=C sort |cpio --reproducible --owner=0:0 -o -H newc |gzip -n
