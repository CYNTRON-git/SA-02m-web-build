#!/bin/sh
# FEL mdev starts this file as /mnt/autorun.sh in the recovery initramfs.
set -eu
# BusyBox ash supports pipefail. A failed eMMC read must fail the hash pipeline.
# shellcheck disable=SC3040
set -o pipefail
media=/mnt
target=/dev/mmcblk2
sys=/sys/class/block/mmcblk2
lock=/tmp/sa02m-sealed-flash
image=$media/sdcard.img
# The assembler fills this from the exact SEALED-FEL file in each kit.
receipt_pin=
log_failed=0
write_started=0
mounted=
log=
log_line() {
    [ -n "$log" ] || return 0
    # Never append to a replacement volume, even if /dev/sda1 was reused.
    [ -f "$log" ] && [ ! -L "$log" ] && [ "$(awk '$5=="/mnt"{print $1 ":" $3}' /proc/self/mountinfo)" = "${usb_identity%:*}" ] || return 1
    # Open for each record. An open writable log would prevent remount,ro.
    printf '%s\n' "$*" | dd conv=fsync status=none >>"$log"
}
die() {
    if [ "$write_started" = 1 ]; then
        log_line "FAILED: $*" || :
    else
        log_line "STOP: $*" || :
    fi
    echo "FEL ERROR: $*" >&2
    exit 1
}
stage() {
    if ! log_line "$*"; then
        [ "$write_started" = 1 ] || die 'cannot persist USB status'
        # An unavailable journal must not suppress direct readback and FAT/ext4 checks.
        log_failed=1
        echo 'FEL WARNING: USB log unavailable' >&2
    fi
    echo "$*"
}
start_log() {
    status_file=$media/SA02M-STATUS.TXT
    header='SA02M 1ETH sealed FEL v1'
    [ ! -L "$status_file" ] || die 'unsafe status path'
    if [ -e "$status_file" ]; then
        [ -f "$status_file" ] && [ "$(stat -c %s "$status_file")" -le 65536 ] &&
            IFS= read -r first < "$status_file" && [ "$first" = "$header" ] ||
            die 'unexpected or oversized status file'
    else
        printf '%s\n' "$header" | dd of="$status_file" conv=fsync status=none ||
            die 'cannot create USB status'
    fi
    log=$status_file
    stage 'START: waiting for recovery startup and eMMC'
}
cleanup() {
    [ -z "$mounted" ] || umount "$mounted" || return 1
    # An interrupted write or failed readback needs a fresh recovery boot.
    [ "$write_started" = 1 ] || rmdir "$lock/view" "$lock"
}
digest() {
    value=$(sha256sum < "$1") || return 1
    printf '%s\n' "${value%% *}"
}
hex() {
    case "$1" in ''|*[!0-9a-f]*) return 1;; esac
    [ "${#1}" -eq 64 ]
}
whole_number() {
    case "$1" in ''|0*|*[!0-9]*) return 1;; esac
    [ "${#1}" -le 12 ]
}
# The only disk mounted by this RAM recovery must be its USB source. Refuse
# an installed OS, a mounted eMMC or an active swap before opening the target.
usb_mount() {
    awk -v mode="$1" '$5=="/" && $3~/^0:/ {for(i=7;i<=NF;i++) if($i=="-" && $(i+1)~/^(rootfs|ramfs|tmpfs)$/) root++}
         $5=="/mnt" {sources++; for(i=7;i<=NF;i++) if($i=="-" && $(i+1)=="exfat" && $(i+2)~/^\/dev\/sd[a-z][1-9][0-9]*$/ && $3!~/^0:/ && $6~("^"mode"(,|$)")) {usb++; node=$1 ":" $3 ":" $(i+2)}}
         $3!~/^0:/ && $5!="/mnt" {bad=1}
         END {if (!(root==1 && sources==1 && usb==1 && !bad)) exit 1; print node}' /proc/self/mountinfo || return 1
}
topology() {
    [ "$(usb_mount rw)" = "$usb_identity" ] || return 1
    [ ! -e /proc/swaps ] || awk 'NR>1 {exit 1}' /proc/swaps || return 1
    [ -b "$target" ] && [ ! -L "$target" ] && [ "$(cat "$sys/device/type")" = MMC ] &&
        [ "$(cat "$sys/removable")" = 0 ]
}
# S10mdev can start us before rcS reaches S50ums, which exports the eMMC.
# A later hot-plug sees the PID 1 console only after sysinit has returned.
startup_snapshot() {
    starting=0
    console_ready=0
    for cmdline in /proc/[0-9]*/cmdline; do
        task=${cmdline%/cmdline}
        console=0
        {
            # Stock FEL runs BusyBox ash. Its read -d accepts NUL separators.
            # shellcheck disable=SC3045
            while IFS= read -r -d '' arg; do
                case "$arg" in
                    /etc/init.d/rcS|/etc/init.d/S50ums) starting=1 ;;
                    /sbin/getty|getty|/bin/login|login|-sh|-ash) console=1 ;;
                esac
            done
            :
        } 2>/dev/null < "$cmdline" || { [ ! -d "$task" ] && continue; return 1; }
        if [ "$console" = 1 ] && [ -r "$task/status" ]; then
            parent=$(awk '/^PPid:/ {print $2}' "$task/status") || continue
            if [ "$parent" = 1 ]; then
                case "$(readlink "$task/fd/0" 2>/dev/null)" in
                    /dev/console|/dev/ttyS0) console_ready=1 ;;
                esac
            fi
        fi
    done
}
wait_startup() {
    # shellcheck disable=SC3045
    printf 'probe\0' | (IFS= read -r -d '' arg && [ "$arg" = probe ]) ||
        die 'recovery shell cannot read startup arguments'
    n=0
    while :; do
        startup_snapshot || die 'cannot inspect recovery startup'
        if [ "$starting" = 1 ]; then
            seen=1
        elif [ "$seen" = 1 ] || [ "$console_ready" = 1 ]; then
            return 0
        elif [ ! -e /etc/init.d/rcS ] && [ ! -L /etc/init.d/rcS ] &&
             [ ! -e /etc/init.d/S50ums ] && [ ! -L /etc/init.d/S50ums ]; then
            # A minimal RAM init can launch the USB handler directly.
            return 0
        fi
        [ "$n" -lt 60 ] || die 'recovery startup timeout'
        sleep 1
        n=$((n+1))
    done
}
wait_emmc() {
    n=0
    while [ ! -e "$target" ] || [ ! -e "$sys/device/type" ] ||
          [ ! -e "$sys/removable" ] || [ ! -e "$sys/size" ] ||
          [ "$(cat "$sys/size")" = 0 ]; do
        [ "$n" -lt 15 ] || die 'eMMC detection timeout'
        sleep 1
        n=$((n+1))
    done
}
release_export() {
    n=0
    while [ -d /sys/module/g_mass_storage ]; do
        # Never force module removal. A PC may still be closing the LUN.
        rmmod g_mass_storage || :
        [ -d /sys/module/g_mass_storage ] || return 0
        [ "$n" -lt 4 ] || die 'USB mass storage is still exporting eMMC'
        sleep 1
        n=$((n+1))
    done
}
mkdir "$lock" || die 'flash already running'
mkdir "$lock/view" || die 'cannot create verifier mount point'
trap 'cleanup' EXIT
trap 'die interrupted' HUP INT TERM
usb_identity=$(usb_mount rw) || die 'unexpected recovery root or USB mount'
usb_node=${usb_identity##*:}
# rcS can finish during the first USB fsync. Keep evidence only from a
# complete snapshot. Always take another one after the log is available.
seen=0
if startup_snapshot; then seen=$starting; fi
start_log
for cmd in awk cat dd mkdir mount partprobe readlink reboot rmdir rmmod sha256sum sleep stat sync umount wc; do
    command -v "$cmd" >/dev/null || die "missing recovery command: $cmd"
done
wait_startup
wait_emmc
topology || die 'unexpected recovery root, mounted disk, swap or eMMC identity'
receipt=$media/SEALED-FEL
[ -f "$receipt" ] && [ ! -L "$receipt" ] && [ -f "$image" ] && [ ! -L "$image" ] || die 'missing sealed payload'
if [ -n "$receipt_pin" ]; then
    hex "$receipt_pin" && [ "$(digest "$receipt")" = "$receipt_pin" ] || die 'sealed receipt checksum mismatch'
fi
IFS=' ' read -r format bytes raw boot seal selector extra < "$receipt" || die 'invalid receipt'
if [ "$format" != SA02M-SEALED-FEL-1 ] || [ -n "$extra" ] || ! whole_number "$bytes" ||
   ! hex "$raw" || ! hex "$boot" || ! hex "$seal" || ! hex "$selector"; then
    die 'invalid receipt fields'
fi
[ "$(wc -l < "$receipt")" -eq 1 ] || die 'invalid receipt lines'
[ "$(stat -c '%s' "$image")" = "$bytes" ] || die 'source size mismatch'
sectors=$(cat "$sys/size") || die 'eMMC capacity unavailable'
whole_number "$sectors" && [ "$((bytes % 512))" -eq 0 ] && [ "$((bytes / 512))" -le "$sectors" ] || die 'image does not fit eMMC'
[ -f "$media/boot.scr" ] && [ ! -L "$media/boot.scr" ] && [ "$(digest "$media/boot.scr")" = "$boot" ] || die 'source boot script mismatch'
stage 'RELEASE: disconnecting eMMC from USB mass storage'
release_export
topology || die 'target became busy'
[ ! -d /sys/module/g_mass_storage ] || die 'USB mass storage export returned'
stage "CHECK: sdcard.img $bytes bytes"
[ "$(digest "$image")" = "$raw" ] || die 'source checksum mismatch'
topology || die 'target became busy'
[ "$(cat "$sys/size")" = "$sectors" ] || die 'eMMC capacity changed'
stage "WRITE: FEL writing $bytes verified bytes to $target"
topology || die 'target became busy'
[ ! -d /sys/module/g_mass_storage ] || die 'USB mass storage export returned'
write_started=1
dd if="$image" of="$target" bs=4M iflag=count_bytes count="$bytes" conv=notrunc,fsync || die 'write failed'
sync || die 'sync failed'
stage "READBACK: checking $bytes bytes"
# Direct I/O bypasses the Linux block cache. count_bytes includes the
# final partial 4 MiB block without hashing the unused eMMC tail.
readback=$(dd if="$target" bs=4M iflag=direct,count_bytes count="$bytes" status=none | sha256sum) || die 'eMMC readback failed'
[ "${readback%% *}" = "$raw" ] || die 'eMMC readback checksum mismatch'
stage 'PARTITIONS: checking FAT and sealed ext4'
partprobe "$target" || die 'partition-table reload failed'
view=$lock/view
for suffix in p1 p2; do
    n=0
    while [ ! -b "${target}$suffix" ] && [ "$n" -lt 5 ]; do sleep 1; n=$((n+1)); done
    [ -b "${target}$suffix" ] || die "missing eMMC partition $suffix"
done
mount -t vfat -o ro "${target}p1" "$view" || die 'failed to mount FAT read-only'
mounted=$view
[ -f "$view/boot.scr" ] && [ "$(digest "$view/boot.scr")" = "$boot" ] || die 'installed boot script mismatch'
umount "$view" || die 'FAT unmount failed'
mounted=
mount -t ext4 -o ro,noload "${target}p2" "$view" || die 'failed to mount sealed ext4 read-only'
mounted=$view
state=$view/var/lib/sa02m-runtime-transition/image-epoch.json
active=$view/var/lib/sa02m-python-activation/current.json
for file in "$state" "$active"; do [ -f "$file" ] && [ ! -L "$file" ] || die 'missing installed runtime authority'; done
[ "$(digest "$state")" = "$seal" ] && [ "$(digest "$active")" = "$selector" ] || die 'installed runtime seal or selector mismatch'
umount "$view" || die 'ext4 unmount failed'
mounted=
[ "$log_failed" = 0 ] || die 'readback complete but progress logging failed'
stage "VERIFIED: $bytes $raw"
stage 'REBOOT: remounting USB read-only before reset'
[ "$log_failed" = 0 ] || die 'cannot persist final verification'
sync || die 'final sync failed'
cd /
if ! mount -o remount,ro "$usb_node" "$media"; then
    sync || die 'final sync failed'
    sleep 1
    [ "$(usb_mount rw)" = "$usb_identity" ] || die 'USB mount changed before retry'
    mount -o remount,ro "$usb_node" "$media" || die 'cannot remount USB read-only'
fi
[ "$(usb_mount ro)" = "$usb_identity" ] || die 'cannot confirm read-only USB'
log=
# Keep the exclusive RAM directory through reboot, even when the reboot
# request fails or returns before reset. A repeated mdev event must not write.
trap - EXIT HUP INT TERM
echo 'FEL verified complete eMMC range, FAT boot script and sealed ext4. Rebooting.'
reboot -f
