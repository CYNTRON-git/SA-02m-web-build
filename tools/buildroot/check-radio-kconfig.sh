#!/usr/bin/env bash
# Resolve the actual RT and SMP Kconfig trees without changing either BSP.
set -euo pipefail
export LC_ALL=C
[[ $# == 2 ]] || { echo "usage: $0 PROFILES_DIR NEW_RESULT_DIRECTORY" >&2; exit 2; }
profiles=$(realpath -e "$1")
dest=$(realpath -m "$2")
[[ ! -e $dest && ! -L $2 ]] || { echo "destination already exists" >&2; exit 2; }
tool=$(dirname "$(realpath -e "$0")")/prepare-rt-docker-kernel.sh
mkdir "$dest"
for profile in rt smp; do
    (
        BR_DIR="$profiles/$profile"
        # shellcheck disable=SC1090
        source "$tool"
        out="$dest/$profile"
        mkdir "$out"
        scratch=$(mktemp -d)
        trap 'rm -rf -- "$scratch"' EXIT
        cd "$scratch"
        export srctree="$LINUX_DIR" ARCH=arm SRCARCH=arm KCONFIG_CONFIG="$scratch/.config"
        cross="$BR_DIR/output/host/opt/ext-toolchain/bin/arm-none-linux-gnueabihf-"
        export CC="${cross}gcc" LD="${cross}ld" HOSTCC=gcc RUSTC=rustc BINDGEN=bindgen PAHOLE=pahole
        CC_VERSION_TEXT=$("$CC" --version | sed -n '1p')
        KERNELVERSION=$(sed -n 's/^# Linux\/arm \([^ ]*\) Kernel Configuration$/\1/p' "$LINUX_DIR/.config")
        export CC_VERSION_TEXT KERNELVERSION
        cp "$LINUX_DIR/.config" .config
        sha256sum "$LINUX_DIR/.config" "$LINUX_DIR/Kconfig" "$LINUX_DIR/scripts/kconfig/conf" > "$out/inputs.sha256"
        export SA02M_RADIO_BSP=0
        apply_radio_kconfig "$KCONFIG_CONFIG"
        cmp "$LINUX_DIR/.config" .config
        export SA02M_RADIO_BSP=1
        apply_radio_kconfig "$KCONFIG_CONFIG"
        # Run the same prebuilt frontend as 'make ARCH=arm olddefconfig'.
        "$LINUX_DIR/scripts/kconfig/conf" --olddefconfig "$LINUX_DIR/Kconfig"
        verify_radio_kconfig "$KCONFIG_CONFIG"
        if [ "$profile" = rt ]; then
            verify_rt_patch_applied
            grep -Fxq CONFIG_PREEMPT_RT=y .config
        elif grep -Fxq CONFIG_PREEMPT_RT=y .config; then
            echo "unexpected PREEMPT_RT in SMP" >&2
            exit 1
        fi
        grep -Fxq CONFIG_ARCH_SUNXI=y .config
        grep -Fxq CONFIG_SMP=y .config
        cp .config "$out/radio.config"
        diff -u "$LINUX_DIR/.config" .config >"$out/radio.diff" || test "$?" = 1
        "$LINUX_DIR/scripts/kconfig/conf" --olddefconfig "$LINUX_DIR/Kconfig"
        cmp "$out/radio.config" .config
        for option in BT_HCIUART_H4 BT_HCIBTUSB_RTL BT_RTL IPV6 TUN; do
            cp "$out/radio.config" .config
            "$LINUX_DIR/scripts/config" --file .config --disable "$option"
            if verify_radio_kconfig .config 2>"$out/reject-$option.log"; then
                echo "missing $option was accepted" >&2
                exit 1
            fi
            grep -q "CONFIG_$option" "$out/reject-$option.log"
        done
        sha256sum --check "$out/inputs.sha256"
        echo "PASS $profile: opt-out, olddefconfig, repeat, five negative controls"
    )
done
