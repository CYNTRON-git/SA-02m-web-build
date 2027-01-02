#!/bin/bash
# Offline build against the unmodified, pinned radio2 kernel ABI.
set -euo pipefail
exec 3>&1
exec 1>&2
profile=$1
case "$profile" in
  rt) suffix=-sa02m-radio2; release=6.1.193-rt72-sa02m-radio2 ;;
  smp) suffix=-sa02m-radio2-smp; release=6.1.193-sa02m-radio2-smp ;;
  *) exit 2 ;;
esac
export LC_ALL=C ARCH=arm HOSTCC=gcc
export KBUILD_BUILD_USER=cyntron KBUILD_BUILD_HOST=radio-lts KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP='Thu Dec 31 00:00:00 UTC 2026'
host=/work/profiles/$profile/output/host
export CROSS_COMPILE=$host/bin/arm-none-linux-gnueabihf-
inputs=/inputs/lts-trial
radio=/inputs/radio-lts
cd /trial
mkdir -p patches linux obj in queue out
tar -xf - -C in
(cd in && sha256sum --strict --ignore-missing -c "$radio/$profile.output.sha256")
test "$(cat in/release)" = "$release"
ln -s /trial/in/linux.tar.xz /linux.tar.xz
cd patches
for patch in "$inputs"/*.patch.gz; do gzip -dc "$patch" >"$(basename "$patch" .gz)"; done
sha256sum --strict -c "$inputs/source.sha256"
(cd "$host" && sha256sum --strict -c "$inputs/toolchain.sha256")
cd /trial/linux
tar xJf /linux.tar.xz --strip-components=1
git apply /trial/patches/01-starterkit.patch
git apply /trial/patches/02-sunxi-audio.patch
if [[ $profile == rt ]]; then git apply /trial/patches/03-rt72.patch; fi
cp /trial/in/kernel.config /trial/obj/.config
opts=(O=/trial/obj LOCALVERSION="$suffix")
make -j2 "${opts[@]}" olddefconfig
make -j2 "${opts[@]}" modules_prepare
cmp /trial/obj/.config /trial/in/kernel.config
test "$(cat /trial/obj/include/config/kernel.release)" = "$release"
for flag in NETFILTER NETFILTER_NETLINK NETFILTER_XTABLES NF_TABLES IPV6 MODULES; do
  grep -qx "CONFIG_$flag=y" /trial/obj/.config
done
cp /trial/in/Module.symvers /trial/obj/
grep -i queue net/netfilter/Makefile
ln -s /trial/linux/net/bridge /trial/bridge
cp net/netfilter/{nfnetlink_queue.c,xt_NFQUEUE.c,nft_queue.c} /trial/queue/
cp net/netfilter/*.h /trial/queue/
{
    echo 'obj-m += nfnetlink_queue.o xt_NFQUEUE.o nft_queue.o'
    if test -f /trial/queue/nfnetlink_queue_core.c; then
        echo 'nfnetlink_queue-y := nfnetlink_queue_core.o'
    fi
    echo 'ccflags-y += -DCONFIG_NETFILTER_NETLINK_QUEUE_MODULE=1 -DCONFIG_NETFILTER_XT_TARGET_NFQUEUE_MODULE=1 -DCONFIG_NFT_QUEUE_MODULE=1'
} > /trial/queue/Makefile
make -j2 "${opts[@]}" M=/trial/queue modules
cmp /trial/obj/.config /trial/in/kernel.config
cd /trial
cp in/build-id.txt in/release out/
for name in nfnetlink_queue xt_NFQUEUE nft_queue; do
    "${CROSS_COMPILE}strip" --strip-debug "queue/$name.ko" -o "out/$name.ko"
    modinfo -F vermagic "out/$name.ko" |grep -F "$release "
    readelf -h "out/$name.ko"|grep -E 'Machine:[[:space:]]+ARM$'
done
cd out
for mod in *.ko; do
    modinfo "$mod" |grep -E '^(name|license|depends|alias|vermagic):'
done > metadata.txt
sha256sum -- *.ko metadata.txt build-id.txt release > SHA256SUMS
sha256sum -c SHA256SUMS
tar --sort=name --mtime=@0 --numeric-owner --owner=0 --group=0 -cf - -- *.ko SHA256SUMS metadata.txt build-id.txt release >&3
