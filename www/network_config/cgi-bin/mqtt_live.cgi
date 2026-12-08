#!/bin/bash
# shellcheck disable=SC1091
. "$(dirname "$0")/lib_web_auth.sh"
# mqtt_live.cgi — снимок каналов: кэш моста (мс) или python/paho (резерв)
echo "Content-Type: application/json"
echo "Cache-Control: no-cache"
echo ""

check_auth() {
    web_session_check_cookie && return 0
    return 1
}
if ! check_auth; then echo '{"ok":false,"error":"unauthorized","controls":{}}'; exit 0; fi

SNAP_PY="${SA02M_BRIDGE_LIB_DIR:-/opt/sa02m-modbus-mqtt}/mqtt_live_snapshot.py"
runtime=(/usr/bin/python3 "$SNAP_PY")
if [[ -e /var/lib/sa02m-python-activation || -L /var/lib/sa02m-python-activation ||
      ( -x /usr/local/libexec/sa02m-python-consumer && -r /opt/sa02m-python-manager/launch.py &&
        -r /opt/sa02m-python-manager/consumers.json ) ]]; then
    runtime=(/usr/local/libexec/sa02m-python-consumer mqtt-live)
fi

if [ -z "$QUERY_STRING" ]; then
    echo '{"ok":false,"error":"device required","controls":{}}'
    exit 0
fi
if [ ! -f "$SNAP_PY" ]; then
    echo '{"ok":false,"error":"snapshot not installed","controls":{}}'
    exit 0
fi

# Both literal and encoded IDs go through the same parser and live-owner
# witness. A recent disk mtime alone can survive a bridge crash in /run.
exec "${runtime[@]}"
