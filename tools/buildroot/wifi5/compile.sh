#!/bin/bash
# Rebuild external USB drivers only. Existing radio2 kernel options and zImage
# stay immutable. Run only in the pinned offline builder, see build.py.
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
mkdir -p patches linux obj in drivers out/modules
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
for flag in USB WIRELESS WLAN CFG80211 MAC80211 PAGE_POOL FW_LOADER MODULES; do
  grep -qx "CONFIG_$flag=y" /trial/obj/.config
done
cp /trial/in/Module.symvers /trial/obj/
# Build exactly the source files shipped with the LTS. No changes to global
# CONFIG or networking ABI, no unrelated chipset options, no forced loading.
cp -R drivers/net/wireless/mediatek/mt76 /trial/drivers/
cp -R drivers/net/wireless/ath /trial/drivers/
flags=(MT76_CORE MT76_USB MT76x02_LIB MT76x02_USB MT76x0_COMMON MT76x2_COMMON MT76x0U MT76x2U ATH_COMMON ATH9K_HW ATH9K_COMMON ATH9K_HTC)
{
 echo 'obj-m += mt76/ ath/'
 echo 'subdir-ccflags-y += -DCONFIG_WLAN_VENDOR_MEDIATEK=1 -DCONFIG_WLAN_VENDOR_ATH=1'
 for flag in "${flags[@]}"; do
  echo "subdir-ccflags-y += -DCONFIG_${flag}_MODULE=1"
  opts+=("CONFIG_${flag}=m")
 done
} > /trial/drivers/Makefile
make -j2 "${opts[@]}" M=/trial/drivers modules
cmp /trial/obj/.config /trial/in/kernel.config
cd /trial
cp drivers/Module.symvers out/wifi.symvers
cp in/build-id.txt in/release out/
for mod in $(find drivers -type f -name '*.ko' |sort); do
  file="out/modules/${mod##*/}"
  "${CROSS_COMPILE}strip" --strip-debug "$mod" -o "$file"
  modinfo -F vermagic "$file" |grep -F "$release "
  readelf -h "$file"|grep -E 'Machine:[[:space:]]+ARM$'
done
cd out
test "$(find modules -name '*.ko'|wc -l)" -eq 12
for mod in modules/*.ko;do
  echo "${mod##*/}"
  modinfo "$mod" |grep -E '^(name|firmware|depends|alias|vermagic):' || exit 1
done > metadata.txt
sha256sum modules/*.ko wifi.symvers metadata.txt build-id.txt release > SHA256SUMS
sha256sum -c SHA256SUMS
# Separate simulator module. It is never copied into a target package.
if [ "${2:-}" = qa ]; then
  cd /trial/linux
  mkdir -p /trial/sim /trial/out/qa
  cp drivers/net/wireless/mac80211_hwsim.{c,h} /trial/sim/
  echo 'obj-m += mac80211_hwsim.o' >/trial/sim/Makefile
  make -j2 O=/trial/obj LOCALVERSION="$suffix" M=/trial/sim modules
  "${CROSS_COMPILE}strip" --strip-debug /trial/sim/mac80211_hwsim.ko -o /trial/out/qa/mac80211_hwsim.ko
  cd /trial/out
  sha256sum qa/mac80211_hwsim.ko >qa/sim.sha256
fi
files=(modules SHA256SUMS wifi.symvers metadata.txt build-id.txt release)
if [[ ${2:-} == qa ]]; then files+=(qa); fi
tar --sort=name --mtime=@0 --numeric-owner --owner=0 --group=0 -cf - "${files[@]}" >&3
