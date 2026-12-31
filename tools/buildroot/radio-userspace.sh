#!/bin/bash
# Install only explicitly selected prerequisites on a prepared Noble armhf host.
# Mesh service activation is always separate and bound to a verified adapter.
set -euo pipefail
root=$(cd "$(dirname "$0")/../.." && pwd)
src="$root/opt/sa02m-radio"
cd "$src/linux"
case "${1:-}" in
    check|ble|mesh) ;;
    *) echo 'Usage: radio-userspace.sh check|ble|mesh' >&2; exit 2 ;;
esac
awk 'NF == 2 {n=split($2,p,"/"); print $1 "  " p[n]}' "$src/linux-armhf.lock" | sha256sum -c -
for file in bluez_5.72-0ubuntu5.8_armhf.deb bluez-meshd_5.72-0ubuntu5.8_armhf.deb libell0_0.64-1_armhf.deb; do
    test "$(dpkg-deb -f "$file" Architecture)" = armhf
done
if [ "$1" = check ]; then exit 0; fi
test "$(id -u)" = 0
test "$(dpkg --print-architecture)" = armhf
grep -q '^VERSION_CODENAME=noble$' /etc/os-release
if [ "$1" = mesh ]; then
    # The generic D-Bus launcher must not activate Mesh on an arbitrary HCI.
    test -x /usr/libexec/bluetooth/bluetooth-meshd || {
        echo "Dedicated bluetooth-meshd required. See docs/plans/radio-bluez.md." >&2
        exit 1
    }
    test -f /opt/sa02m-radio/mesh_daemon.py
    install -m 0644 "$root/tools/buildroot/sa02m-mesh@.service" /etc/systemd/system/
    systemctl daemon-reload
    exit 0
fi
# Refuse to overwrite firmware already supplied by a board-specific image.
for f in rtl8761bu_fw.bin rtl8761bu_config.bin; do
    dst="/lib/firmware/rtl_bt/$f"
    if [[ -e "$dst" || -L "$dst" ]]; then
        cmp "$f" "$dst" || { echo "Conflicting firmware: $dst" >&2; exit 1; }
    fi
done
if ! dpkg-query -W -f='${Status}' bluez 2>/dev/null | grep -x 'install ok installed' >/dev/null; then
    apt-get -y --no-download --no-upgrade --no-remove --no-install-recommends install "$PWD/bluez_5.72-0ubuntu5.8_armhf.deb"
fi
install -d -o root -g root -m 0755 /lib/firmware/rtl_bt /usr/share/doc/sa02m-radio
install -m 0644 LICENCE.rtlwifi-firmware.txt /usr/share/doc/sa02m-radio/
for f in rtl8761bu_fw.bin rtl8761bu_config.bin; do
    dst="/lib/firmware/rtl_bt/$f"
    if [ ! -e "$dst" ]; then
        install -m 0644 "$f" "$dst.tmp.$$"
        mv -T -- "$dst.tmp.$$" "$dst"
    fi
done
systemctl is-active bluetooth.service || echo "Start bluetooth.service for LE after checking existing adapter ownership."
