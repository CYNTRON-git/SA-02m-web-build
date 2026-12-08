#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════
# Registered in comment-mutation-proof (CASES): commenting out
# `sa02m_install_led_pkg "$BASE_DIR"` in scripts/05-mqtt.sh turns case 1a RED —
# measured, so this harness is CASED, not exempt.
# test-installer-order.sh — regression harness for the install ORDER the
# 8D bench-136 reset requires (docs/bugs/bench-136-reset.md, D5 step B).
# Quality row `installer-order`.
#
# Why this exists: after the 1.136 reset the board ran a 1.0.6.40 bridge
# (bridge_led.py, which imports sa02m_led.MB2WS_TEXT_BASE at module level)
# against a torn /opt/sa02m-led package — 119 crash-loop restarts. The bridge
# files landed at 05-mqtt.sh:160 and the package they import at :166, so a
# tear between the two leaves a consumer NEWER than its dependency. The
# guarantee: a shared package (Carel, LED) lands BEFORE the first file that
# imports it, in every module that installs both; and install.sh syncs after
# every module so a tear is bounded to one module, not five minutes of
# writeback (the board's ext4 commit=600).
#
# Method: comment-stripped line numbers via .ai-dev/quality/checks/lib_check.sh
# (stripped_first_line — comments blanked, not deleted, so numbers line up);
# every pin FAILS when a line is missing (non-vacuity), never passes on zero.
#
# Drive-to-failure: swap the sa02m_install_led_pkg call below the bridge loop
# in scripts/05-mqtt.sh (the 1.0.6.40 order) — case 1 goes RED; move the
# sa02m_install_carel_pkg call in scripts/06-alice.sh below its rsync — case 3
# goes RED (measured 1.0.6.50); replace a `sa02m_run_module 01-system.sh` call
# in install.sh with the bare `bash "$SCRIPT_DIR/scripts/01-system.sh"` —
# case 4 goes RED.
#
# Case 5 (HomeKit): swap the 06-alice.sh and 06c-homekit.sh module blocks in
# install.sh, or run it against an install.sh without the 06c module — 5a
# goes RED.
#
# Case 6 (Home Connect): comment out `sa02m_run_module 06d-homeconnect.sh` in
# install.sh (registered in comment-mutation-proof) or move the 06d block above
# 05-mqtt.sh — 6a goes RED; move the package rsync in scripts/06d-homeconnect.sh
# below the conf seed — 6b goes RED; install the CGI before the trigger — 6c.
#
# Case 8 (audio recorder): move the 15-audio block above 06b-rules.sh in
# install.sh — 8a RED; the package rsync below the conf seed in
# scripts/15-audio.sh — 8b; the CGI before the trigger + sudoers — 8c; the unit
# before the access helper its ExecStartPre runs — 8d.
#
# Run: bash scripts/dev/test-installer-order.sh   (bash + sed + grep)
# ═══════════════════════════════════════════════════════════════════════════
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1
# shellcheck source=/dev/null
. .ai-dev/quality/checks/lib_check.sh || { echo "FAIL  cannot source lib_check.sh"; exit 1; }
declare -F stripped_first_line >/dev/null || { echo "FAIL  lib_check.sh lacks stripped_first_line"; exit 1; }

fails=0
ok()  { printf 'ok    %s\n' "$1"; }
bad() { printf 'FAIL  %s\n' "$1"; fails=$((fails + 1)); }
for f in scripts/05-mqtt.sh scripts/04-flasher.sh scripts/06-alice.sh scripts/06d-homeconnect.sh scripts/15-audio.sh install.sh; do
    [ -f "$f" ] || { echo "FAIL  missing $f"; exit 1; }
done

# order_pin <file> <label> <dependency ERE> <consumer ERE>
# The dependency's FIRST line must precede the consumer's FIRST line; either
# line missing is a FAIL (a pin that anchors on nothing proves nothing).
order_pin() {
    local f=$1 label=$2 dep cons
    dep=$(stripped_first_line "$f" "$3")
    cons=$(stripped_first_line "$f" "$4")
    if [ -z "$dep" ]; then
        bad "$label: dependency line not found in $f (ERE: $3)"
    elif [ -z "$cons" ]; then
        bad "$label: consumer line not found in $f (ERE: $4)"
    elif [ "$dep" -lt "$cons" ]; then
        ok "$label: $f dependency at line $dep precedes consumer at line $cons"
    else
        bad "$label: $f dependency at line $dep comes AFTER consumer at line $cons — a tear leaves a consumer newer than its package"
    fi
}

echo "── 1. 05-mqtt.sh: shared packages land before the bridge modules ──"
order_pin scripts/05-mqtt.sh "1a LED pkg → bridge copy"   '^[[:space:]]*sa02m_install_led_pkg '   'install -m [0-9]+ .*"\$BRIDGE_DIR/'
order_pin scripts/05-mqtt.sh "1b Carel pkg → bridge copy" '^[[:space:]]*sa02m_install_carel_pkg ' 'install -m [0-9]+ .*"\$BRIDGE_DIR/'
order_pin scripts/05-mqtt.sh "1d SPODES pkg → bridge copy" '^[[:space:]]*sa02m_install_spodes_pkg ' 'install -m [0-9]+ .*"\$BRIDGE_DIR/'
# The retired claim: the old comment said the entry is self-contained, which
# stopped being true in 1.0.6.33 (modbus_mqtt_bridge.py imports bridge_led).
if grep -qi 'self-contained' scripts/05-mqtt.sh; then
    bad "1c scripts/05-mqtt.sh still claims the bridge entry is self-contained (false since 1.0.6.33 — it imports bridge_led)"
else
    ok "1c the stale 'self-contained' claim is gone from scripts/05-mqtt.sh"
fi
for dep in carel spodes led; do
    order_pin scripts/update-www-only.sh "$dep shared package → bridge copy" \
        "^[[:space:]]*sa02m_install_${dep}_pkg " '^[[:space:]]*for f in bridge_meta\.py'
done
for script in scripts/03-webserver.sh scripts/update-www-only.sh; do
    web_copy='^[[:space:]]*cp -[ra] "\$WWW_DIR/\." "\$WEB_ROOT/"'
    order_pin "$script" "MQTT Python helpers → web CGI" '^[[:space:]]*sa02m_install_mqtt_web_deps ' "$web_copy"
    order_pin "$script" "MQTT control allowlist → web CGI" '^[[:space:]]*sa02m_atomic_install .*lib_mqtt_write_controls\.sh' "$web_copy"
done
check_mqtt_web_deps() (
    . scripts/lib.sh || return 1
    local stage src=opt/sa02m-modbus-mqtt f
    stage=$(mktemp -d) || return 1
    trap 'rm -rf -- "$stage"' EXIT
    # Exercise file selection and order as an unprivileged developer. The
    # atomic root-owned copy itself is covered by test-install-atomic.sh.
    sa02m_atomic_install() {
        local dest=${!#}
        [ "${dest##*/}" = bridge_meta.py ] || [ -f "$stage/bridge/bridge_meta.py" ] || return 1
        cp -- "${@: -2}"
    }
    sa02m_install_mqtt_web_deps "$src" "$stage/bridge" || return 1
    [ ! -e "$stage/bridge" ] || return 1
    mkdir "$stage/bridge" && touch "$stage/bridge/modbus_mqtt_bridge.py" || return 1
    sa02m_install_mqtt_web_deps "$src" "$stage/bridge" || return 1
    for f in bridge_meta.py bridge_template_channels.py mqtt_live_snapshot.py mqtt_monitor_poll.py mqtt_monitor_stream.py; do
        cmp -s "$src/$f" "$stage/bridge/$f" || return 1
    done
)
if check_mqtt_web_deps; then ok 'web dependencies land before the CGI switch on an installed bridge and skip a fresh host'
else bad 'web dependencies absent, out of order, or created a partial bridge'; fi

# Execute each shipped bridge-install loop against an isolated staging directory.
# Both copies must contain the catalogue before the poller importer lands.
if python3 - <<'PY'
from pathlib import Path
import re
import subprocess
import tempfile

root = Path.cwd()
for name in ("scripts/05-mqtt.sh", "scripts/update-www-only.sh"):
    source = (root / name).read_text()
    loop = re.search(r"(?m)^\s*for f in bridge_meta\.py.*?^\s*done", source, re.S)
    assert loop, name
    with tempfile.TemporaryDirectory() as tmp:
        stage = Path(tmp)
        script = '''source scripts/lib.sh
        install() {
            command install -m 0755 -- "${@: -2}"
        }
        mv() {
            local dest=${!#} src=${@: -2:1}
            if [ "${dest##*/}" = bridge_dtv_ce.py ]; then
                test -s "$BRIDGE_DIR/bridge_dtv_catalog.py" || return 1
            fi
            command mv -- "$src" "$dest" || return 1
            printf '%s\\n' "${dest##*/}" >> "$BRIDGE_DIR/order"
        }
        ''' + loop.group(0)
        import os
        env = dict(os.environ, OPT_DIR=str(root / "opt/sa02m-modbus-mqtt"),
                   MQTT_OPT=str(root / "opt/sa02m-modbus-mqtt"), BRIDGE_DIR=tmp,
                   LOG_FILE=str(stage / "install.log"))
        subprocess.run(["bash", "-eu", "-c", script], env=env, check=True)
        order = (stage / "order").read_text().splitlines()
        assert order.index("bridge_mqtt_session.py") < order.index("bridge_mqtt.py"), name
        assert order.index("bridge_mqtt_session.py") < order.index("bridge_device.py"), name
        assert order.index("bridge_dtv_catalog.py") < order.index("bridge_dtv_ce.py"), name
        assert order.index("bridge_admission.py") < order.index("bridge_roster.py"), name
        assert (stage / "bridge_dtv_catalog.py").read_bytes() == (root / "opt/sa02m-modbus-mqtt/bridge_dtv_catalog.py").read_bytes()
PY
then ok 'DTV catalogue staged before its poller in both bridge installation paths'
else bad 'DTV catalogue missing or installed after its consumer'; fi

echo "── 2. 04-flasher.sh: shared packages land before the daemon tree ──"
order_pin scripts/04-flasher.sh "2a LED pkg → rsync"   '^[[:space:]]*sa02m_install_led_pkg '   '^[[:space:]]*rsync '
order_pin scripts/04-flasher.sh "2b Carel pkg → rsync" '^[[:space:]]*sa02m_install_carel_pkg ' '^[[:space:]]*rsync '

echo "── 3. 06-alice.sh: the Carel package lands before the tree that imports it ──"
# Since 1.0.6.50 the Alice client reads sa02m_carel.carel_fan (the cloud fan
# vocabulary), so 06-alice.sh is the third module installing a shared package
# beside its consumer. The import is fail-soft, so a tear degrades rather than
# crash-loops — but the ORDER is the same floor as the other two, and until
# this pin it was guarded only by the comment at the call site.
alice_tree='^[[:space:]]*sa02m_rsync_code_tree "\$OPT_SRC" "\$INSTALL_DIR"([[:space:]]|$)'
order_pin scripts/06-alice.sh "3a Carel pkg → alice rsync" '^[[:space:]]*sa02m_install_carel_pkg ' "$alice_tree"
order_pin scripts/06-alice.sh "3b SPODES pkg → alice rsync" '^[[:space:]]*sa02m_install_spodes_pkg ' "$alice_tree"

echo "── 4. install.sh: every module runs through sa02m_run_module, which syncs ──"
raw_bash=$(stripped_count install.sh '^[[:space:]]*bash "\$SCRIPT_DIR/scripts/')
fn_line=$(stripped_first_line install.sh '^sa02m_run_module\(\)')
bash_line=$(stripped_first_line install.sh '^[[:space:]]*bash "\$SCRIPT_DIR/scripts/')
sync_line=$(stripped_first_line install.sh '^[[:space:]]*sync$')
calls=$(stripped_count install.sh '^[[:space:]]*sa02m_run_module [0-9]')
if [ -z "$fn_line" ]; then
    bad "4a install.sh has no sa02m_run_module() — modules run with no sync between them"
elif [ "$raw_bash" -ne 1 ] || [ -z "$bash_line" ] || [ "$bash_line" -lt "$fn_line" ]; then
    bad "4a install.sh runs a module outside sa02m_run_module ($raw_bash raw bash lines; function at $fn_line, first bash line at ${bash_line:-none})"
elif [ -z "$sync_line" ] || [ "$sync_line" -le "$bash_line" ] || [ $((sync_line - bash_line)) -gt 3 ]; then
    bad "4a sa02m_run_module: no sync within 3 lines after its bash line (bash at $bash_line, sync at ${sync_line:-none})"
else
    ok "4a install.sh: one bash line (l.$bash_line) inside sa02m_run_module (l.$fn_line), sync at l.$sync_line"
fi
if [ "$calls" -ge 12 ]; then
    ok "4b non-vacuity: $calls sa02m_run_module call lines (floor 12)"
else
    bad "4b non-vacuity: only $calls sa02m_run_module call lines — the module list stopped going through the runner"
fi

echo "── 5. install.sh: the Alice package lands before the HomeKit bridge that imports it ──"
# The bridge (opt/sa02m-homekit, scripts/06c-homekit.sh) imports the Alice
# registry from /opt/sa02m-alice at start (docs/contracts/homekit-bridge.md §1)
# — the same shared-dependency floor as cases 1-3, one level up: module order
# in install.sh.
order_pin install.sh "5a 06-alice.sh → 06c-homekit.sh" \
    '^[[:space:]]*sa02m_run_module 06-alice\.sh' '^[[:space:]]*sa02m_run_module 06c-homekit\.sh'

echo "── 6. Home Connect: dependencies land before their consumers ──"
# The client (opt/sa02m-homeconnect, scripts/06d-homeconnect.sh) imports apt
# paho and publishes to mosquitto — both from 05-mqtt.sh (6a, module order).
# Inside 06d the conf seed is rendered BY the installed package
# (config.render(ClientConfig())), so the package tree lands first (6b); and
# the privileged helper + its sudoers land before the CGI that calls them (6c)
# — a tear never leaves a CGI nudging a helper that is not there yet.
order_pin install.sh "6a 05-mqtt.sh → 06d-homeconnect.sh" \
    '^[[:space:]]*sa02m_run_module 05-mqtt\.sh' '^[[:space:]]*sa02m_run_module 06d-homeconnect\.sh'
order_pin scripts/06d-homeconnect.sh "6b package rsync → conf seed" \
    '^[[:space:]]*rsync ' '^python3 -I -B - "\$INSTALL_DIR"'
order_pin scripts/06d-homeconnect.sh "6c trigger + sudoers → CGI" \
    '^[[:space:]]*sa02m_install_sudoers ' '"\$WEB_CGI/sa02m_homeconnect_api\.cgi"'

echo "── 7. SPODES package is on the bridge paths and not in the flasher ──"
order_pin scripts/update-www-only.sh "7a SPODES pkg → bridge entry" \
    '^[[:space:]]*sa02m_install_spodes_pkg ' \
    '"\$MQTT_OPT/modbus_mqtt_bridge\.py" "\$BRIDGE_DIR/modbus_mqtt_bridge\.py"'
if [ -n "$(stripped_first_line scripts/04-flasher.sh 'sa02m_install_spodes_pkg')" ]; then
    bad "7b 04-flasher.sh installs the SPODES package — the flasher must not import it"
else
    ok "7b 04-flasher.sh does not install the SPODES package"
fi

echo "── 8. audio recorder: dependencies land before their consumers ──"
# The recorder's upload path imports sa02m_rules.http_guard (8a, module
# order); inside 15-audio the conf seed is rendered BY the installed package
# (8b); the helper + sudoers precede the CGI that calls them (8c); the access
# helper precedes the unit whose ExecStartPre runs it (8d).
order_pin install.sh "8a 06b-rules.sh → 15-audio.sh" \
    '^[[:space:]]*sa02m_run_module 06b-rules\.sh' '^[[:space:]]*sa02m_run_module 15-audio\.sh'
order_pin scripts/15-audio.sh "8e LED shared package → Audio rsync" \
    '^[[:space:]]*sa02m_install_led_pkg ' '^[[:space:]]*rsync '
if grep -qx 'Environment=PYTHONPATH=/opt/sa02m-audio:/opt/sa02m-led' etc/systemd/system/sa02m-audio.service; then
    ok '8f Audio systemd can import the installed LED package'
else
    bad '8f Audio systemd does not include the LED package on its Python path'
fi
order_pin scripts/15-audio.sh "8b package rsync → conf seed" \
    '^[[:space:]]*rsync ' '^python3 -I -B - "\$INSTALL_DIR"'
order_pin scripts/15-audio.sh "8c trigger + sudoers → CGI" \
    '^[[:space:]]*sa02m_install_sudoers ' '"\$WEB_CGI/sa02m_audio_api\.cgi"'
order_pin scripts/15-audio.sh "8d access helper → unit" \
    '/usr/local/sbin/sa02m-daemon-access\.sh" /usr/local/sbin/sa02m-daemon-access\.sh' '"\$UNIT_SRC/sa02m-audio\.service"'

# An injected error must stop a caller using "helper || exit" before
# reporting success/state switch, even with no errexit semantics in helpers.
check_shared_pkg_failures() (
    . scripts/lib.sh || return 1
    tmp=$(mktemp -d) || return 1
    trap 'rm -rf -- "$tmp"' EXIT
    mkdir "$tmp/src" || return 1
    printf '# synthetic package\n' >"$tmp/src/__init__.py"
    log() { printf '%s\n' "$*" >>"$tmp/log"; }
    install() { return 73; }
    sa02m_atomic_install() { printf 'unexpected copy\n' >>"$tmp/log"; return 74; }
    if sa02m_install_shared_py_pkg test "$tmp/src" "$tmp/dst" --required; then return 1; fi
    [ ! -e "$tmp/log" ] || return 1
    install() { return 0; }
    sa02m_atomic_install() { printf 'copy error\n' >>"$tmp/log"; return 74; }
    if sa02m_install_shared_py_pkg test "$tmp/src" "$tmp/dst" --required; then return 1; fi
    grep -qx 'copy error' "$tmp/log" || return 1
    if grep -q '^OK' "$tmp/log"; then return 1; fi
    if sa02m_install_shared_py_pkg test "$tmp/missing" "$tmp/dst" --required; then return 1; fi
    if sa02m_install_shared_py_pkg test "$tmp/src" "$tmp/dst" --required missing.py; then return 1; fi
)
if check_shared_pkg_failures; then ok 'shared dependencies fail on install/copy/required-file errors'
else bad 'shared dependency install failure was hidden'; fi

echo ""
if [ "$fails" -eq 0 ]; then
    echo "installer-order: ALL OK"
    exit 0
fi
echo "installer-order: $fails FAILURE(S)"
exit 1
