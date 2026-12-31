#!/bin/bash
set -euo pipefail
id=wb-ebus-mod2-diagnostic
app=/usr/local/libexec/$id.py
unit=/etc/systemd/system/$id.service
path=/mnt/data/root/sa-radio-wb-modules-20261231
if [[ ${1:-} == rollback ]]; then
    (cd /; sha256sum -c "$path/deployed.sha256")
    systemctl disable --now "$id.service"
    python3 -IB "$app" --clear
    rm -- "$unit" "$app"
    mv "$path/deployed.sha256" "$path/removed-$(date +%s).sha256"
    systemctl daemon-reload
    exit
fi
test "$EUID" = 0
test -d "$path"
test /etc/systemd/system/wb-mqtt-serial.service -ef /dev/null
test "$(readlink -f /dev/ttyMOD2)" = /dev/ttyS6
grep -Fxq applied /sys/kernel/config/device-tree/overlays/wb72-mod2:wbe2-i-ebus/status
test -S /run/mosquitto/mosquitto.sock
! fuser /dev/ttyMOD2 &>/dev/null || exit 1
for f in "$app" "$unit" "$path/deployed.sha256"; do [[ ! -e $f && ! -L $f ]] || exit 1; done
rc=0
mosquitto_sub -h 127.0.0.1 -t '/devices/wb_ebus_mod2_diag/#' -W 2 -C 1 -F '%t' >/dev/null 2>&1 || rc=$?
test "$rc" -eq 27
python3 -IB "$id.py" --probe
systemd-analyze verify "$id.service"
install -m 0644 "$id.py" "$app"
install -m 0644 "$id.service" "$unit"
sha256sum "$app" "$unit" >"$path/deployed.sha256"
systemctl daemon-reload
systemctl enable --now "$id.service"
test "$(mosquitto_sub -h 127.0.0.1 -t '/devices/wb_ebus_mod2_diag/controls/Firmware' -W 40 -C 1)" = 1.20
systemctl is-active "$id.service"
