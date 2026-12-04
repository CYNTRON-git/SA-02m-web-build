#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════
# patch-firstboot-image.sh — offline patch of a PiShrink SA-02m .img
#
# Applies first-boot network/watchdog/resize fixes so the next flash works
# without Ethernet cable re-plug and with watchdogs restored after expand.
#
# Usage (WSL/Linux) — through `bash`, since this file is tracked mode 644:
#   sudo bash tools/imaging/patch-firstboot-image.sh \
#       [--bootcmd /path/to/boot.cmd] /path/to/SA-02m-….img
#
# Payload selector: --bootcmd <path> overrides the hardware-verified default.
# It is an ARGUMENT, not an environment variable, because that is the only form
# that survives `sudo` on every host (sudoers `setenv` is off by default, so
# `sudo VAR=value cmd` is refused). SA02M_BOOTCMD still works for a DIRECT,
# non-sudo call and is a convenience only — see
# docs/contracts/uboot-boot-script.md §3.
#
# Idempotent. Does NOT recompress xz (caller may xz afterwards).
# ═══════════════════════════════════════════════════════════════════════════
set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "$0")" && pwd)"
REPO_ROOT="$(cd "$SCRIPT_DIR/../.." && pwd)"

die() { echo "FATAL: $*" >&2; exit 1; }
log() { echo "[patch-firstboot] $*"; }

IMG=""
BOOTCMD_ARG=""
while [ $# -gt 0 ]; do
    case "$1" in
        --bootcmd)
            [ $# -ge 2 ] || die "--bootcmd needs a path"
            BOOTCMD_ARG="$2"; shift 2 ;;
        --bootcmd=*)
            BOOTCMD_ARG="${1#*=}"; shift ;;
        --) shift ;;
        -*) die "unknown option: $1" ;;
        *)
            if [ -n "$IMG" ]; then die "unexpected argument: $1"; fi
            IMG="$1"; shift ;;
    esac
done

[ -n "$IMG" ] || die "usage: $0 [--bootcmd PATH] /path/to/image.img"
[ -f "$IMG" ] || die "image not found: $IMG"
[ "$(id -u)" -eq 0 ] || die "run as root (sudo)"

ETC="$REPO_ROOT/etc"
SBIN_SRC="$REPO_ROOT/usr/local/sbin"

# The boot.scr byte format has ONE home — tools/imaging/uboot-script.py; both
# the mkimage-free writer and the validator live there, so this script and
# tools/debian-rootfs/pack-sa02m-image.sh cannot drift apart.
UBOOT_PY="$SCRIPT_DIR/uboot-script.py"

sanitize_network_identity() {
    python3 "$SCRIPT_DIR/sanitize-network-identity.py" --root "$1" --apply \
        || die "network identity sanitation failed"
    python3 "$SCRIPT_DIR/sanitize-network-identity.py" --root "$1" --check \
        || die "network identity guard failed"
}

build_bootscr() {
    local out=$1
    local cmd_src default_src norm

    [ -r "$UBOOT_PY" ] || die "missing $UBOOT_PY"
    cmd_src="$(python3 "$UBOOT_PY" resolve --repo-root "$REPO_ROOT" --payload "${BOOTCMD_ARG:-}")" \
        || die "cannot resolve the boot.cmd payload"
    [ -f "$cmd_src" ] || die "missing boot.cmd payload: $cmd_src"
    default_src="$(python3 "$UBOOT_PY" default --repo-root "$REPO_ROOT")" \
        || die "cannot resolve the default boot.cmd payload"
    # Always name the payload actually used — the one line that answers
    # "which script is in this image?" without unpacking it.
    if [ "$cmd_src" = "$default_src" ]; then
        log "boot.cmd payload: $cmd_src (default, hardware-verified)"
    else
        log "WARN: NON-DEFAULT boot.cmd payload in use: $cmd_src"
    fi

    if command -v mkimage >/dev/null 2>&1; then
        norm="$(mktemp /tmp/sa02m-boot.cmd.XXXXXX)"
        python3 "$UBOOT_PY" normalize "$cmd_src" "$norm" \
            || { rm -f "$norm"; die "boot.cmd normalization failed: $cmd_src"; }
        mkimage -C none -A arm -T script -d "$norm" -n "SA-02m" "$out" >/dev/null \
            || { rm -f "$norm"; die "mkimage failed on $norm"; }
        rm -f "$norm"
    else
        log "mkimage absent — using the in-tree reference writer (uboot-script.py)"
        python3 "$UBOOT_PY" build "$cmd_src" "$out" --name "SA-02m" \
            || die "boot.scr build failed from $cmd_src"
    fi

    # Format-level, so it covers mkimage output too: a wrong flag or a future
    # mkimage change is caught exactly like a writer bug. The string grep this
    # replaces is what let two malformed boot.scr artifacts ship.
    python3 "$UBOOT_PY" validate "$out" \
        || die "generated boot.scr failed format validation: $out"
}

# ── Alice controller identity (offline copy of the clear-list) ─────────────
# The clear-list has ONE home — docs/contracts/image-identity-reset.md. This
# offline copy is duplicated in autorun.sh / autorun-fel.sh by necessity (the
# receivers run from a USB stick with no repo present); the copies are pinned
# by the alice-image-identity quality row, the same discipline as watchdog-cap.
# ca.crt.pem is the shared gateway CA, NOT board identity — never removed.
wipe_alice_enrollment() {
    local root=$1 f
    # The two globs cover the ATOMIC-WRITE SIDECARS, by shape rather than by
    # name: _write_pem / _save_pending_claim write "<path>.tmp" and only then
    # os.replace it, and config_store._atomic_write leaves a mkstemp
    # ".alice-XXXXXX" beside the conf — so a crash or ENOSPC mid-link strands a
    # file holding the private key or the donor's bindings under a name one
    # character off the literal list. Same shape as the cloud twin's
    # frpc.toml.bak* row. `*.tmp` cannot match ca.crt.pem, which must survive.
    rm -f "$root/var/lib/sa02m-alice/device.crt.pem" \
          "$root/var/lib/sa02m-alice/device.key.pem" \
          "$root/var/lib/sa02m-alice/pending_claim.json" \
          "$root/var/lib/sa02m-alice/gateway_probe.json" \
          "$root/var/lib/sa02m-alice/gateway_probe.lock" \
          "$root/var/lib/sa02m-alice"/*.tmp \
          "$root/etc/sa02m-alice"/.alice-*
    # Each file guarded — an absent one is a no-op, never an abort (a donor
    # that never linked has no client.conf; the legacy flat layout is absent on
    # any modern board).
    for f in "$root/etc/sa02m-alice/sa02m-alice-devices.conf" \
             "$root/etc/sa02m-alice-devices.conf"; do
        [ -f "$f" ] || continue
        printf '%s\n' '{' '  "rooms": [],' '  "devices": []' '}' > "$f"
    done
    for f in "$root/etc/sa02m-alice/sa02m-alice-client.conf" \
             "$root/etc/sa02m-alice-client.conf"; do
        [ -f "$f" ] || continue
        # The stand-down marker is IDENTITY, not configuration (contract §2,
        # mirroring the cloud half's §6): left in place, a clone taken from a
        # donor that was ever unlinked boots with its card reading «отвязано в
        # облаке» instead of «нет сертификата». Dropped BEFORE the
        # client_enabled guard below, so a conf carrying only the marker is
        # still cleaned.
        sed -i '/^[[:space:]]*unlinked_at[[:space:]]*=/d;/^[[:space:]]*unlinked_reason[[:space:]]*=/d;/^[[:space:]]*unlinked_reason_text[[:space:]]*=/d' "$f"
        grep -q 'client_enabled' "$f" 2>/dev/null || continue
        sed -i 's/^[[:space:]]*client_enabled[[:space:]]*=.*/client_enabled = false/' "$f"
    done
    rm -f "$root/etc/systemd/system/multi-user.target.wants/sa02m-alice-client.service"
}

# Fatal by design: this is the belt. It also covers a capture whose donor-side
# wipe did not run — `--no-id-reset`, or an older stream-after-cleanup.sh. A
# `|| true` here is exactly the fail-open that neutered the pre-2026-08-05
# boot.scr guard.
assert_alice_enrollment_clean() {
    local root=$1 f base
    # WHITELIST, not a list of the three known names: the identity dir may hold
    # ca.crt.pem and NOTHING else. A blacklist would wave through
    # device.key.pem.tmp — the atomic-write sidecar — i.e. pass an image
    # carrying the donor's private key under a name one character different,
    # which is the exact exposure this branch exists to close. It also fails
    # closed on a sidecar shape no one has invented yet.
    for f in "$root/var/lib/sa02m-alice"/* "$root/var/lib/sa02m-alice"/.[!.]*; do
        [ -e "$f" ] || continue
        base="${f##*/}"
        if [ "$base" != ca.crt.pem ]; then
            die "image identity: $base survived in /var/lib/sa02m-alice — only ca.crt.pem (the shared gateway CA) may remain there"
        fi
    done
    # The conf dir cannot be whitelisted (it legitimately holds three confs), so
    # its sidecar class is named by shape.
    for f in "$root/etc/sa02m-alice"/.alice-*; do
        [ -e "$f" ] || continue
        die "image identity: ${f#"$root"} survived — a config_store mkstemp sidecar carries the donor's bindings"
    done
    for f in "$root/etc/sa02m-alice/sa02m-alice-devices.conf" \
             "$root/etc/sa02m-alice-devices.conf"; do
        [ -f "$f" ] || continue
        if grep -q '"id"' "$f"; then
            die "image identity: a device binding survived in ${f#"$root"}"
        fi
        if ! grep -q '"devices"' "$f"; then
            die "image identity: ${f#"$root"} is not a device document"
        fi
    done
    for f in "$root/etc/sa02m-alice/sa02m-alice-client.conf" \
             "$root/etc/sa02m-alice-client.conf"; do
        [ -f "$f" ] || continue
        if grep -Eqi '^[[:space:]]*client_enabled[[:space:]]*=[[:space:]]*(true|1|yes|on)' "$f"; then
            die "image identity: client_enabled is still on in ${f#"$root"}"
        fi
    done
    if [ -e "$root/etc/systemd/system/multi-user.target.wants/sa02m-alice-client.service" ]; then
        die "image identity: sa02m-alice-client is still enabled in the image"
    fi
}

# HomeKit bridge identity — offline copy of the clear-list in
# docs/contracts/image-identity-reset.md §7 (duplicated in autorun.sh / autorun-fel.sh /
# ssh-flash-safe.sh for the same reason as the Alice block, pinned by the
# alice-image-identity quality row). The pairing store
# holds the accessory's long-term key and the paired iPhones: a clone carrying
# it IS the donor's accessory. Contents go, the dirs stay (tmpfiles.d owns
# them); interface/port and the installed software stay.
wipe_homekit_identity() {
    local root=$1
    # `.hk-*` is the atomic-write sidecar shape (fsutil.atomic_write): a torn
    # write of the pairing store is the same key under another name, and `*`
    # does not expand to dot-files.
    # A symlink AT the store is dropped, never descended: on a mounted image an
    # absolute link resolves on the HOST, and the glob would empty a host dir.
    # tmpfiles.d re-creates the real dir at boot.
    if [ -L "$root/var/lib/sa02m-homekit" ]; then
        rm -f "$root/var/lib/sa02m-homekit"
    else
        rm -f "$root/var/lib/sa02m-homekit"/* \
              "$root/var/lib/sa02m-homekit"/.hk-*
    fi
    # A symlink at the conf is never the installer's (the dir is
    # www-data-writable on the board), and on a mounted image an absolute link resolves on
    # the HOST running this script — sed -i would copy a host file into the
    # image. Drop the link instead: an absent conf reads as disabled.
    if [ -L "$root/etc/sa02m-homekit/sa02m-homekit.conf" ]; then
        rm -f "$root/etc/sa02m-homekit/sa02m-homekit.conf"
    elif [ -f "$root/etc/sa02m-homekit/sa02m-homekit.conf" ]; then
        # configparser reads the key case-insensitively and accepts `:` too.
        sed -i 's/^[[:space:]]*[Ee][Nn][Aa][Bb][Ll][Ee][Dd][[:space:]]*[=:].*/enabled = false/' \
            "$root/etc/sa02m-homekit/sa02m-homekit.conf"
    fi
    rm -f "$root/etc/systemd/system/multi-user.target.wants/sa02m-homekit.service"
}

# Fatal by design, the belt for the HomeKit half — same reason as
# assert_alice_enrollment_clean: it also covers a capture whose donor-side wipe
# did not run (`--no-id-reset` keeps the donor's machine-id, so the daemon's
# own machine-id binding would not regenerate the keys on the clone).
assert_homekit_identity_clean() {
    local root=$1 f
    # A link at the store itself: a dangling absolute one expands the entry
    # globs below to nothing, so it is checked by name first.
    if [ -L "$root/var/lib/sa02m-homekit" ]; then
        die "image identity: /var/lib/sa02m-homekit is a symlink — the HomeKit pairing store must be a plain dir or absent"
    fi
    # Nothing may remain in the state dir — not a whitelist of known names but
    # an empty one, so a sidecar shape nobody has invented yet also stops the
    # build. `-L` too: a dangling link is still an entry.
    for f in "$root/var/lib/sa02m-homekit"/* "$root/var/lib/sa02m-homekit"/.[!.]* \
             "$root/var/lib/sa02m-homekit"/..?*; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        die "image identity: ${f#"$root"} survived — the HomeKit pairing store must be empty in an image"
    done
    f="$root/etc/sa02m-homekit/sa02m-homekit.conf"
    if [ -L "$f" ]; then
        die "image identity: ${f#"$root"} is a symlink — the HomeKit conf must be a regular file or absent"
    fi
    if [ -f "$f" ] && grep -Eiq '^[[:space:]]*enabled[[:space:]]*[=:][[:space:]]*(1|true|yes|on)[[:space:]]*$' "$f"; then
        die "image identity: the HomeKit bridge is still enabled in ${f#"$root"}"
    fi
    # `-L` as well as `-e`: the wants entry is an ABSOLUTE link, which `-e`
    # resolves on the host running this script, not in the image.
    f="$root/etc/systemd/system/multi-user.target.wants/sa02m-homekit.service"
    if [ -e "$f" ] || [ -L "$f" ]; then
        die "image identity: sa02m-homekit is still enabled in the image"
    fi
}

# Home Connect sign-in — offline copy of the clear-list in
# docs/contracts/image-identity-reset.md §8 (no repo on the media, so the block is
# duplicated and pinned by the alice-image-identity quality row, part C). The
# state dir holds the OAuth refresh token of the donor's BSH account: a clone
# carrying it reads the donor household's appliances. Contents go, the dirs
# stay (tmpfiles.d owns them); the Client ID and the installed software stay.
wipe_agent_api_identity() {
    local root="${1:-}"
    rm -f "$root/etc/sa02m-agent-api/tokens.json"
    if [ -L "$root/etc/sa02m-agent-api/root-cap" ]; then
        rm -f "$root/etc/sa02m-agent-api/root-cap"
    else
        rm -f "$root/etc/sa02m-agent-api/root-cap"/*
    fi
    rm -f "$root/etc/systemd/system/multi-user.target.wants/sa02m-agent-api.service"
}

wipe_homeconnect_identity() {
    local root=$1
    # `.hc-*` is the atomic-write sidecar shape (fsutil.atomic_write): a torn
    # write of the token file is the same secret under another name, and `*`
    # does not expand to dot-files.
    # A symlink AT the state dir is dropped, never descended: on a mounted image
    # an absolute link resolves on the HOST, and the glob would empty a host dir.
    # tmpfiles.d re-creates the real dir at boot.
    if [ -L "$root/var/lib/sa02m-homeconnect" ]; then
        rm -f "$root/var/lib/sa02m-homeconnect"
    else
        rm -f "$root/var/lib/sa02m-homeconnect"/* \
              "$root/var/lib/sa02m-homeconnect"/.hc-*
    fi
    # A symlink at the conf is never the installer's (the dir is
    # www-data-writable on the board), and on a mounted image an absolute link resolves on
    # the HOST running this script — sed -i would copy a host file into the
    # image. Drop the link instead: an absent conf reads as disabled.
    if [ -L "$root/etc/sa02m-homeconnect/sa02m-homeconnect.conf" ]; then
        rm -f "$root/etc/sa02m-homeconnect/sa02m-homeconnect.conf"
    elif [ -f "$root/etc/sa02m-homeconnect/sa02m-homeconnect.conf" ]; then
        # configparser reads the key case-insensitively and accepts `:` too.
        sed -i 's/^[[:space:]]*[Ee][Nn][Aa][Bb][Ll][Ee][Dd][[:space:]]*[=:].*/enabled = false/' \
            "$root/etc/sa02m-homeconnect/sa02m-homeconnect.conf"
    fi
    rm -f "$root/etc/systemd/system/multi-user.target.wants/sa02m-homeconnect.service"
}

# Fatal by design, the belt for the Home Connect half — same reason as
# assert_homekit_identity_clean: it also covers a capture whose donor-side
# wipe did not run. Unlike HomeKit there is no machine-id self-heal at all: a
# token that reaches an image IS the donor's account on every clone.
assert_homeconnect_identity_clean() {
    local root=$1 f
    # A link at the state dir itself: a dangling absolute one expands the entry
    # globs below to nothing, so it is checked by name first.
    if [ -L "$root/var/lib/sa02m-homeconnect" ]; then
        die "image identity: /var/lib/sa02m-homeconnect is a symlink — the Home Connect state dir must be a plain dir or absent"
    fi
    # Nothing may remain in the state dir — not a whitelist of known names but
    # an empty one. `-L` too: a dangling link is still an entry.
    for f in "$root/var/lib/sa02m-homeconnect"/* "$root/var/lib/sa02m-homeconnect"/.[!.]* \
             "$root/var/lib/sa02m-homeconnect"/..?*; do
        [ -e "$f" ] || [ -L "$f" ] || continue
        die "image identity: ${f#"$root"} survived — the Home Connect state dir must be empty in an image"
    done
    f="$root/etc/sa02m-homeconnect/sa02m-homeconnect.conf"
    if [ -L "$f" ]; then
        die "image identity: ${f#"$root"} is a symlink — the Home Connect conf must be a regular file or absent"
    fi
    if [ -f "$f" ] && grep -Eiq '^[[:space:]]*enabled[[:space:]]*[=:][[:space:]]*(1|true|yes|on)[[:space:]]*$' "$f"; then
        die "image identity: the Home Connect client is still enabled in ${f#"$root"}"
    fi
    # `-L` as well as `-e`: the wants entry is an ABSOLUTE link, which `-e`
    # resolves on the host running this script, not in the image.
    f="$root/etc/systemd/system/multi-user.target.wants/sa02m-homeconnect.service"
    if [ -e "$f" ] || [ -L "$f" ]; then
        die "image identity: sa02m-homeconnect is still enabled in the image"
    fi
}

mnt=""
boot_mnt=""
vendor_evidence_dir=""
loop=$(losetup --partscan -f --show "$IMG") || die "losetup failed"
cleanup() {
    if [ -n "$vendor_evidence_dir" ]; then
        rm -f -- "$vendor_evidence_dir/source.json"
        rmdir -- "$vendor_evidence_dir" || true
    fi
    [ -n "$boot_mnt" ] && umount "$boot_mnt" 2>/dev/null || true
    [ -n "$mnt" ] && umount "$mnt" 2>/dev/null || true
    losetup -d "$loop" 2>/dev/null || true
    [ -n "$boot_mnt" ] && rmdir "$boot_mnt" 2>/dev/null || true
    [ -n "$mnt" ] && rmdir "$mnt" 2>/dev/null || true
}
trap cleanup EXIT

mnt=$(mktemp -d /tmp/sa02m-firstboot-XXXXXX)
boot_mnt=$(mktemp -d /tmp/sa02m-boot-XXXXXX)
rootpart="${loop}p2"
bootpart="${loop}p1"
for _ in 1 2 3 4 5 6 7 8; do
    [ -b "$rootpart" ] && break
    # older losetup: /dev/mapper/loopXp2 via kpartx
    sleep 1
done
if [ ! -b "$rootpart" ]; then
    kpartx -av "$loop" >/dev/null 2>&1 || true
    base=$(basename "$loop")
    bootpart="/dev/mapper/${base}p1"
    rootpart="/dev/mapper/${base}p2"
fi
[ -b "$rootpart" ] || die "no p2 on $loop"
mount "$rootpart" "$mnt" || die "mount $rootpart failed"
log "mounted $rootpart -> $mnt"
# Verify the complete commissioning allowlist before changing this image.
python3 -I -B "$SCRIPT_DIR/sanitize-bench-staging.py" --root "$mnt" --device "$rootpart" --image "$IMG" --apply \
    || die "offline bench sanitation failed"
python3 -I -B "$SCRIPT_DIR/sanitize-bench-staging.py" --root "$mnt" --device "$rootpart" --image "$IMG" --check \
    || die "commissioning residues remain in the offline copy"

python3 -I -B "$SCRIPT_DIR/sanitize-factory-logs.py" --root "$mnt" --device "$rootpart" --image "$IMG" --apply \
    || die "offline donor log sanitation failed"
python3 -I -B "$SCRIPT_DIR/sanitize-factory-logs.py" --root "$mnt" --device "$rootpart" --image "$IMG" --check \
    || die "donor boot or login records remain in the offline copy"

# Keep privately on the build host; callers can retain it for a later post-seal check.
vendor_fingerprints="${SA02M_FACTORY_VENDOR_FINGERPRINTS:-}"
if [ -z "$vendor_fingerprints" ]; then
    vendor_evidence_dir=$(mktemp -d /tmp/sa02m-vendor-source-XXXXXXXX)
    vendor_fingerprints="$vendor_evidence_dir/source.json"
fi
python3 -I -B "$SCRIPT_DIR/sanitize-codesys-state.py" --root "$mnt" --device "$rootpart" --image "$IMG" --apply --fingerprints "$vendor_fingerprints" \
    || die "offline CodeMeter and PLC sanitation failed"
python3 -I -B "$SCRIPT_DIR/sanitize-codesys-state.py" --root "$mnt" --device "$rootpart" --image "$IMG" --check --fingerprints "$vendor_fingerprints" \
    || die "offline CodeMeter and PLC sanitation verification failed"


[ -b "$bootpart" ] || die "no p1 on $loop"
if command -v fsck.vfat >/dev/null 2>&1; then
    fsck.vfat -a "$bootpart" >/dev/null 2>&1 || true
fi
mount -o rw "$bootpart" "$boot_mnt" || die "mount $bootpart failed"
log "mounted $bootpart -> $boot_mnt"

install -d "$mnt/etc/systemd/system" \
           "$mnt/etc/systemd/system.conf.d" \
           "$mnt/etc/systemd/system/basic.target.wants" \
           "$mnt/etc/systemd/system/multi-user.target.wants" \
           "$mnt/usr/local/sbin" \
           "$mnt/usr/local/bin"

# ── scripts ───────────────────────────────────────────────────────────────
install -m 755 "$ETC/sa02m-rootfs-expand.sh"          "$mnt/usr/local/sbin/sa02m-rootfs-expand.sh"
install -m 644 "$ETC/systemd/sa02m-rootfs-expand.service" \
    "$mnt/etc/systemd/system/sa02m-rootfs-expand.service"

install -m 755 "$ETC/fix-eth.sh"                     "$mnt/usr/local/bin/fix-eth.sh"
install -m 644 "$ETC/fix-eth@.service"               "$mnt/etc/systemd/system/fix-eth@.service"
[ -f "$ETC/fix-eth.service" ] && install -m 644 "$ETC/fix-eth.service" \
    "$mnt/etc/systemd/system/fix-eth.service"

install -m 755 "$ETC/net-watchdog.sh"                 "$mnt/usr/local/bin/net-watchdog.sh"
install -m 644 "$ETC/net-watchdog.service"            "$mnt/etc/systemd/system/net-watchdog.service"
install -m 755 "$SBIN_SRC/sa02m-link-monitor.sh"      "$mnt/usr/local/sbin/sa02m-link-monitor.sh"
install -m 644 "$ETC/systemd/sa02m-link-monitor.service" \
    "$mnt/etc/systemd/system/sa02m-link-monitor.service"

install -m 755 "$ETC/sa02m-userspace-watchdog.sh"     "$mnt/usr/local/sbin/sa02m-userspace-watchdog"
install -m 644 "$ETC/systemd/sa02m-userspace-watchdog.service" \
    "$mnt/etc/systemd/system/sa02m-userspace-watchdog.service"
[ -f "$ETC/sa02m_userspace_watchdog.conf" ] && install -m 644 "$ETC/sa02m_userspace_watchdog.conf" \
    "$mnt/etc/sa02m_userspace_watchdog.conf"

install -m 755 "$ETC/sa02m-failure-monitor.sh"        "$mnt/usr/local/sbin/sa02m-failure-monitor"
install -m 644 "$ETC/sa02m-failure-monitor.service"   "$mnt/etc/systemd/system/sa02m-failure-monitor.service"
[ -f "$ETC/sa02m_failure_monitor.conf" ] && install -m 644 "$ETC/sa02m_failure_monitor.conf" \
    "$mnt/etc/sa02m_failure_monitor.conf"

install -m 755 "$SBIN_SRC/sa02m-eth-coldboot.sh"      "$mnt/usr/local/sbin/sa02m-eth-coldboot.sh"
install -m 644 "$ETC/systemd/sa02m-eth-coldboot.service" \
    "$mnt/etc/systemd/system/sa02m-eth-coldboot.service"

# ── FAT boot script: working boards require threadirqs for i2c-2/PCA9536 ────
# The default payload has no DTB fallback chain — it loads exactly zImage +
# sun8i-a40i-sk.dtb. Writing it onto a FAT that lacks either name produces a
# board that reaches U-Boot and stops there (docs/contracts/uboot-boot-script.md).
for _f in zImage sun8i-a40i-sk.dtb; do
    [ -f "$boot_mnt/$_f" ] || die "FAT p1 has no $_f — the boot script requires it by exact name"
done
tmp_bootscr=$(mktemp /tmp/sa02m-boot.scr.XXXXXX)
build_bootscr "$tmp_bootscr"
install -m 644 "$tmp_bootscr" "$boot_mnt/boot.scr"
install -d "$mnt/usr/local/share/sa02m"
install -m 644 "$tmp_bootscr" "$mnt/usr/local/share/sa02m/boot.scr"
rm -f "$tmp_bootscr"
log "boot.scr: installed canonical bootargs with threadirqs"

# ── RuntimeWatchdog drop-in (sun4i hardware cap 16s → 15s) ────────────────
# Значения fallback-ветки обязаны совпадать с эталоном
# etc/systemd/sa02m-watchdog.conf (там обоснование); стережёт
# .ai-dev/quality/checks/watchdog-cap.sh.
if [ -f "$ETC/systemd/sa02m-watchdog.conf" ]; then
    install -m 644 "$ETC/systemd/sa02m-watchdog.conf" \
        "$mnt/etc/systemd/system.conf.d/sa02m-watchdog.conf"
else
    printf '%s\n' '[Manager]' 'RuntimeWatchdogSec=15s' 'RebootWatchdogSec=16s' \
        > "$mnt/etc/systemd/system.conf.d/sa02m-watchdog.conf"
fi
sed -i 's/^RuntimeWatchdogSec=/#RuntimeWatchdogSec=/' \
    "$mnt/etc/systemd/system.conf" 2>/dev/null || true

# ── Drop permanent /dev/null masks that destroy /etc unit files ───────────
for u in sa02m-userspace-watchdog sa02m-failure-monitor net-watchdog sa02m-link-monitor \
         sa02m-eth-coldboot sa02m-rootfs-expand; do
    if [ -L "$mnt/etc/systemd/system/${u}.service" ]; then
        tgt=$(readlink "$mnt/etc/systemd/system/${u}.service" 2>/dev/null || true)
        if [ "$tgt" = "/dev/null" ]; then
            rm -f "$mnt/etc/systemd/system/${u}.service"
            log "removed stale mask: ${u}.service"
        fi
    fi
done

# ── Enable expand on multi-user (NOT basic — must not gate networking) ─────
rm -f "$mnt/etc/systemd/system/basic.target.wants/sa02m-rootfs-expand.service"
ln -sfn /etc/systemd/system/sa02m-rootfs-expand.service \
    "$mnt/etc/systemd/system/multi-user.target.wants/sa02m-rootfs-expand.service"
# Mask armbian-resize (Conflicts + symlink) — prevents udev settle storm
ln -sfn /dev/null "$mnt/etc/systemd/system/armbian-resize-filesystem.service"
rm -f "$mnt/etc/systemd/system/basic.target.wants/armbian-resize-filesystem.service" \
      "$mnt/lib/systemd/system/basic.target.wants/armbian-resize-filesystem.service" 2>/dev/null || true

for u in net-watchdog sa02m-link-monitor sa02m-userspace-watchdog sa02m-failure-monitor sa02m-eth-coldboot; do
    ln -sfn "/etc/systemd/system/${u}.service" \
        "$mnt/etc/systemd/system/multi-user.target.wants/${u}.service"
done
# eth1-only coldboot superseded by sa02m-eth-coldboot
rm -f "$mnt/etc/systemd/system/multi-user.target.wants/sa02m-eth1-coldboot.service" 2>/dev/null || true

# Force first-boot expand + PHY path on next boot after flash
rm -f "$mnt/var/lib/sa02m-rootfs-expand.done"
touch "$mnt/root/.not_logged_in_yet" 2>/dev/null || true

# Wipe donor cloud enrollment so clones are not "already in cloud"
log "wipe cloud enrollment in image"
mkdir -p "$mnt/etc/sa02m-cloud"
chmod 750 "$mnt/etc/sa02m-cloud"
rm -f "$mnt/etc/sa02m-cloud/device_secret" \
      "$mnt/etc/sa02m-cloud/frpc.toml" \
      "$mnt/etc/sa02m-cloud"/frpc.toml.bak* \
      "$mnt/etc/sa02m-cloud"/.frpc.toml.tmp.* \
      "$mnt/etc/sa02m-cloud/pair_request" \
      "$mnt/etc/sa02m-cloud/activation_token"
cat > "$mnt/etc/sa02m-cloud/agent.conf" <<'EOF'
[cloud]
api_url = https://cloud.cyntron.ru/api/v1
server_host = cloud.cyntron.ru
enrolled = false
device_id =
heartbeat_interval = 30

[device]
serial =
web_port = 9999
EOF
chmod 640 "$mnt/etc/sa02m-cloud/agent.conf"

# ── Wipe donor Alice identity so clones are not the donor's controller ─────
# UNCONDITIONAL and fatal — there is no flag here on purpose: a security clear
# must not be skippable by a test flag (--no-id-reset governs the DONOR, not
# the artifact). docs/contracts/image-identity-reset.md §5.
log "wipe Alice controller identity in image"
alice_had_ca=0
if [ -f "$mnt/var/lib/sa02m-alice/ca.crt.pem" ]; then alice_had_ca=1; fi
wipe_alice_enrollment "$mnt"
assert_alice_enrollment_clean "$mnt"
if [ "$alice_had_ca" = 1 ] && [ ! -f "$mnt/var/lib/sa02m-alice/ca.crt.pem" ]; then
    die "image identity: ca.crt.pem was removed — that is the SHARED gateway CA, not board identity; every clone's client would break"
fi

# ── Wipe donor HomeKit bridge identity (contract §7) ───────────────────────
# UNCONDITIONAL and fatal, for the same reason as the Alice block above.
log "wipe HomeKit bridge identity in image"
wipe_homekit_identity "$mnt"
assert_homekit_identity_clean "$mnt"

# ── Wipe donor Home Connect sign-in (contract §8) ──────────────────────────
# UNCONDITIONAL and fatal, for the same reason as the blocks above.
log "wipe Home Connect sign-in in image"
wipe_homeconnect_identity "$mnt"
wipe_agent_api_identity "$mnt"
assert_homeconnect_identity_clean "$mnt"
sanitize_network_identity "$mnt"
log "image identity: clean"

# Mandatory also for donor captures, independently of the rootfs builder.
bash "$SBIN_SRC/sa02m-rootfs-policy.sh" offline "$mnt" "$rootpart" \
    || die "offline rootfs policy failed"
bash "$SBIN_SRC/sa02m-rootfs-policy.sh" check "$mnt" "$rootpart" \
    || die "offline rootfs policy verification failed"

sync
log "OK: first-boot patch applied to $(basename "$IMG")"
# umount via trap
