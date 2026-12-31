#!/usr/bin/env bash
# Cross-build missing USB serial modules from an already built SA RT tree.
# Does not install, sign or load code on a target.
set -euo pipefail
export LC_ALL=C

fail() { echo "USB modules: $*" >&2; exit 1; }
[[ $# == 2 ]] || fail "usage: $0 BUILDROOT_OUTPUT NEW_OUTPUT_DIR"
output=$(realpath -e "$1")
dest=$(realpath -m "$2")
[[ ! -e $dest && ! -L $2 && -d $(dirname "$dest") ]] || fail "use a fresh destination"
kernel="$output/build/linux-custom"
cross="${CROSS_COMPILE:-$output/host/opt/ext-toolchain/bin/arm-none-linux-gnueabihf-}"
release=6.1.0-rc6-rt4
magic="$release SMP preempt_rt mod_unload ARMv7 p2v8"
drivers=(cp210x ch341 ftdi_sio)
aliases=(10C4pEA60 1A86p7523 0403p6001)
cd "$kernel"
[[ $(cat include/config/kernel.release) == "$release" ]] || fail "wrong kernel release"
for setting in ARM=y SMP=y PREEMPT_RT=y MODULES=y MODULE_UNLOAD=y USB_SERIAL=m; do
    grep -Fxq "CONFIG_$setting" .config || fail "expected CONFIG_$setting"
    grep -Fxq "CONFIG_$setting" include/config/auto.conf || fail "stale auto.conf"
done
grep -Fxq '# CONFIG_MODULE_SIG is not set' .config || fail "use the signed kernel build"
grep -Fwq usb_serial_register_drivers Module.symvers || fail "missing USB exports"
compiler=$("${cross}gcc" --version | head -n1)
grep -Fq "$compiler" include/generated/compile.h || fail "wrong compiler"

scratch=$(mktemp -d)
trap 'rm -rf -- "$scratch"' EXIT
bundle="$scratch/bundle"
mkdir "$bundle"
src=(drivers/usb/serial/{cp210x.c,ch341.c,ftdi_sio.c,ftdi_sio.h,ftdi_sio_ids.h})
cp "${src[@]}" "$scratch/"
printf 'obj-m += %s.o\n' "${drivers[@]}" > "$scratch/Kbuild"
make -C "$kernel" ARCH=arm CROSS_COMPILE="$cross" M="$scratch" modules
for i in "${!drivers[@]}"; do
    mod=${drivers[i]}
    ko="$bundle/$mod.ko"
    "${cross}strip" --strip-debug -o "$ko" "$scratch/$mod.ko"
    [[ $(modinfo -F vermagic "$ko" | sed 's/ *$//') == "$magic" ]] || fail "$mod vermagic"
    [[ $(modinfo -F depends "$ko") == usbserial ]] || fail "$mod dependencies"
    [[ $(modinfo -F name "$ko") == "$mod" ]] || fail "$mod name"
    modinfo -F alias "$ko" | grep -F "usb:v${aliases[i]}d" >/dev/null || fail "$mod aliases"
    "${cross}readelf" -h "$ko" | grep -E 'Machine: +ARM$' >/dev/null || fail "$mod architecture"
    # Even when modpost only warns, reject any symbol missing from this build.
    "${cross}nm" -u "$ko" | awk 'NR==FNR{exports[$2]=1;next}
        $1=="U" && !($2 in exports){print "unknown symbol", $2;failed=1}
        END{exit failed}' Module.symvers -
done
sha256sum .config Module.symvers include/generated/compile.h "${src[@]}" > "$bundle/inputs.sha256"
# Match the target USB core file byte-for-byte, not just its version string.
core="lib/modules/$release/kernel/drivers/usb/serial/usbserial.ko"
"${cross}strip" --strip-debug -o "$scratch/usbserial.ko" drivers/usb/serial/usbserial.ko
cmp "$scratch/usbserial.ko" "$output/target/$core" || fail "foreign target USB core"
(cd "$output/target" && sha256sum "$core") > "$bundle/target.sha256"
(cd "$bundle" && sha256sum ./*.ko inputs.sha256 target.sha256 > SHA256SUMS)
mkdir "$dest"
cp "$bundle"/* "$dest/"
(cd "$dest" && sha256sum -c SHA256SUMS)
