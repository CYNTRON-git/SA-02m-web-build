#!/bin/bash
# Enroll only the stand on which the operator explicitly runs this script.
set -euo pipefail
PATH=/usr/sbin:/usr/bin:/sbin:/bin
umask 077
cd "$(dirname "$0")"
[[ $EUID == 0 && $# == 1 && $1 == --enable-for-this-stand ]] || exit 64
[[ -d /opt/hardpy_tests && -f /var/lib/sa02m-stand/analytics.db ]]
[[ $(findmnt -n -o SOURCE /) == /dev/mmcblk2p2 ]]
[[ $(cat /sys/block/mmcblk2/device/cid) =~ ^[a-fA-F0-9]{32}$ ]]
for cmd in sha256sum modprobe swapon mkswap systemd-analyze systemctl flock lsblk; do
    command -v "$cmd" >/dev/null
done
work=$(mktemp -d)
trap 'rm -f -- "$work/pin"; rmdir "$work"' EXIT
sha256sum /sys/block/mmcblk2/device/cid | cut -d' ' -f1 >"$work/pin"
tool=/usr/local/libexec/sa02m-stand-zram
unit=/etc/systemd/system/sa02m-stand-zram.service
pin=/etc/sa02m-stand-zram.cid
check_target() {
    [[ ! -L $2 ]] || return 1
    if [[ -e $2 ]]; then
        [[ -f $2 && $(stat -c %u "$2") == 0 ]] && cmp -s "$1" "$2" || {
            echo "Refusing to replace existing $2" >&2
            return 1
        }
    fi
}
startup=80-stand-startup.conf
consumers=(sa02m-stand-api sa02m-devices-logger)
for name in "${consumers[@]}"; do
    [[ -f /etc/systemd/system/$name.service ]]
    dir=/etc/systemd/system/$name.service.d
    [[ ! -L $dir ]]
    check_target "$startup" "$dir/$startup"
done
check_target "$work/pin" "$pin"
check_target sa02m-stand-zram "$tool"
check_target sa02m-stand-zram.service "$unit"
install -o root -g root -m 0600 "$work/pin" "$pin"
install -o root -g root -m 0755 sa02m-stand-zram "$tool"
"$tool" --check
systemd-analyze verify "$PWD/sa02m-stand-zram.service"
install -o root -g root -m 0644 sa02m-stand-zram.service "$unit"
for name in "${consumers[@]}"; do
    dir=/etc/systemd/system/$name.service.d
    if [[ ! -d $dir ]]; then
        install -d -o root -g root -m 0755 "$dir"
    fi
    install -o root -g root -m 0644 "$startup" "$dir/$startup"
done
systemctl daemon-reload
systemctl enable sa02m-stand-zram.service
echo 'Enabled for next boot. Existing memory configuration left in place.'
