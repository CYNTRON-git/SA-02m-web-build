#!/bin/bash
# Companion to the radio installer. Export stays private until explicit selection.
set -eu -o pipefail
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
# shellcheck disable=SC1091
. "$base/scripts/lib.sh"
test "$(id -u)" = 0
test -d "$base/opt/sa02m-export/vendor/segno"
test -f /opt/sa02m-radio/multipanctl.py
test -f /opt/sa02m-radio/matter_lan.py
for unit in sa02m-export.{socket,service} sa02m-radio-setup{.socket,@.service} sa02m-matter-lan.service; do
    test ! -L "/etc/systemd/system/$unit"
done
getent group sa02m-export >/dev/null || groupadd --system sa02m-export
id sa02m-export >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent \
    --gid sa02m-export --shell /usr/sbin/nologin sa02m-export
sa02m_svc_capture sa02m-export.socket sa02m-radio-setup.socket sa02m-export.service sa02m-matter-lan.service
sa02m_install_code_dir /opt/sa02m-export
sa02m_atomic_install -m 0644 -o root -g root "$base/opt/sa02m-export/control.py" /opt/sa02m-export/control.py
sa02m_atomic_install -m 0750 -o root -g root "$base/opt/sa02m-export/pair.py" /opt/sa02m-export/pair.py
sa02m_atomic_install -m 0750 -o root -g root "$base/opt/sa02m-export/identity.py" /opt/sa02m-export/identity.py
sa02m_check_code_source "$base/opt/sa02m-export/vendor"
qr_digest=$(sha256sum "$base/opt/sa02m-export/qr.lock")
folder="/opt/sa02m-export/.qr.${qr_digest%% *}"
if [ ! -d "$folder" ]; then
    temp=$(mktemp -d /opt/sa02m-export/.vendor.XXXXXXXX)
    cp -R "$base/opt/sa02m-export/vendor/." "$temp/"
    chown -R root:root "$temp"
    chmod -R u=rwX,go=rX "$temp"
    mv -T "$temp" "$folder"
fi
ln -s "$folder" "$folder.link"
mv -Tf "$folder.link" /opt/sa02m-export/vendor
sa02m_install_code_dir /opt/sa02m-thread
sa02m_atomic_install -m 0644 -o root -g root "$base/tools/buildroot/radio-lts/thread/host.py" /opt/sa02m-thread/host.py
if [ -x /opt/sa02m-thread/ot-daemon ] && [ ! -L /etc/systemd/system/sa02m-thread.service ]; then
    sa02m_atomic_install -m 0644 -o root -g root "$base/tools/buildroot/radio-lts/thread/sa02m-thread.service" /etc/systemd/system/sa02m-thread.service
fi
for unit in sa02m-export.{socket,service} sa02m-radio-setup{.socket,@.service} sa02m-matter-lan.service; do
    sa02m_atomic_install -m 0644 -o root -g root "$base/etc/systemd/system/$unit" "/etc/systemd/system/$unit"
done
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then systemctl daemon-reload; fi
for unit in sa02m-export.socket sa02m-radio-setup.socket sa02m-export.service sa02m-matter-lan.service; do
    mode=enabled
    if [[ "$unit" = *.socket ]]; then mode=on; fi
    sa02m_svc_apply "$unit" app "$mode"
    case "$SA02M_SVC_LAST_RESULT" in
        timeout|broken|uncaptured|failed) echo "$unit: $SA02M_SVC_LAST_RESULT" >&2; exit 1 ;;
    esac
    if [ -n "${SA02M_ROOTFS_BUILD:-}" ]; then
        systemctl --root="${SA02M_ROOTFS_ROOT:-/}" is-enabled --quiet "$unit"
    elif [ "${SA02M_SVC_EN[$unit]}" = absent ]; then
        systemctl is-enabled --quiet "$unit"
        if [[ "$unit" = *.socket ]]; then systemctl is-active --quiet "$unit"; fi
    fi
done
