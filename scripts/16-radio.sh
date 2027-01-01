#!/bin/bash
# Run against an offline package built by scripts/pack-radio.py.
set -euo pipefail
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source_dir="$base/opt/sa02m-radio"
# shellcheck disable=SC1091
. "$base/scripts/lib.sh"
sa02m_svc_capture sa02m-radio-manager.path sa02m-radio-manager.service
for unit in sa02m-radio.service sa02m-radio.socket sa02m-radio-manager.service sa02m-radio-manager.path; do
    if [ -L "/etc/systemd/system/$unit" ]; then
        echo "Refusing to replace a masked or linked radio unit: $unit" >&2
        exit 1
    fi
done
if [ -z "${SA02M_ROOTFS_BUILD:-}" ] && [ ! -f /etc/systemd/system/sa02m-radio-manager.path ] &&
   systemctl is-active --quiet sa02m-radio.service; then
    echo 'Stop the legacy radio service during maintenance before switching ownership' >&2
    exit 1
fi
test "$(id -u)" = 0 && test "$(dpkg --print-architecture)" = armhf || exit 1
test -d "$source_dir/vendor/zigpy" || { echo 'Missing ARM wheel bundle' >&2; exit 1; }
export PYTHONDONTWRITEBYTECODE=1
/usr/bin/python3.12 -IB - "$source_dir" <<'PY'
import sys
sys.path[:0] = [sys.argv[1], sys.argv[1] + "/vendor"]
from network import controller
import service
import paho.mqtt.client as mqtt
import dbus_next
assert mqtt.CallbackAPIVersion.VERSION2
from hub import Hub
import demand, manager
from zwave_js import Driver as SecureZWave
assert callable(SecureZWave)
from extension import MODULES, driver
for protocol in MODULES:
    driver(protocol)
for stack in ("ember", "zstack"):
    controller(stack)
PY
/usr/bin/python3.12 -IB "$source_dir/zboss_worker.py" --verify | grep -F '"ok":true' >/dev/null
getent group sa02m-radio >/dev/null || groupadd --system sa02m-radio
id sa02m-radio >/dev/null 2>&1 || useradd --system --no-create-home --home-dir /nonexistent \
    --gid sa02m-radio --shell /usr/sbin/nologin sa02m-radio
sa02m_install_code_dir /opt/sa02m-radio
install -d -m 0755 /etc/udev/rules.d
# Only replace this package's own versioned dependency tree.
digest=$(cat "$source_dir/wheels-armhf.lock" "$source_dir/wheels-zboss.lock" | sha256sum)
stage="/opt/sa02m-radio/.wheelset.${digest%% *}"
if [ ! -d "$stage" ]; then
    temp=$(mktemp -d /opt/sa02m-radio/.staging.XXXXXXXX)
    cp -R "$source_dir/vendor/." "$temp/"
    chown -R root:root "$temp"
    chmod -R u=rwX,go=rX "$temp"
    /usr/bin/python3.12 -I -m compileall -q "$temp"
    mv -T "$temp" "$stage"
fi
for src in "$source_dir"/*.py "$source_dir"/*.lock; do
    sa02m_atomic_install -m 0644 -o root -g root "$src" "/opt/sa02m-radio/${src##*/}"
done
ln -s "$stage" "$stage.link"
mv -Tf "$stage.link" /opt/sa02m-radio/vendor
for dest in /etc/udev/rules.d/78-sa02m-radio.rules /etc/systemd/system/sa02m-radio.{service,socket} \
    /etc/systemd/system/sa02m-radio-manager.{path,service}; do
    sa02m_atomic_install -m 0644 -o root -g root "$base$dest" "$dest"
done
if [ -z "${SA02M_ROOTFS_BUILD:-}" ]; then
    udevadm control --reload-rules
    systemctl daemon-reload
fi
# A path watch in PID 1 has no resident worker. The boot pass also catches
# dongles which were already connected during installation or udev startup.
check_radio_result() {
    local unit=$1
    case "${SA02M_SVC_LAST_RESULT:-}" in
        timeout|broken|uncaptured|failed) echo "$unit: $SA02M_SVC_LAST_RESULT" >&2; exit 1 ;;
    esac
    # A helper can log a first-install failure and still return zero. Check
    # each new unit before arming the next one, preserving operator stops.
    if [ -n "${SA02M_ROOTFS_BUILD:-}" ]; then
        systemctl --root="${SA02M_ROOTFS_ROOT:-/}" is-enabled --quiet "$unit"
    elif [ "${SA02M_SVC_EN[$unit]}" = absent ]; then
        sa02m_systemctl is-enabled --quiet "$unit"
        if [ "$unit" = sa02m-radio-manager.path ]; then
            sa02m_systemctl is-active --quiet "$unit"
        fi
    fi
}
if [ -n "${SA02M_ROOTFS_BUILD:-}" ]; then
    systemctl --root="${SA02M_ROOTFS_ROOT:-/}" disable sa02m-radio.service
elif sa02m_systemctl is-enabled --quiet sa02m-radio.service; then
    sa02m_systemctl disable sa02m-radio.service
fi
sa02m_svc_apply sa02m-radio-manager.service app enabled
check_radio_result sa02m-radio-manager.service
sa02m_svc_apply sa02m-radio-manager.path app on
check_radio_result sa02m-radio-manager.path
if [ -z "${SA02M_ROOTFS_BUILD:-}" ] &&
   sa02m_systemctl is-active --quiet sa02m-radio-manager.path &&
   sa02m_systemctl is-enabled --quiet sa02m-radio-manager.service; then
    sa02m_svc_kick sa02m-radio-manager.service
    test "$SA02M_SVC_LAST_RESULT" = started
fi
if ! modinfo cp210x >/dev/null 2>&1; then
    echo 'Missing cp210x: install matching RT modules before plugging in the MG24' >&2
fi
