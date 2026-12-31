#!/bin/bash
# Run against an offline package built by scripts/pack-radio.py.
set -euo pipefail
base="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
source_dir="$base/opt/sa02m-radio"
# shellcheck disable=SC1091
. "$base/scripts/lib.sh"
sa02m_svc_capture sa02m-radio-manager.path sa02m-radio-manager.service
new_manager=0
if [ ! -e /etc/systemd/system/sa02m-radio-manager.path ] &&
   [ ! -L /etc/systemd/system/sa02m-radio-manager.path ]; then new_manager=1; fi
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
if [ -n "${SA02M_ROOTFS_BUILD:-}" ]; then
    systemctl --root=/ disable sa02m-radio.service
    systemctl --root=/ enable sa02m-radio-manager.path sa02m-radio-manager.service
else
    if systemctl is-enabled --quiet sa02m-radio.service; then
        systemctl disable sa02m-radio.service
    fi
    sa02m_svc_apply sa02m-radio-manager.service app enabled
    sa02m_svc_apply sa02m-radio-manager.path app on
    if [ "$new_manager" = 1 ]; then
        systemctl is-enabled --quiet sa02m-radio-manager.path
        systemctl is-enabled --quiet sa02m-radio-manager.service
        systemctl is-active --quiet sa02m-radio-manager.path
    fi
fi
case "${SA02M_SVC_LAST_RESULT:-}" in
    timeout|broken|uncaptured|failed) echo "Radio service: $SA02M_SVC_LAST_RESULT" >&2; exit 1 ;;
esac
if [ -z "${SA02M_ROOTFS_BUILD:-}" ] && systemctl is-active --quiet sa02m-radio-manager.path; then
    systemctl start --no-block sa02m-radio-manager.service
fi
if ! modinfo cp210x >/dev/null 2>&1; then
    echo 'Missing cp210x: install matching RT modules before plugging in the MG24' >&2
fi
