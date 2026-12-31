#!/bin/bash
# Run only inside the pinned build image. All sources are input-only.
set -euo pipefail
profile=$1
case "$profile" in
    rt) suffix=-sa02m-radio2; release=6.1.193-rt72-sa02m-radio2 ;;
    smp) suffix=-sa02m-radio2-smp; release=6.1.193-sa02m-radio2-smp ;;
    *) exit 2 ;;
esac
export LC_ALL=C ARCH=arm HOSTCC=gcc
export KBUILD_BUILD_USER=cyntron KBUILD_BUILD_HOST=radio-lts
export KBUILD_BUILD_TIMESTAMP='Thu Dec 31 00:00:00 UTC 2026' KBUILD_BUILD_VERSION=1
host=/work/profiles/$profile/output/host
export CROSS_COMPILE=$host/bin/arm-none-linux-gnueabihf-
src=/trial/linux
obj=/trial/obj
inputs=/inputs/lts-trial
radio=/inputs/radio-lts
mkdir -p /trial/patches "$src" "$obj" /trial/install
cd /trial/patches
cat > /trial/linux.tar.xz
ln -s /trial/linux.tar.xz /linux.tar.xz
for patch in "$inputs"/*.patch.gz; do
    gzip -dc "$patch" > "$(basename "$patch" .gz)"
done
sha256sum --strict -c "$inputs/source.sha256"
(cd "$host" && sha256sum --strict -c "$inputs/toolchain.sha256")
tar -xJf /linux.tar.xz --strip-components=1 -C "$src"
cd "$src"
git apply /trial/patches/01-starterkit.patch
git apply /trial/patches/02-sunxi-audio.patch
if [[ $profile == rt ]]; then git apply /trial/patches/03-rt72.patch; fi
sha256sum crypto/{af_alg,algif_aead,algif_skcipher}.c drivers/bluetooth/{btusb,btrtl}.c > /out/source-evidence.sha256
cp "/work/profiles/$profile/output/build/linux-custom/.config" "$obj/.config"
opts=(O="$obj" LOCALVERSION="$suffix")
# Merge once and require convergence. A dependency silently removed by Kconfig
# is a failed build even if zImage could still be produced.
sed -E 's/^CONFIG_(.*)=n$/# CONFIG_\1 is not set/' "$radio/required.config" > /trial/additions
scripts/kconfig/merge_config.sh -m -O "$obj" "$obj/.config" /trial/additions
make "${opts[@]}" olddefconfig
cp "$obj/.config" /out/kernel.config
make "${opts[@]}" olddefconfig
cmp "$obj/.config" /out/kernel.config
bash "$radio/check.sh" "$profile" "$obj/.config"
make -j3 "${opts[@]}" zImage modules
test "$(cat "$obj/include/config/kernel.release")" = "$release"
bash "$radio/check.sh" "$profile" "$obj/include/config/auto.conf"
make -j3 "${opts[@]}" INSTALL_MOD_PATH=/trial/install INSTALL_MOD_STRIP=1 modules_install
cd "$obj"
cp arch/arm/boot/zImage Module.symvers System.map /out/
readelf -n vmlinux | grep 'Build ID' > /out/build-id.txt
moddir="lib/modules/$release"
depmod -b /trial/install -F System.map "$release"
for mod in cp210x ftdi_sio ch341 cdc_acm usbserial option wireguard; do
    modinfo -b /trial/install -k "$release" -F vermagic "$mod" | grep -F "$release "
done
tar --sort=name --mtime=@0 --numeric-owner --owner=0 --group=0 \
    --exclude="$moddir/build" --exclude="$moddir/source" \
    -C /trial/install -cf - "$moddir" | gzip -n > "/out/modules-$release.tar.gz"
"${CROSS_COMPILE}gcc" -Wall -Wextra -Werror -Os -static -s "-DEXPECT_RELEASE=\"$release\"" \
    -o /trial/passive-init "$inputs/passive.c"
touch -d @0 /trial/passive-init
{
    for name in proc dev sys; do echo "dir /$name 0555 0 0"; done
    echo 'nod /dev/console 0600 0 0 c 5 1'
    echo 'file /init /trial/passive-init 0755 0 0'
} > /trial/passive.list
usr/gen_init_cpio -t 0 /trial/passive.list | gzip -n > /out/passive.cpio.gz
cd /out
echo "$release" >release
sha256sum zImage kernel.config Module.symvers System.map build-id.txt release passive.cpio.gz \
    modules-*.tar.gz source-evidence.sha256 >SHA256SUMS
sha256sum -c SHA256SUMS
