#!/bin/bash
# prepare-rt-docker-kernel.sh — подготовка и пересборка RT-ядра SA-02m (A40i) в Buildroot VM.
#
# RT (PREEMPT_RT) включается ПАТЧЕМ при сборке ядра — см. Starterkit «Сборка ядра на ВМ.txt»:
#   1) linux/patch-6.1-rc6-rt4.patch  → применяется на этапе `make linux-patch`
#   2) после патча в menuconfig: Expert → Preemption Model → Fully Preemptible Kernel (RT)
#   3) скрипт делает шаг 2 автоматически (PREEMPT_RT=y) только ПОСЛЕ linux-patch
#
# Запуск на VM (sudo):
#   cd /home/user/src/buildroot-2022.08.8-sk-a40i
#   sudo bash /home/user/prepare-rt-docker-kernel.sh check
#   sudo bash /home/user/prepare-rt-docker-kernel.sh build-kernel
set -euo pipefail

BR_DIR="${BR_DIR:-/home/user/src/buildroot-2022.08.8-sk-a40i}"
RT_PATCH_URL="${RT_PATCH_URL:-https://cdn.kernel.org/pub/linux/kernel/projects/rt/6.1/older/patch-6.1-rc6-rt4.patch.gz}"
DEFCONFIG_OUT="${DEFCONFIG_OUT:-board/starterkit/sk-a40i-sodimm/linux-sa02m-rt-docker.defconfig}"
LINUX_DIR="$BR_DIR/output/build/linux-custom"
SA02M_RADIO_BSP=${SA02M_RADIO_BSP:-0}
case "$SA02M_RADIO_BSP" in
    0|1) ;;
    *) echo "SA02M_RADIO_BSP must be 0 or 1" >&2; exit 2 ;;
esac

log() { printf '[%s] %s\n' "$(date +%H:%M:%S)" "$*"; }

require_root() {
    [ "$(id -u)" -eq 0 ] || { echo "Run as root inside VM" >&2; exit 1; }
}

require_br() {
    [ -d "$BR_DIR" ] || { echo "Buildroot not found: $BR_DIR" >&2; exit 1; }
    cd "$BR_DIR"
}

ensure_rt_patch() {
    require_br
    mkdir -p linux
    local patch_file="linux/patch-6.1-rc6-rt4.patch"
    if [ ! -s "$patch_file" ]; then
        log "Downloading RT patch for A40i (patch-6.1-rc6-rt4)..."
        wget -qO- "$RT_PATCH_URL" | zcat > "$patch_file"
    fi
    log "RT patch ready: $patch_file ($(wc -l < "$patch_file") lines)"
    log "Buildroot applies it at: make linux-patch (do NOT duplicate via BR2_LINUX_KERNEL_PATCH)"
}

# Patch stdin applies to exactly one of the supplied (original, corrected)
# SHA-256 pairs. Already-corrected inputs also support incremental builds.
apply_pinned_kernel_patch() {
    local source_file="$LINUX_DIR/$1" digest
    shift
    digest=$(sha256sum "$source_file") || return 1
    digest=${digest%% *}
    while [ "$#" -ge 2 ]; do
        if [ "$digest" = "$2" ]; then
            return 0
        fi
        if [ "$digest" = "$1" ]; then
            patch --batch --forward --fuzz=0 "$source_file" || return 1
            printf '%s  %s\n' "$2" "$source_file" | sha256sum -c -
            return
        fi
        shift 2
    done
    log "Unsupported kernel source: $source_file ($digest)" >&2
    return 1
}

# Retain the patches in the standalone script copied to the build VM.
apply_kernel_security_fixes() {
    # CVE-2024-1086, Linux 6.1.y commit 8e34430e33b8; SMP and RT inputs differ.
    apply_pinned_kernel_patch net/netfilter/nf_tables_api.c \
        0bb480855563ac2d788929253ff19b6aaa7242988cc4a9648629ae2742b17ed0 \
        8f1c23bb5324bb77829dd08057e15465b7845efb8963ea5a36197af28ea33854 \
        026787576faa3378d8a3f48e6d0b17e738e7155c79ad1b9d24b326e8187ecde6 \
        cb709dbc1a77952adde157b8a26c82c9fe0049a5dbe964f383ffb6f775bbba76 <<'PATCH' || return 1
--- a/net/netfilter/nf_tables_api.c
+++ b/net/netfilter/nf_tables_api.c
@@ -9684,10 +9684,4 @@
-	default:
-		switch (data->verdict.code & NF_VERDICT_MASK) {
-		case NF_ACCEPT:
-		case NF_DROP:
-		case NF_QUEUE:
-			break;
-		default:
-			return -EINVAL;
-		}
-		fallthrough;
+	case NF_ACCEPT:
+	case NF_DROP:
+	case NF_QUEUE:
+		break;
@@ -9725,0 +9720,2 @@
+	default:
+		return -EINVAL;
PATCH
    # CVE-2023-0386, upstream commit 4f11ada10d0a; common to SMP and RT.
    apply_pinned_kernel_patch fs/overlayfs/copy_up.c \
        9a424b61ccb852acf9cc9b04e770d48202b172beccf4627f2b8a48acd56f39d5 \
        5810d0420fe79290a1de3c03180675d7d28a15b59ba33b88e358fdc91cc0e472 <<'PATCH' || return 1
--- a/fs/overlayfs/copy_up.c
+++ b/fs/overlayfs/copy_up.c
@@ -975,0 +976,4 @@
+	if (!kuid_has_mapping(current_user_ns(), ctx.stat.uid) ||
+	    !kgid_has_mapping(current_user_ns(), ctx.stat.gid))
+		return -EOVERFLOW;
+
PATCH
    # Buildroot tracks its own stamps rather than kernel C dependencies. A
    # restored tree may also have corrected sources older than vulnerable .o's.
    # Keep extract/configure results and force the next make linux to republish.
    rm -f "$LINUX_DIR"/{net/netfilter/nf_tables_api,fs/overlayfs/copy_up}.o \
        "$LINUX_DIR"/.stamp_{built,installed,host_installed,staging_installed,target_installed,images_installed}
}

verify_rt_patch_applied() {
    [ -d "$LINUX_DIR" ] || return 0
    if [ -f "$LINUX_DIR/kernel/sched/rt.c" ] || grep -q '^config PREEMPT_RT' "$LINUX_DIR/kernel/Kconfig.preempt" 2>/dev/null; then
        log "RT patch applied in linux-custom (PREEMPT_RT Kconfig present)"
        return 0
    fi
    log "WARN: RT patch markers not found — run 'make linux-patch' after rm linux-custom" >&2
    return 1
}

cmd_check() {
    require_root
    require_br
    ensure_rt_patch
    log "Buildroot: $BR_DIR"
    log "Host: $(uname -a)"
    if [ -d "$LINUX_DIR" ]; then
        verify_rt_patch_applied || true
        log "linux-custom exists — kernel version in .config:"
        grep '^CONFIG_LOCALVERSION=' "$LINUX_DIR/.config" 2>/dev/null || true
        grep -E '^CONFIG_PREEMPT_RT|^CONFIG_OVERLAY_FS|^CONFIG_ICPLUS_PHY|^CONFIG_RTC_DRV_DS3231|^CONFIG_USB_SERIAL_(OPTION|CP210X|CH341|FTDI_SIO)|^CONFIG_SND_USB' \
            "$LINUX_DIR/.config" 2>/dev/null || true
    else
        log "linux-custom not extracted yet — first 'make' will download sources"
    fi
    log "Required after build: output/images/zImage + output/target/lib/modules/6.1.0-rc6-rt4/"
}

apply_sa02m_boot_kconfig() {
    # Boot-critical options from sunxi_sk_defconfig — olddefconfig after RT/Docker can drop ARCH_SUNXI.
    local sym
    for sym in \
        ARCH_SUNXI MACH_SUN8I ARCH_SUNXI_MC_SMP \
        DEVTMPFS DEVTMPFS_MOUNT \
        EXT4_FS EXT4_USE_FOR_EXT2 TMPFS \
        MMC MMC_BLOCK MMC_SUNXI PWRSEQ_EMMC \
        STMMAC_ETH STMMAC_PLATFORM DWMAC_SUNXI DWMAC_SUN8I DWMAC_GENERIC \
        ICPLUS_PHY \
        PINCTRL_SUNXI CLK_SUNXI SUNXI_CCU SUNXI_SRAM SUNXI_MBUS RESET_SUNXI \
        SERIAL_8250 SERIAL_8250_CONSOLE SERIAL_8250_DW SERIAL_OF_PLATFORM \
        I2C I2C_CHARDEV I2C_SUN6I_P2WI SUNXI_RSB \
        USB USB_EHCI_HCD USB_OHCI_HCD USB_MUSB_SUNXI \
        WATCHDOG SUNXI_WATCHDOG \
        NEW_LEDS LEDS_CLASS LEDS_GPIO LEDS_TRIGGERS LEDS_TRIGGER_HEARTBEAT LEDS_TRIGGER_DEFAULT_ON \
        RTC_CLASS RTC_DRV_PCF8563 RTC_DRV_SUNXI RTC_DRV_SUN6I RTC_DRV_DS3231 \
        GPIOLIB OF_GPIO \
        NETDEVICES PHYLIB
    do
        ./scripts/config --enable "$sym" || log "WARN: could not enable CONFIG_${sym}"
    done
}

verify_sa02m_boot_kconfig() {
    local missing=0 sym val cfg="$LINUX_DIR/.config"
    for sym in ARCH_SUNXI MMC_SUNXI STMMAC_ETH DWMAC_SUN8I EXT4_FS; do
        val=$(grep "^CONFIG_${sym}=" "$cfg" 2>/dev/null || true)
        case "$val" in
            *=y|*=m) ;;
            *) log "ERROR: missing boot-critical CONFIG_${sym} (got: ${val:-unset})" >&2; missing=1 ;;
        esac
    done
    grep -q '^CONFIG_PREEMPT_RT=y' "$cfg" || { log "ERROR: CONFIG_PREEMPT_RT not set" >&2; missing=1; }
    [ "$missing" -eq 0 ]
}

verify_sa02m_smp_boot_kconfig() {
    local missing=0 sym val cfg="$LINUX_DIR/.config"
    for sym in ARCH_SUNXI MMC_SUNXI STMMAC_ETH DWMAC_SUN8I EXT4_FS; do
        val=$(grep "^CONFIG_${sym}=" "$cfg" 2>/dev/null || true)
        case "$val" in
            *=y|*=m) ;;
            *) log "ERROR: missing boot-critical CONFIG_${sym} (got: ${val:-unset})" >&2; missing=1 ;;
        esac
    done
    if grep -q '^CONFIG_PREEMPT_RT=y' "$cfg" 2>/dev/null; then
        log "ERROR: CONFIG_PREEMPT_RT must be off for SMP build" >&2
        missing=1
    fi
    [ "$missing" -eq 0 ]
}

apply_smp_kconfig_snippets() {
    [ -f "$LINUX_DIR/.config" ] || { log "No .config — run linux-configure first"; return 1; }
    cd "$LINUX_DIR"
    log "Applying Kconfig (SMP + Docker + SA-02m, no PREEMPT_RT)..."

    kcfg() {
        local cmd=$1; shift
        local sym
        for sym in "$@"; do
            ./scripts/config "--$cmd" "$sym"
        done
    }

    if ! grep -q '^CONFIG_ARCH_SUNXI=y' .config; then
        log "WARN: ARCH_SUNXI missing — re-applying sunxi_sk_defconfig base"
        make ARCH=arm sunxi_sk_defconfig
    fi

    kcfg disable PREEMPT_RT 2>/dev/null || ./scripts/config --disable PREEMPT_RT || true
    ./scripts/config --set-str LOCALVERSION ""
    kcfg disable LOCALVERSION_AUTO

    apply_docker_netfilter_kconfig
    apply_sa02m_boot_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1

    make ARCH=arm olddefconfig
    apply_sa02m_boot_kconfig
    apply_docker_netfilter_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1
    make ARCH=arm olddefconfig
    apply_sa02m_boot_kconfig
    apply_docker_netfilter_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1

    verify_sa02m_smp_boot_kconfig || return 1
    verify_docker_netfilter_kconfig || return 1
    verify_usb_modem_kconfig || return 1
    verify_usb_audio_kconfig || return 1
    verify_radio_kconfig || return 1
    kconfig_finalize_noninteractive smp || return 1
    verify_sa02m_smp_boot_kconfig || return 1
    verify_docker_netfilter_kconfig || return 1
    verify_usb_modem_kconfig || return 1
    verify_usb_audio_kconfig || return 1
    verify_radio_kconfig || return 1
    log "SMP Kconfig snippets applied (ARCH_SUNXI + Docker NAT + USB modem + USB audio, no PREEMPT_RT)."
}

apply_kconfig_snippets() {
    # После make linux-patch + linux-configure. PREEMPT_RT=y — только если RT-патч уже применён.
    [ -f "$LINUX_DIR/.config" ] || { log "No .config — run linux-configure first"; return 1; }
    verify_rt_patch_applied || return 1
    cd "$LINUX_DIR"
    log "Applying Kconfig (PREEMPT_RT after patch + Docker + SA-02m)..."

    kcfg() {
        local cmd=$1; shift
        local sym
        for sym in "$@"; do
            ./scripts/config "--$cmd" "$sym"
        done
    }

    # Ensure sunxi base (Buildroot should have applied sunxi_sk; re-apply if stale).
    if ! grep -q '^CONFIG_ARCH_SUNXI=y' .config; then
        log "WARN: ARCH_SUNXI missing after linux-configure — re-applying sunxi_sk_defconfig base"
        make ARCH=arm sunxi_sk_defconfig
    fi

    kcfg enable EXPERT
    ./scripts/config --set-val PREEMPT_RT y
    ./scripts/config --set-str LOCALVERSION ""
    kcfg disable LOCALVERSION_AUTO
    kcfg enable HIGH_RES_TIMERS NO_HZ_FULL
    ./scripts/config --set-val HZ_1000 y

    # Docker / netfilter (re-applied after olddefconfig — see apply_docker_netfilter_kconfig)
    apply_docker_netfilter_kconfig

    apply_sa02m_boot_kconfig

    # USB modem / USB audio — one home each: apply_usb_{modem,audio}_kconfig (re-applied per pass).
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1

    make ARCH=arm olddefconfig
    # olddefconfig may drop sunxi/netfilter/usb-modem/usb-audio — force again and reconcile.
    apply_sa02m_boot_kconfig
    apply_docker_netfilter_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1
    make ARCH=arm olddefconfig
    apply_sa02m_boot_kconfig
    apply_docker_netfilter_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1

    verify_sa02m_boot_kconfig || return 1
    verify_docker_netfilter_kconfig || return 1
    verify_usb_modem_kconfig || return 1
    verify_usb_audio_kconfig || return 1
    verify_radio_kconfig || return 1
    kconfig_finalize_noninteractive rt || return 1
    verify_sa02m_boot_kconfig || return 1
    verify_docker_netfilter_kconfig || return 1
    verify_usb_modem_kconfig || return 1
    verify_usb_audio_kconfig || return 1
    verify_radio_kconfig || return 1
    log "Kconfig snippets applied (ARCH_SUNXI + PREEMPT_RT + NAT + USB modem + USB audio verified)."
}

# Keep the build-VM script standalone. IPv6 and TUN are explicit choices for
# a new image only. Existing images must not change network behavior by default.
RADIO_BUILTIN=(NET INET NETDEVICES NET_CORE TTY USB BT BT_LE BT_HCIBTUSB
               BT_HCIBTUSB_RTL BT_HCIUART BT_HCIUART_H4 IPV6 TUN NF_TABLES_INET)

apply_radio_kconfig() {
    [ "$SA02M_RADIO_BSP" = 1 ] || return 0
    local sym cfg=${1:-"$LINUX_DIR/.config"}
    for sym in "${RADIO_BUILTIN[@]}"; do
        "$LINUX_DIR/scripts/config" --file "$cfg" --enable "$sym" || return 1
    done
    # The default IPv6-in-IPv4 tunnel selects unrelated tunnel/cache support.
    "$LINUX_DIR/scripts/config" --file "$cfg" --disable IPV6_SIT
}

verify_radio_kconfig() {
    [ "$SA02M_RADIO_BSP" = 1 ] || return 0
    local sym cfg=${1:-"$LINUX_DIR/.config"}
    # BT_RTL and FW_LOADER are selected by the Realtek support option.
    for sym in "${RADIO_BUILTIN[@]}" BT_RTL FW_LOADER NF_TABLES_IPV6; do
        if ! grep -Fxq "CONFIG_${sym}=y" "$cfg"; then
            log "ERROR: radio profile requires CONFIG_${sym}=y in $cfg" >&2
            return 1
        fi
    done
    if grep -Eq '^CONFIG_IPV6_SIT=[ym]$' "$cfg"; then
        log "ERROR: radio profile excludes IPv6-in-IPv4 tunneling" >&2
        return 1
    fi
}

verify_radio_build() {
    [ "$SA02M_RADIO_BSP" = 1 ] || return 0
    verify_radio_kconfig || return 1
    verify_radio_kconfig "$LINUX_DIR/include/config/auto.conf" || return 1
    local driver
    for driver in drivers/bluetooth/{btusb,btrtl,hci_uart} drivers/net/tun net/ipv6/ipv6; do
        if ! grep -Fxq "kernel/$driver.ko" "$LINUX_DIR/modules.builtin"; then
            log "ERROR: missing built-in radio component $driver" >&2
            return 1
        fi
    done
}

apply_docker_netfilter_kconfig() {
    # NFT_COMPAT is the load-bearing shim: iptables-nft (v1.8.10, nf_tables
    # backend) cannot use ANY xt_* extension — addrtype included — without
    # nft_compat. The June rt4 build passed the old verify (no NFT_COMPAT in
    # either list) yet docker failed on the bench exactly here (8D-confirmed;
    # docs/contracts/kernel-conditional-services.md — the guard's
    # docker-capable probe tests this very bit at runtime).
    local sym
    for sym in \
        OVERLAY_FS NAMESPACES UTS_NS IPC_NS PID_NS NET_NS USER_NS POSIX_MQUEUE \
        CGROUPS CGROUP_FREEZER CGROUP_DEVICE CGROUP_CPUACCT CGROUP_SCHED CGROUP_PIDS CGROUP_NET_PRIO \
        VETH BRIDGE BRIDGE_NETFILTER NETFILTER NETFILTER_ADVANCED NETFILTER_INGRESS \
        NF_TABLES NF_TABLES_INET NF_TABLES_IPV4 NF_TABLES_IPV6 \
        NF_NAT NF_NAT_IPV4 NF_NAT_MASQUERADE NFT_NAT NFT_MASQ NFT_CHAIN_NAT \
        NETFILTER_XTABLES NFT_COMPAT NETFILTER_XT_NAT NETFILTER_XT_MATCH_ADDRTYPE \
        NETFILTER_XT_MATCH_CONNTRACK NETFILTER_XT_CONNTRACK \
        IP_NF_IPTABLES IP_NF_FILTER IP_NF_NAT IP_NF_RAW IP_NF_TARGET_MASQUERADE IP_NF_TARGET_REDIRECT \
        NF_DEFRAG_IPV4 NF_CONNTRACK NF_CONNTRACK_IPV4 INET_DIAG \
        BPF BPF_SYSCALL BPF_JIT CGROUP_BPF
    do
        ./scripts/config --enable "$sym" || log "WARN: could not enable CONFIG_${sym}"
    done
}

verify_docker_netfilter_kconfig() {
    local missing=0 sym val cfg="$LINUX_DIR/.config"
    # NFT_COMPAT required here too: a verify without it is exactly the June
    # rt4 false-green (build "passed", docker dead on the bench).
    for sym in NF_NAT IP_NF_NAT NETFILTER_XTABLES NFT_COMPAT NF_TABLES IP_NF_IPTABLES NETFILTER_XT_MATCH_CONNTRACK NETFILTER_XT_MATCH_ADDRTYPE; do
        val=$(grep "^CONFIG_${sym}=" "$cfg" 2>/dev/null || true)
        case "$val" in
            *=y|*=m) ;;
            *) log "ERROR: missing Docker-critical CONFIG_${sym} (got: ${val:-unset})" >&2; missing=1 ;;
        esac
    done
    [ "$missing" -eq 0 ]
}

# USB serial bridges and modem set (Первая сборка.docx + scripts/01-system.sh). One home for the
# set — it must be RE-applied after EVERY olddefconfig/syncconfig pass, same
# as the docker set: applied once before the first olddefconfig only, the
# real SMP build ended with USB_NET_QMI_WWAN silently UNSET (its dependency
# dropped). Order matters: USB_NET_QMI_WWAN depends on USB_USBNET — keep
# USB_USBNET first.
#
# Deliberate NON-change (recorded 2026-07-30): no DS3231 kernel RTC driver.
# The running fleet kernel carries none either (config sweep) — the
# RTC_DRV_DS3231 token in apply_sa02m_boot_kconfig never lands in .config —
# and userspace owns the chip: sa02m-pre-start.service reads it via i2cget;
# a kernel driver would claim the I2C address and fight that path over the
# bus. Do NOT "fix" this by adding a DS3231 driver symbol here.
apply_usb_modem_kconfig() {
    # USB_NET_DRIVERS + MII first: they are the PARENT menu gates of the
    # usbnet family — without them `scripts/config --module USB_NET_QMI_WWAN`
    # writes an orphan =m line that the next olddefconfig/syncconfig silently
    # drops (verified on the rebuilt kernel artifacts: option.ko present, NO
    # usbnet.ko/qmi_wwan.ko/cdc_*.ko in the modules tgz).
    local sym
    for sym in \
        USB_NET_DRIVERS MII \
        USB_USBNET USB_NET_CDCETHER USB_NET_CDC_NCM USB_NET_CDC_MBIM USB_NET_QMI_WWAN \
        USB_SERIAL USB_SERIAL_OPTION USB_ACM \
        USB_SERIAL_CP210X USB_SERIAL_CH341 USB_SERIAL_FTDI_SIO
    do
        ./scripts/config --module "$sym" || log "WARN: could not set CONFIG_${sym}=m"
    done
}

verify_usb_modem_kconfig() {
    local missing=0 sym val cfg="$LINUX_DIR/.config"
    for sym in USB_NET_DRIVERS MII USB_USBNET USB_NET_CDCETHER USB_NET_CDC_NCM USB_NET_CDC_MBIM USB_NET_QMI_WWAN USB_SERIAL USB_SERIAL_OPTION USB_ACM; do
        val=$(grep "^CONFIG_${sym}=" "$cfg" 2>/dev/null || true)
        case "$val" in
            *=y|*=m) ;;
            *) log "ERROR: missing USB-modem CONFIG_${sym} (got: ${val:-unset})" >&2; missing=1 ;;
        esac
    done
    for sym in USB_SERIAL_CP210X USB_SERIAL_CH341 USB_SERIAL_FTDI_SIO; do
        if ! grep -Fxq "CONFIG_${sym}=m" "$cfg"; then
            log "ERROR: USB bridge CONFIG_${sym}=m required" >&2
            missing=1
        fi
    done
    [ "$missing" -eq 0 ]
}

# USB Audio Class set (USB microphone for LED light-music scenarios —
# docs/usb-audio-microphone.md). Same discipline as the modem set: re-applied
# after EVERY olddefconfig/syncconfig pass. Gates first, outermost to innermost
# (6.1-rc6 sound/Kconfig + sound/usb/Kconfig): menuconfig SOUND → menuconfig SND
# → menuconfig SND_USB (bool, `if SND_USB && USB`) — without the gates the
# SND_USB_AUDIO=m line is an orphan the next pass silently drops.
# SND_USB_AUDIO selects SND_HWDEP / SND_RAWMIDI / SND_PCM. There is NO
# SND_USBMIDI_LIB symbol on this line: snd-usbmidi-lib.ko is a Makefile object
# built with SND_USB_AUDIO, so it is checked as an artifact
# (verify_usb_audio_modules), not as a Kconfig symbol.
apply_usb_audio_kconfig() {
    local sym
    for sym in SOUND SND SND_USB; do
        ./scripts/config --enable "$sym" || log "WARN: could not enable CONFIG_${sym}"
    done
    ./scripts/config --module SND_USB_AUDIO || log "WARN: could not set CONFIG_SND_USB_AUDIO=m"
}

verify_usb_audio_kconfig() {
    local missing=0 sym val cfg="$LINUX_DIR/.config"
    for sym in SOUND SND SND_PCM SND_HWDEP SND_RAWMIDI SND_USB SND_USB_AUDIO; do
        val=$(grep "^CONFIG_${sym}=" "$cfg" 2>/dev/null || true)
        case "$val" in
            *=y|*=m) ;;
            *) log "ERROR: missing USB-audio CONFIG_${sym} (got: ${val:-unset})" >&2; missing=1 ;;
        esac
    done
    [ "$missing" -eq 0 ]
}

# Artifact truth after `make linux`: a verified .config is not proof the
# modules landed (the modem set passed its kconfig verify while usbnet.ko was
# absent from the modules tgz). All required .ko must be in the target tree that the
# modules tgz is packed from (tools/buildroot/README.md «После сборки на VM»)
# AND newer than the marker touched right before `make linux` — a `make linux`
# that skipped its install step (a stale buildroot stamp) leaves the previous
# build's tree in place, and those .ko must not count as this build's output.
# (modules_install itself copies with plain cp, so a real install is always
# newer than the marker.)
USB_BUILD_MARK="$BR_DIR/output/.sa02m-usb-build-mark"

mark_usb_build() {
    mkdir -p "$(dirname "$USB_BUILD_MARK")"
    touch "$USB_BUILD_MARK"
}

verify_usb_audio_modules() {
    verify_usb_modules "$1" snd-usb-audio snd-usbmidi-lib || return 1
    log "USB-audio modules present in $BR_DIR/output/target/lib/modules/$1 (snd-usb-audio, snd-usbmidi-lib)"
}

verify_usb_serial_modules() {
    verify_usb_modules "$1" usbserial cdc-acm cp210x ch341 ftdi_sio || return 1
    log "USB serial modules present in $BR_DIR/output/target/lib/modules/$1"
}

verify_usb_modules() {
    local mod_dir="$BR_DIR/output/target/lib/modules/$1" missing=0 ko
    shift
    [ -d "$mod_dir" ] || { log "ERROR: no module tree $mod_dir after make linux" >&2; return 1; }
    [ -f "$USB_BUILD_MARK" ] || { log "ERROR: build marker $USB_BUILD_MARK missing" >&2; return 1; }
    for ko in "$@"; do
        if [ -z "$(find "$mod_dir" \( -name "${ko}.ko" -o -name "${ko}.ko.gz" -o -name "${ko}.ko.xz" -o -name "${ko}.ko.zst" \) \
                -newer "$USB_BUILD_MARK" -print -quit)" ]; then
            log "ERROR: ${ko}.ko missing from $mod_dir or not rebuilt by this make linux" >&2
            missing=1
        fi
    done
    [ "$missing" -eq 0 ]
}

# olddefconfig/syncconfig must not block on NEW symbols when buildroot runs make linux.
kconfig_finalize_noninteractive() {
    local profile=${1:-smp}
    [ -f "$LINUX_DIR/.config" ] || return 1
    cd "$LINUX_DIR"
    if ! grep -q '^CONFIG_ARCH_SUNXI=y' .config; then
        log "WARN: ARCH_SUNXI missing before finalize — sunxi_sk_defconfig"
        make ARCH=arm sunxi_sk_defconfig
    fi
    log "Finalizing Kconfig (non-interactive olddefconfig + syncconfig, profile=$profile)..."
    yes '' | make ARCH=arm olddefconfig >/dev/null
    apply_sa02m_boot_kconfig
    apply_docker_netfilter_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1
    if [ "$profile" = rt ]; then
        ./scripts/config --set-val PREEMPT_RT y 2>/dev/null || true
        ./scripts/config --set-str LOCALVERSION "" 2>/dev/null || true
    else
        ./scripts/config --disable PREEMPT_RT 2>/dev/null || true
        ./scripts/config --set-str LOCALVERSION "" 2>/dev/null || true
    fi
    yes '' | make ARCH=arm olddefconfig >/dev/null
    apply_sa02m_boot_kconfig
    apply_docker_netfilter_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1
    yes '' | make ARCH=arm syncconfig >/dev/null
    apply_sa02m_boot_kconfig
    apply_docker_netfilter_kconfig
    apply_usb_modem_kconfig
    apply_usb_audio_kconfig
    apply_radio_kconfig || return 1
    # The helpers above wrote raw =y/=m lines into an already-synced .config —
    # UNSYNCED truth. One final olddefconfig resolves dependencies so this
    # function RETURNS a dependency-resolved config: the profile verifies
    # that run after finalize then check SYNCED truth, and buildroot's
    # `make linux` has nothing left to silently drop. Without this, the
    # verifies passed on just-written =m lines the build then discarded
    # (the QMI_WWAN-unset / missing-usbnet.ko artifact class).
    yes '' | make ARCH=arm olddefconfig >/dev/null
    verify_radio_kconfig || return 1
    cd "$BR_DIR"
}

cmd_menuconfig() {
    require_root
    require_br
    ensure_rt_patch
    log "linux-menuconfig: PREEMPT_RT only after RT patch is applied."
    log "  Prefer: $0 build-kernel"
    log "  Then: Expert → Preemption Model → Fully Preemptible Kernel (RT)"
    make linux-patch
    apply_kernel_security_fixes
    make linux-menuconfig
    apply_kconfig_snippets || true
}

cmd_build_kernel_smp_only() {
    require_root
    require_br
    log "SMP kernel-only build (no RT patch, Docker netfilter for SA-02m)..."
    if [ -f .config ]; then
        sed -i 's|^BR2_LINUX_KERNEL_PATCH=.*|BR2_LINUX_KERNEL_PATCH=""|' .config
    fi
    rm -rf ./output/build/linux-custom
    log "linux extract + configure (no RT patch)..."
    make linux-extract
    # buildroot linux-configure depends on .stamp_patched — skip PREEMPT_RT patch for SMP
    apply_kernel_security_fixes
    touch ./output/build/linux-custom/.stamp_patched
    make linux-configure
    if [ -f "$LINUX_DIR/.config" ]; then
        apply_smp_kconfig_snippets
    else
        log "ERROR: no $LINUX_DIR/.config after linux-configure" >&2
        return 1
    fi
    kconfig_finalize_noninteractive smp || return 1
    log "linux build + install..."
    rm -f ./output/build/linux-custom/.stamp_{built,installed,target_installed,images_installed}
    rm -rf ./output/target/lib/modules/6.1.0-rc6
    mark_usb_build
    make linux
    verify_radio_build || return 1
    verify_usb_audio_modules 6.1.0-rc6 || return 1
    verify_usb_serial_modules 6.1.0-rc6 || return 1
    log "SMP artifacts:"
    ls -la output/images/zImage output/images/*.dtb 2>/dev/null || true
    find output/target/lib/modules -maxdepth 1 -type d -name '6.1*' 2>/dev/null || true
    if [ -f output/images/zImage ]; then
        cp -f output/images/zImage output/images/zImage.smp
        log "Saved output/images/zImage.smp — deploy with sa02m-kernel-deploy.sh install-smp"
    fi
}

cmd_build_kernel_only() {
    require_root
    require_br
    ensure_rt_patch
    log "Kernel-only build (skip full rootfs/Qt)..."
    # RT patch lives in buildroot/linux/patch-6.1-rc6-rt4.patch (auto-applied).
    # Clear BR2_LINUX_KERNEL_PATCH to avoid duplicate application.
    if [ -f .config ]; then
        sed -i 's|^BR2_LINUX_KERNEL_PATCH=.*|BR2_LINUX_KERNEL_PATCH=""|' .config
    fi
    rm -rf ./output/build/linux-custom
    log "linux extract + patch + configure (patch-first RT workflow)..."
    make linux-extract
    make linux-patch
    apply_kernel_security_fixes
    verify_rt_patch_applied || { log "ERROR: RT patch not applied after linux-patch" >&2; return 1; }
    make linux-configure
    if [ -f "$LINUX_DIR/.config" ]; then
        apply_kconfig_snippets
    else
        log "ERROR: no $LINUX_DIR/.config after linux-configure" >&2
        return 1
    fi
    kconfig_finalize_noninteractive rt || return 1
    log "linux build + install..."
    rm -f ./output/build/linux-custom/.stamp_{built,installed,target_installed,images_installed}
    mark_usb_build
    make linux
    verify_radio_build || return 1
    verify_usb_audio_modules 6.1.0-rc6-rt4 || return 1
    verify_usb_serial_modules 6.1.0-rc6-rt4 || return 1
    log "Artifacts:"
    ls -la output/images/zImage output/images/*.dtb 2>/dev/null || true
    find output/target/lib/modules -maxdepth 1 -type d -name '6.1*' 2>/dev/null || true
    if [ -f "$LINUX_DIR/.config" ]; then
        mkdir -p "$(dirname "$DEFCONFIG_OUT")"
        cp "$LINUX_DIR/.config" "$BR_DIR/$DEFCONFIG_OUT"
        log "Saved defconfig -> $DEFCONFIG_OUT"
    fi
}

cmd_build() {
    require_root
    require_br
    ensure_rt_patch
    log "Removing stale linux-custom (required after RT/Docker config change)..."
    rm -rf ./output/build/linux-custom
    make linux-patch
    apply_kernel_security_fixes
    if [ "$SA02M_RADIO_BSP" = 1 ]; then
        make linux-configure
        apply_kconfig_snippets
    fi
    log "Building (may take 1-2 hours)..."
    make -j"$(nproc)"
    verify_radio_build || return 1
    log "Artifacts:"
    ls -la output/images/zImage output/images/*.dtb 2>/dev/null || true
    ls -d output/target/lib/modules/6.1.0-rc6-rt4 2>/dev/null || true
    if [ -f "$LINUX_DIR/.config" ]; then
        mkdir -p "$(dirname "$DEFCONFIG_OUT")"
        cp "$LINUX_DIR/.config" "$BR_DIR/$DEFCONFIG_OUT"
        log "Saved defconfig -> $DEFCONFIG_OUT"
    fi
}

cmd_help() {
    cat <<EOF
Usage: $0 {check|security-fix|menuconfig|build|build-kernel|build-kernel-smp|kconfig}

RT (PREEMPT_RT) — patch-first workflow (Starterkit «Сборка ядра на ВМ.txt»):
  1) linux/patch-6.1-rc6-rt4.patch  →  make linux-patch  (NOT BR2_LINUX_KERNEL_PATCH)
  2) make linux-configure
  3) Expert + PREEMPT_RT=y + Docker kconfig (this script, step build-kernel)

SMP (no RT, Docker netfilter) — for web kernel switch / lower CPU load:
  build-kernel-smp  — extract → configure → SMP kconfig → linux (no RT patch)

  check         — verify Buildroot path, RT patch file, patch-applied markers
  security-fix  — apply or verify kernel security backports in the extracted SMP/RT source
  menuconfig    — linux-menuconfig (RT options only after patch; prefer build-kernel)
  kconfig       — apply RT snippets only (linux-custom + RT patch must exist)
  build-kernel  — extract → patch → configure → kconfig → linux (RT)
  build-kernel-smp — extract → configure → SMP kconfig → linux (no RT)
  build         — full make (slow, sk_qt5 entire image)

Env: BR_DIR, RT_PATCH_URL, DEFCONFIG_OUT, SA02M_RADIO_BSP=1 (optional BLE HCI + IPv6/TUN)
EOF
}

main() {
    case "${1:-help}" in
        check) cmd_check ;;
        menuconfig) cmd_menuconfig ;;
        security-fix) require_root; require_br; apply_kernel_security_fixes ;;
        kconfig) require_root; require_br; apply_kernel_security_fixes; apply_kconfig_snippets ;;
        build-kernel) cmd_build_kernel_only ;;
        build-kernel-smp) cmd_build_kernel_smp_only ;;
        build) cmd_build ;;
        *) cmd_help ;;
    esac
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then
    main "$@"
fi
