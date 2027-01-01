#!/bin/bash
# Add a CDC transport to the installed OpenSSH server. No new users or keys.
set -euo pipefail
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
. "$base/scripts/lib.sh"
test "$(id -u)" = 0
test -x /usr/sbin/sshd
test -x /usr/bin/python3.12
unit=sa02m-usb-ssh.service
dest=/etc/systemd/system/$unit
rule=/etc/udev/rules.d/80-sa02m-usb-ssh.rules
if [ -L "$dest" ]; then
    echo "Preserving linked or masked $unit"
    exit 0
fi
first=0
if [ ! -e "$dest" ]; then first=1; fi
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    for name in serial-getty@ttyGS0 getty@ttyGS0; do
        if systemctl is-active --quiet "$name"; then
            echo "$name owns the USB console" >&2
            exit 1
        fi
    done
    if systemctl is-active --quiet "$unit"; then
        echo "Active $unit keeps the current transport until its next restart"
    fi
fi
sa02m_install_code_dir /opt/sa02m-usb
install -d -m0755 /etc/udev/rules.d /usr/local/sbin
sa02m_atomic_install -m 0644 -o root -g root "$base/opt/sa02m-usb/sa02m_usb.py" /opt/sa02m-usb/sa02m_usb.py
sa02m_atomic_install -m 0750 -o root -g root "$base/usr/local/sbin/sa02m-recovery" /usr/local/sbin/sa02m-recovery
for file in "$dest" "$rule"; do
    sa02m_atomic_install -m 0644 -o root -g root "$base$file" "$file"
done
if [ -n "${SA02M_ROOTFS_BUILD:-}" ]; then
    if [ "$first" = 1 ]; then systemctl --root="${SA02M_ROOTFS_ROOT:-/}" enable "$unit"; fi
    exit 0
fi
systemctl daemon-reload
udevadm control --reload-rules
if [ "$first" = 1 ]; then systemctl enable "$unit"; fi
if [ -c /dev/ttyGS0 ] && systemctl is-enabled --quiet "$unit"; then
    if ! systemctl is-active --quiet dev-ttyGS0.device; then
        udevadm trigger --action=change --settle /sys/class/tty/ttyGS0
        systemctl is-active --quiet dev-ttyGS0.device
    fi
    chown root:root /dev/ttyGS0
    chmod 0600 /dev/ttyGS0
    if [ "$first" = 1 ]; then systemctl start "$unit"; fi
fi
