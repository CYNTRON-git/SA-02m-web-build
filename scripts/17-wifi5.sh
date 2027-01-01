#!/bin/bash
# Opt-in 5 GHz client. Never replace the management route, resolver or wired config.
set -euo pipefail
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
. "$base/scripts/lib.sh"
test "$(id -u)" = 0
for f in /usr/sbin/{ip,iw,nft,wpa_supplicant,wpa_cli,dhclient} /usr/bin/python3.12; do
    test -x "$f" || { echo "Missing $f" >&2; exit 1; }
done
for db in regulatory.db regulatory.db.p7s; do
    test -s "/lib/firmware/$db" || test -s "/lib/firmware/updates/$db" || exit 1
done
for unit in sa02m-wifi5.{service,socket,path}; do
    test ! -L "/etc/systemd/system/$unit" || { echo "Unit masked or linked: $unit" >&2; exit 1; }
done
sa02m_svc_capture sa02m-wifi5.socket sa02m-wifi5.path sa02m-wifi5.service
if [ -z "${SA02M_ROOTFS_BUILD:-}" ] && systemctl is-active --quiet sa02m-wifi5.service; then
    echo "Pause the dedicated Wi-Fi station before changing its service files." >&2
    exit 1
fi
sa02m_install_code_dir /opt/sa02m-wifi5
for src in "$base"/opt/sa02m-wifi5/*.py; do
    mode=0644
    case "${src##*/}" in lease.py|wifi5ctl.py) mode=0755 ;; esac
    sa02m_atomic_install -m "$mode" -o root -g root "$src" "/opt/sa02m-wifi5/${src##*/}"
done
install -d -m0755 /etc/udev/rules.d
for dest in /etc/udev/rules.d/79-sa02m-wifi5.rules /etc/systemd/system/sa02m-wifi5.{service,socket,path}; do
    sa02m_atomic_install -m 0644 -o root -g root "$base$dest" "$dest"
done
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    udevadm control --reload-rules
    systemctl daemon-reload
fi
for unit in sa02m-wifi5.socket sa02m-wifi5.path; do
    sa02m_svc_apply "$unit" app on
    case "$SA02M_SVC_LAST_RESULT" in
        timeout|broken|uncaptured|failed) echo "$unit: $SA02M_SVC_LAST_RESULT" >&2; exit 1 ;;
    esac
    if [ -n "${SA02M_ROOTFS_BUILD:-}" ]; then
        systemctl --root="${SA02M_ROOTFS_ROOT:-/}" is-enabled --quiet "$unit"
    elif [ "${SA02M_SVC_EN[$unit]}" = absent ]; then
        systemctl is-enabled --quiet "$unit"
        systemctl is-active --quiet "$unit"
    fi
done
