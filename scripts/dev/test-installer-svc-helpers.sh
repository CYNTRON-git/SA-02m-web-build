#!/bin/bash
# ═══════════════════════════════════════════════════════════════════════════
# comment-mutation-proof-exempt: behavioural harness - every guarantee is asserted by RUNNING the shipped code in a sandbox (files written, shim invocations, exit codes), so a commented-out line changes the measured behaviour instead of hiding behind a needle grep; its source-text greps are extraction/retarget sanity guards on its own scratch copy, which abort the run when the shipped block moves. One deliberate static pin outside that rule: case 13c reads the ORDER of two live lines in scripts/12-docker.sh (capture before the package install) comment-stripped through lib_check.sh; commenting either line out is already RED under installer-svc-policy-gate (d) / the module's own apply, and an order has no comment-out form, so no case is registered for it.
# test-installer-svc-helpers.sh — regression harness for the installer's
# service-state helpers (scripts/lib.sh: sa02m_svc_capture / sa02m_svc_apply /
# sa02m_svc_kick / sa02m_pkg_install_tier thirdparty / sa02m_pip_install) and
# the stack-policy lib (etc/sa02m-stacks-policy.sh). Quality row
# `installer-svc-helpers`. Contract: docs/contracts/installer-refresh-policy.md.
#
# Why this exists: every defect it pins is SILENT on the device — a re-run of
# the installer that re-enables a service the operator stopped, a D-Bus timeout
# read as "new unit" (⇒ widening), a second restart after the ctl already
# restarted, a refresh that installs a third-party package. None of them fail
# a syntax gate; the board just comes back different.
#
# Method: source the SHIPPED lib.sh with a `systemctl` PATH shim that RECORDS
# every call and answers from a per-unit state table (is-enabled / is-active /
# show -p ActiveEnterTimestampMonotonic / show -p NeedDaemonReload / cat), plus
# timeout/apt-get/dpkg/pip3/python3/getent/ip shims; `log` captured to a
# buffer; SA02M_STACKS_CONF pointed into a scratch dir. Each case asserts the
# EXACT recorded widening-call list AND the log line. Nothing talks to the real
# systemd, apt or pip.
#
# Drive-to-failure: point SVC_HELPERS_LIB at a pre-refresh scripts/lib.sh (it
# has no sa02m_svc_apply) — the source guard fails loudly; or revert the
# never-widen rule in _sa02m_svc_apply_app_existing and the "disabled+inactive
# ⇒ zero calls" case goes red.
#
# Run: bash scripts/dev/test-installer-svc-helpers.sh   (stdlib bash only)
# ═══════════════════════════════════════════════════════════════════════════
set -u
cd "$(dirname "${BASH_SOURCE[0]}")/../.." || exit 1

LIB=${SVC_HELPERS_LIB:-scripts/lib.sh}
T=$(mktemp -d) || exit 1
trap 'rm -rf "$T"' EXIT
BIN="$T/bin"
ST="$T/state"          # per-unit state table the systemctl shim answers from
CALLS="$T/calls.log"   # every systemctl invocation, one line each
mkdir -p "$BIN" "$ST"

fails=0
ok()  { printf 'ok    %s\n' "$1"; }
bad() { printf 'FAIL  %s\n' "$1"; fails=$((fails + 1)); }

# ── Shims (PATH-first) ─────────────────────────────────────────────────────
# systemctl: records "$*" to CALLS and answers queries from $ST/<unit>.<key>.
# State-file conventions: <u>.enabled holds the is-enabled word (missing file =
# unit unknown: rc 1, no output — the systemd <250 shape; the literal
# `not-found` = unit unknown in the systemd >=250 shape: stdout `not-found`,
# exit 4, measured on bench 1.135 (systemd 255) on 2026-09-23 — `cat` of it
# exits 1 and enable/start/restart of it fail, as the real manager does; the
# literal `timeout` = exit 124); <u>.active
# holds the is-active word (missing = rc 3 "inactive"? NO — missing means the
# shim answers nothing rc 3; tests always seed it; the literal `absent` = the
# manager does not know this unit — real systemctl prints "inactive" on stdout
# and exits 4, the shape measured on bench 1.136 on 2026-09-09); <u>.ts /
# <u>.needreload feed `show -p`.
cat > "$BIN/systemctl" <<SHIM
#!/bin/bash
ST="$ST"; CALLS="$CALLS"
SHIM
cat >> "$BIN/systemctl" <<'SHIM'
args=("$@")
printf 'systemctl %s\n' "$*" >> "$CALLS"
# strip a leading --root=... (rootfs-build case) but keep it recorded above
[[ "${1:-}" == --root=* ]] && shift
cmd=${1:-}; shift || true
case "$cmd" in
    is-enabled)
        u=$1
        f="$ST/$u.enabled"
        [ -f "$f" ] || exit 1
        v=$(cat "$f")
        [ "$v" = timeout ] && exit 124
        printf '%s\n' "$v"
        [ "$v" = not-found ] && exit 4
        [ "$v" = enabled ] && exit 0 || exit 1
        ;;
    is-active)
        u=$1
        f="$ST/$u.active"
        [ -f "$f" ] || exit 3
        v=$(cat "$f")
        [ "$v" = timeout ] && exit 124
        # unknown unit: stdout "inactive", rc 4 — NOT the rc 3 of a known unit.
        [ "$v" = absent ] && { printf 'inactive\n'; exit 4; }
        printf '%s\n' "$v"
        [ "$v" = active ] && exit 0 || exit 3
        ;;
    show)
        # show -p <prop> --value <unit>
        prop=""; u=""
        while [ $# -gt 0 ]; do
            case "$1" in
                -p) prop=$2; shift 2 ;;
                --value) shift ;;
                *) u=$1; shift ;;
            esac
        done
        case "$prop" in
            ActiveEnterTimestampMonotonic) cat "$ST/$u.ts" 2>/dev/null ;;
            NeedDaemonReload) cat "$ST/$u.needreload" 2>/dev/null || echo no ;;
        esac
        exit 0
        ;;
    cat)
        u=$1
        [ -f "$ST/$u.enabled" ] || exit 1
        [ "$(cat "$ST/$u.enabled")" = not-found ] && exit 1
        exit 0
        ;;
    enable|start|restart)
        # the manager refuses a unit it does not know (systemd >=250 shape)
        for u in "$@"; do
            [ -f "$ST/$u.enabled" ] && [ "$(cat "$ST/$u.enabled")" = not-found ] && exit 1
        done
        exit 0
        ;;
    disable|stop|unmask|daemon-reload)
        exit 0
        ;;
    *)
        exit 0
        ;;
esac
SHIM

# timeout: swallow the duration, run the command (exit code passes through —
# incl. the shim's 124).
printf '#!/bin/bash\nshift\nexec "$@"\n' > "$BIN/timeout"
# dpkg: nothing is ever installed (drives the tier helpers into the apt path).
printf '#!/bin/bash\nexit 1\n' > "$BIN/dpkg"
# apt-get: record + succeed.
cat > "$BIN/apt-get" <<SHIM
#!/bin/bash
printf 'apt-get %s\n' "\$*" >> "$CALLS"
exit 0
SHIM
# pip3: `install --help` advertises --break-system-packages; anything else is
# recorded.
cat > "$BIN/pip3" <<SHIM
#!/bin/bash
if [ "\${1:-}" = install ] && [ "\${2:-}" = --help ]; then
    echo "  --break-system-packages"
    exit 0
fi
printf 'pip3 %s\n' "\$*" >> "$CALLS"
exit 0
SHIM
# python3: `-c "import X"` succeeds iff X is listed in $T/py-ok (one per line).
cat > "$BIN/python3" <<SHIM
#!/bin/bash
if [ "\${1:-}" = -c ]; then
    mod=\$(printf '%s' "\$2" | sed -n 's/^import //p')
    grep -qxF "\$mod" "$T/py-ok" 2>/dev/null && exit 0
    exit 1
fi
exit 0
SHIM
# getent (the online probe): succeeds iff $T/online exists. ip: no default route.
printf '#!/bin/bash\n[ -e "%s" ] && exit 0 || exit 2\n' "$T/online" > "$BIN/getent"
printf '#!/bin/bash\nexit 0\n' > "$BIN/ip"
chmod +x "$BIN"/*
PATH="$BIN:$PATH"

# ── Source the shipped lib ─────────────────────────────────────────────────
export LOG_FILE="$T/install.log"
export SA02M_STACKS_CONF="$T/etc/sa02m_stacks.conf"
export SA02M_STACK_PROBE_ROOT="$T/root"
export SA02M_SYSV_RC_DIRS="$T/rc2.d $T/rc3.d"
export SA02M_UNIT_FILE_DIRS="$T/units"      # the /etc unit dir the `broken` witness reads (case 14)
mkdir -p "$T/etc" "$T/root" "$T/rc2.d" "$T/rc3.d" "$T/units"
: > "$T/py-ok"

# shellcheck disable=SC1090
source "$LIB" || { echo "FAIL  cannot source $LIB"; exit 1; }
for f in sa02m_svc_capture sa02m_svc_apply sa02m_svc_kick sa02m_svc_unmask sa02m_unit_exists \
         sa02m_sysv_autostart sa02m_pkg_install_tier sa02m_pip_install \
         sa02m_stack_policy_get sa02m_stack_policy_set sa02m_stack_policy_derive \
         sa02m_stack_verdict sa02m_stack_installed sa02m_stack_is_thirdparty; do
    declare -F "$f" >/dev/null \
        || { echo "FAIL  $LIB does not define ${f}() — wrong lib revision or the source guard broke"; exit 1; }
done

# Capture log lines in-memory (stub AFTER sourcing so the buffer wins).
LOGCAP=""
log() { LOGCAP="${LOGCAP}[$1] ${2:-}"$'\n'; }

# ── Case plumbing ──────────────────────────────────────────────────────────
reset_case() {
    rm -f "$ST"/* "$CALLS"
    : > "$CALLS"
    LOGCAP=""
    # The SA02M_* below are the SHIPPED lib's state (read inside lib.sh):
    # shellcheck disable=SC2034
    SA02M_SVC_EN=()
    # shellcheck disable=SC2034
    SA02M_SVC_ACT=()
    # shellcheck disable=SC2034
    SA02M_SVC_TS=()
    # shellcheck disable=SC2034
    SA02M_ONLINE_CACHE=""
    unset SA02M_INSTALL_MODE SA02M_WITH_OPTIONAL SA02M_ROOTFS_BUILD 2>/dev/null || true
}
seed() {  # seed <unit> <enabled|-> <active|-> [ts] [needreload]
    local u=$1
    [ "${2:-}" != - ] && [ -n "${2:-}" ] && printf '%s' "$2" > "$ST/$u.enabled"
    [ "${3:-}" != - ] && [ -n "${3:-}" ] && printf '%s' "$3" > "$ST/$u.active"
    [ -n "${4:-}" ] && printf '%s' "$4" > "$ST/$u.ts"
    [ -n "${5:-}" ] && printf '%s' "$5" > "$ST/$u.needreload"
}
# Widening verbs actually recorded for a unit (enable/start/restart/unmask,
# stop/disable are tightening but listed too where a case wants exactness).
verbs() {  # verbs <unit> — prints space-joined widening verbs, in order
    awk -v u="$1" '$0 ~ ("systemctl.*" u) {
        for (i = 2; i <= NF; i++)
            if ($i == "enable" || $i == "start" || $i == "restart" || $i == "unmask" || $i == "stop" || $i == "disable")
                { printf "%s%s", sep, $i; sep = " " }
    } END { print "" }' "$CALLS"
}
has_log()  { case "$LOGCAP" in *"$1"*) return 0 ;; *) return 1 ;; esac; }

echo "── 1. app decision table ──"

# 1a. new unit, app/on ⇒ enable + start
reset_case
seed svc-a.service - inactive     # unit absent: no .enabled file, manager alive
sa02m_svc_capture svc-a.service
rm -f "$ST/svc-a.service.active"; seed svc-a.service - inactive
sa02m_svc_apply svc-a.service app on
[ "$(verbs svc-a.service)" = "enable start" ] \
    && ok "app/on new unit: enable + start (exact)" \
    || bad "app/on new unit: expected 'enable start', got '$(verbs svc-a.service)'"
has_log "первая установка — включён и запущен" && [ "$SA02M_SVC_LAST_RESULT" = started ] \
    && ok "app/on new unit: log line + LAST_RESULT=started" \
    || bad "app/on new unit: log/LAST_RESULT wrong (got $SA02M_SVC_LAST_RESULT; log: $LOGCAP)"

# 1b. existing enabled+active, TS unchanged ⇒ restart ONLY
reset_case
seed svc-b.service enabled active 111222
sa02m_svc_capture svc-b.service
sa02m_svc_apply svc-b.service app on
[ "$(verbs svc-b.service)" = "restart" ] \
    && ok "existing enabled+active (TS unchanged): restart only" \
    || bad "existing enabled+active: expected 'restart', got '$(verbs svc-b.service)'"
[ "$SA02M_SVC_LAST_RESULT" = restarted ] && has_log "перезапущен на свежем коде" \
    && ok "existing enabled+active: LAST_RESULT=restarted + log" \
    || bad "existing enabled+active: LAST_RESULT=$SA02M_SVC_LAST_RESULT"

# 1c. existing disabled+inactive ⇒ ZERO widening calls + «состояние сохранено»
reset_case
seed svc-c.service disabled inactive
sa02m_svc_capture svc-c.service
sa02m_svc_apply svc-c.service app on
[ -z "$(verbs svc-c.service)" ] \
    && ok "existing disabled+inactive: zero widening calls (the never-widen rule)" \
    || bad "existing disabled+inactive WIDENED: '$(verbs svc-c.service)'"
has_log "прежнее состояние сохранено (en=disabled act=inactive)" \
    && ok "existing disabled+inactive: «состояние сохранено» logged" \
    || bad "existing disabled+inactive: preserve line missing (log: $LOGCAP)"

# 1d. masked ⇒ zero widening calls, left-masked
reset_case
seed svc-d.service masked inactive
sa02m_svc_capture svc-d.service
sa02m_svc_apply svc-d.service app on
[ -z "$(verbs svc-d.service)" ] && [ "$SA02M_SVC_LAST_RESULT" = left-masked ] \
    && ok "masked app unit: zero calls, LAST_RESULT=left-masked" \
    || bad "masked app unit: verbs='$(verbs svc-d.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"

# 1e. active but TS CHANGED since capture ⇒ no restart
reset_case
seed svc-e.service enabled active 100
sa02m_svc_capture svc-e.service
printf '%s' 999 > "$ST/svc-e.service.ts"     # the ctl/vendor already restarted it
sa02m_svc_apply svc-e.service app on
[ -z "$(verbs svc-e.service)" ] && has_log "уже перезапущен после копирования кода" \
    && ok "TS witness: already-restarted unit is NOT restarted again" \
    || bad "TS witness failed: verbs='$(verbs svc-e.service)' (log: $LOGCAP)"

# 1f. norestart ⇒ never restart even when active
reset_case
seed svc-f.service enabled active 100
sa02m_svc_capture svc-f.service
sa02m_svc_apply svc-f.service app on norestart
[ -z "$(verbs svc-f.service)" ] && has_log "перезапуск не требуется (norestart)" \
    && ok "norestart: active unit left running, no restart" \
    || bad "norestart violated: '$(verbs svc-f.service)'"

# 1g. apply WITHOUT capture (caller bug) ⇒ WARN + no widening (falls through as existing)
reset_case
seed svc-g.service disabled inactive
sa02m_svc_apply svc-g.service app on
[ -z "$(verbs svc-g.service)" ] && has_log "состояние до установки не снято" \
    && [ "$SA02M_SVC_LAST_RESULT" = uncaptured ] \
    && ok "uncaptured: WARN + treated as existing, zero widening" \
    || bad "uncaptured: verbs='$(verbs svc-g.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"

# 1h. new unit, app/off ⇒ disable + stop
reset_case
seed svc-h.service - inactive
sa02m_svc_capture svc-h.service
sa02m_svc_apply svc-h.service app off
[ "$(verbs svc-h.service)" = "disable stop" ] && has_log "выключен по умолчанию" \
    && ok "app/off new unit: disable + stop" \
    || bad "app/off new unit: got '$(verbs svc-h.service)'"

# 1i. new unit, app/enabled ⇒ enable only (no start)
reset_case
seed svc-i.service - inactive
sa02m_svc_capture svc-i.service
sa02m_svc_apply svc-i.service app enabled
[ "$(verbs svc-i.service)" = "enable" ] && [ "$SA02M_SVC_LAST_RESULT" = enabled ] \
    && ok "app/enabled new unit: enable, no start" \
    || bad "app/enabled new unit: got '$(verbs svc-i.service)'"

# 1j. failed unit ⇒ no start, preserve line names journalctl
reset_case
seed svc-j.service enabled failed
sa02m_svc_capture svc-j.service
sa02m_svc_apply svc-j.service app on
[ -z "$(verbs svc-j.service)" ] && has_log "не запускаю; journalctl -u svc-j.service" \
    && ok "failed unit: not started, journalctl hint logged" \
    || bad "failed unit: verbs='$(verbs svc-j.service)' (log: $LOGCAP)"

# 1k. D-Bus timeout at capture ⇒ zero widening + WARN (never read as new)
reset_case
seed svc-k.service timeout timeout
sa02m_svc_capture svc-k.service
sa02m_svc_apply svc-k.service app on
[ -z "$(verbs svc-k.service)" ] && has_log "systemd не ответил до установки" \
    && [ "$SA02M_SVC_LAST_RESULT" = timeout ] \
    && ok "timeout: zero widening calls + WARN (a wedged D-Bus is never a first install)" \
    || bad "timeout widened: '$(verbs svc-k.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"

# 1l. restore-exact: a vendor installer STARTED an operator-stopped unit
# between capture and apply (MPLC's install.sh does enable+start) ⇒ stop back
reset_case
seed svc-l.service disabled inactive
sa02m_svc_capture svc-l.service
seed svc-l.service enabled active     # the vendor run widened it mid-install
sa02m_svc_apply svc-l.service app on
[ "$(verbs svc-l.service)" = "disable stop" ] \
    && has_log "автозапуск снят обратно" && has_log "остановлен обратно" \
    && ok "restore-exact: vendor-widened unit is disabled+stopped back" \
    || bad "restore-exact failed: verbs='$(verbs svc-l.service)' (log: $LOGCAP)"

echo "── 2. third-party stack gate on the first-install default ──"

# 2a. refresh + --stack=NODERED + new unit ⇒ NO enable/start + the refresh INFO
reset_case
seed nodered.service - inactive
sa02m_svc_capture nodered.service
export SA02M_INSTALL_MODE=refresh
sa02m_svc_apply nodered.service app on --stack=NODERED
[ -z "$(verbs nodered.service)" ] && has_log "refresh: nodered.service (сторонний стек NODERED) — автозапуск не включаю" \
    && [ "$SA02M_SVC_LAST_RESULT" = skipped-thirdparty ] \
    && ok "refresh + --stack=NODERED + new unit: no enable/start, refresh INFO" \
    || bad "refresh thirdparty gate failed: '$(verbs nodered.service)' (log: $LOGCAP)"

# 2b. full mode, same call ⇒ enable + start (fresh board unchanged)
reset_case
seed nodered.service - inactive
sa02m_svc_capture nodered.service
sa02m_svc_apply nodered.service app on --stack=NODERED
[ "$(verbs nodered.service)" = "enable start" ] \
    && ok "full mode + --stack: first-install default applies (enable+start)" \
    || bad "full mode + --stack: got '$(verbs nodered.service)'"

# 2c. refresh + --with-optional ⇒ the explicit opt-in overrides the gate
reset_case
seed nodered.service - inactive
sa02m_svc_capture nodered.service
export SA02M_INSTALL_MODE=refresh SA02M_WITH_OPTIONAL=1
sa02m_svc_apply nodered.service app on --stack=NODERED
[ "$(verbs nodered.service)" = "enable start" ] \
    && ok "refresh + --with-optional + --stack: enable+start (conscious opt-in)" \
    || bad "with-optional override failed: '$(verbs nodered.service)'"

echo "── 3. generated (SysV) units ──"

# 3a. generated at capture, native now, S-link present ⇒ enable
reset_case
seed mplc4.service generated active 100
sa02m_svc_capture mplc4.service
printf '%s' enabled > /dev/null  # (noop, clarity)
printf '%s' "static" > "$ST/mplc4.service.enabled.post" 2>/dev/null || true
printf '%s' "linked" > /dev/null
# after the unit-file install the shim must answer a NON-generated word:
printf '%s' disabled > "$ST/mplc4.service.enabled"
: > "$T/rc2.d/S02mplc4"
sa02m_svc_apply mplc4.service app on
case "$(verbs mplc4.service)" in
    "enable restart"|"enable") ok "generated→native with S-link: enable carried over" ;;
    *) bad "generated→native with S-link: got '$(verbs mplc4.service)'" ;;
esac

# 3b. generated, NO S-link ⇒ no enable
reset_case
rm -f "$T/rc2.d/S02mplc4"
seed mplc4.service generated inactive
sa02m_svc_capture mplc4.service
printf '%s' disabled > "$ST/mplc4.service.enabled"
sa02m_svc_apply mplc4.service app on
[ -z "$(verbs mplc4.service)" ] \
    && ok "generated→native without S-link: autostart NOT invented" \
    || bad "generated without S-link widened: '$(verbs mplc4.service)'"

echo "── 4. infra units ──"

# 4a. masked + (thus) disabled ⇒ unmask + enable; start only with the flag
reset_case
seed infra-a.service masked inactive
sa02m_svc_apply infra-a.service infra
[ "$(verbs infra-a.service)" = "unmask enable" ] \
    && ok "infra masked: unmask + enable, NO start without the flag" \
    || bad "infra masked: got '$(verbs infra-a.service)'"

# 4b. same with `start` ⇒ unmask + enable + start
reset_case
seed infra-b.service masked inactive
sa02m_svc_apply infra-b.service infra start
[ "$(verbs infra-b.service)" = "unmask enable start" ] \
    && ok "infra masked + start: unmask + enable + start" \
    || bad "infra masked + start: got '$(verbs infra-b.service)'"

# 4c. `restart` acts only when active
reset_case
seed infra-c.service enabled active
sa02m_svc_apply infra-c.service infra restart
[ "$(verbs infra-c.service)" = "restart" ] \
    && ok "infra restart: active unit restarted" \
    || bad "infra restart active: got '$(verbs infra-c.service)'"
reset_case
seed infra-d.service enabled inactive
sa02m_svc_apply infra-d.service infra restart
[ -z "$(verbs infra-d.service)" ] \
    && ok "infra restart: inactive unit NOT started by a restart request" \
    || bad "infra restart inactive: got '$(verbs infra-d.service)'"

# 4d. already enabled + active ⇒ zero calls (delta principle)
reset_case
seed infra-e.service enabled active
sa02m_svc_apply infra-e.service infra start
[ -z "$(verbs infra-e.service)" ] \
    && ok "infra already enabled+active: zero calls" \
    || bad "infra no-op case made calls: '$(verbs infra-e.service)'"

# 4e. absent infra unit ⇒ nothing, LAST_RESULT=absent
reset_case
sa02m_svc_apply infra-f.service infra start
[ -z "$(verbs infra-f.service)" ] && [ "$SA02M_SVC_LAST_RESULT" = absent ] \
    && ok "absent infra unit: nothing asserted, LAST_RESULT=absent" \
    || bad "absent infra unit: verbs='$(verbs infra-f.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"

echo "── 5. daemon-reload insurance ──"

reset_case
seed svc-r.service - inactive
sa02m_svc_capture svc-r.service
printf '%s' yes > "$ST/svc-r.service.needreload"
sa02m_svc_apply svc-r.service app enabled
if grep -q 'systemctl daemon-reload' "$CALLS" \
   && [ "$(grep -c 'systemctl daemon-reload' "$CALLS")" = 1 ]; then
    # daemon-reload must precede the enable
    dr=$(grep -n 'systemctl daemon-reload' "$CALLS" | cut -d: -f1)
    en=$(grep -n 'systemctl enable svc-r' "$CALLS" | cut -d: -f1)
    [ -n "$en" ] && [ "$dr" -lt "$en" ] \
        && ok "NeedDaemonReload=yes: exactly one daemon-reload, before enable" \
        || bad "daemon-reload ordering wrong (reload@$dr enable@$en)"
else
    bad "NeedDaemonReload=yes: daemon-reload count wrong ($(grep -c 'systemctl daemon-reload' "$CALLS"))"
fi

echo "── 6. rootfs build ──"

reset_case
export SA02M_ROOTFS_BUILD=1 SA02M_ROOTFS_ROOT="$T/rootfs"
sa02m_svc_capture svc-s.service
sa02m_svc_apply svc-s.service app on
if grep -q -- "--root=$T/rootfs enable svc-s.service" "$CALLS" \
   && ! grep -qE 'systemctl.*(start|restart) svc-s' "$CALLS"; then
    ok "SA02M_ROOTFS_BUILD: enable via --root only, never start"
else
    bad "rootfs build calls wrong: $(cat "$CALLS")"
fi
unset SA02M_ROOTFS_BUILD SA02M_ROOTFS_ROOT

echo "── 7. package tiers + pip ──"

# Run the module's package section against offline package inventories.
# Buffer the section so a missing boundary cannot run adjacent system setup.
awk '/^sa02m_apt_update$/ { found = 1; next }
     found && /^# .*User hmi / { print section; done = 1; exit }
     found { section = section $0 "\n" }
     END { if (!done) exit 1 }' scripts/01-system.sh > "$T/base-packages.sh" \
    || { echo "FAIL  cannot isolate the 01-system.sh package section"; exit 1; }
gpio_offline_log() (
    local has_gpiod=$1 runtime=$2
    export SA02M_ONLINE_CACHE=no
    LOGCAP=""
    dpkg() {
        case "$2" in
            gpiod) [ "$has_gpiod" = yes ] || return 1 ;;
            libgpiod*) [ "$2" = "$runtime" ] || return 1 ;;
        esac
        printf 'ii  %s  1  armhf\n' "$2"
    }
    source "$T/base-packages.sh" || exit 1
    printf '%s' "$LOGCAP"
)
for runtime in libgpiod2t64 libgpiod2; do
    gpio_log=$(gpio_offline_log yes "$runtime") && [ -z "$gpio_log" ] \
        && ok "gpiod with $runtime installed: no package warnings" \
        || bad "gpiod with $runtime installed caused package warnings: $gpio_log"
done
gpio_log=$(gpio_offline_log no libgpiod2t64) && [[ "$gpio_log" == *"[WARN] ОФФЛАЙН: опциональные пакеты пропущены: gpiod ("* ]] \
    && ok "missing gpiod: the offline optional warning names the CLI package" \
    || bad "missing gpiod did not produce its optional warning: $gpio_log"

# 7a. thirdparty tier in refresh ⇒ NO apt-get + the INFO
reset_case
export SA02M_INSTALL_MODE=refresh
touch "$T/online"
sa02m_pkg_install_tier thirdparty docker.io docker-compose
if ! grep -q 'apt-get' "$CALLS" && has_log "refresh: сторонние пакеты не ставятся: docker.io docker-compose"; then
    ok "thirdparty tier in refresh: no apt-get, INFO names the packages"
else
    bad "thirdparty tier in refresh leaked apt ($(grep apt-get "$CALLS" || true); log: $LOGCAP)"
fi

# 7b. thirdparty tier in full ⇒ apt-get install runs
reset_case
sa02m_pkg_install_tier thirdparty docker.io
grep -q 'apt-get.*install.*docker.io' "$CALLS" \
    && ok "thirdparty tier in full mode: apt-get install runs" \
    || bad "thirdparty tier in full mode: apt-get missing ($(cat "$CALLS"))"

# 7c. pip: already importable ⇒ nothing at all
reset_case
echo serial > "$T/py-ok"
sa02m_pip_install serial pyserial
if ! grep -q 'pip3' "$CALLS" && [ -z "$LOGCAP" ]; then
    ok "pip: already-importable module — silent no-op"
else
    bad "pip already-importable case acted: $(cat "$CALLS") / $LOGCAP"
fi

# 7d. pip offline ⇒ WARN, no pip call
reset_case
: > "$T/py-ok"
rm -f "$T/online"
sa02m_pip_install yaml pyyaml
if ! grep -q 'pip3' "$CALLS" && has_log "ОФФЛАЙН: python-модуль yaml не установлен"; then
    ok "pip offline: WARN + no pip"
else
    bad "pip offline: $(cat "$CALLS") / $LOGCAP"
fi

# 7e. pip online ⇒ pip3 install runs (bounded via the timeout shim)
reset_case
touch "$T/online"
sa02m_pip_install yaml pyyaml
grep -q 'pip3 install.*pyyaml' "$CALLS" \
    && ok "pip online: pip3 install runs" \
    || bad "pip online: pip3 not called ($(cat "$CALLS"))"

echo "── 8. stack-policy lib ──"

# MPLC "installed" fixture = the runtime payload, not a bare directory: the
# live probe requires an executable /opt/mplc4/start_mplc4.sh (a leftover
# wrapper or empty dir is a half-removed install — bench 1.135, 2026-08-29).
seed_mplc_runtime() {
    mkdir -p "$T/root/opt/mplc4"
    # A shebang, not an empty file: Windows git-bash `test -x` derives
    # executability from content (#!), ignoring chmod on an empty file.
    printf '#!/bin/sh\n' > "$T/root/opt/mplc4/start_mplc4.sh"
    chmod +x "$T/root/opt/mplc4/start_mplc4.sh"
}

# 8a. get on a missing file ⇒ absent; invalid ID ⇒ rc 2
reset_case
rm -f "$SA02M_STACKS_CONF"
[ "$(sa02m_stack_policy_get NODERED)" = absent ] \
    && ok "policy get, missing file: absent" \
    || bad "policy get on missing file: $(sa02m_stack_policy_get NODERED)"
sa02m_stack_policy_get FOO >/dev/null 2>&1
[ $? -eq 2 ] && ok "policy get, invalid ID: rc 2" || bad "policy get invalid ID rc wrong"

# 8b. set ⇒ exact file bytes (header + all keys sorted), 0644, no tmp left
reset_case
rm -f "$SA02M_STACKS_CONF"
sa02m_stack_policy_set DOCKER present || bad "policy set rc != 0"
expected="$T/expected.conf"
cat > "$expected" <<'EOF'
# SA-02m third-party stacks policy. Written by install.sh and sa02m-web-service-ctl.sh; hand-editable.
# STACK_<ID>=present|absent|disabled   disabled = removed/refused by the operator: never auto-installed.
STACK_CODESYS=absent
STACK_DOCKER=present
STACK_KLOGIC=absent
STACK_MPLC=absent
STACK_NODERED=absent
EOF
cmp -s "$SA02M_STACKS_CONF" "$expected" \
    && ok "policy set: exact bytes (header + sorted keys)" \
    || bad "policy set bytes differ: $(diff "$expected" "$SA02M_STACKS_CONF" 2>&1 | head -5)"
if ls "$T/etc"/*.tmp.* >/dev/null 2>&1; then bad "policy set left a tmp file"; else ok "policy set: no tmp left"; fi
# 0644 — asserted only where the platform reports POSIX modes faithfully
probe="$T/modeprobe"; touch "$probe"; chmod 0644 "$probe"
if [ "$(stat -c %a "$probe" 2>/dev/null)" = 644 ]; then
    [ "$(stat -c %a "$SA02M_STACKS_CONF")" = 644 ] \
        && ok "policy file mode 0644" || bad "policy file mode: $(stat -c %a "$SA02M_STACKS_CONF")"
else
    ok "policy file mode: skipped (platform does not report POSIX modes)"
fi

# 8c. no-op set keeps mtime honest (bytes unchanged, no rewrite artefacts)
before=$(cat "$SA02M_STACKS_CONF")
sa02m_stack_policy_set DOCKER present
[ "$before" = "$(cat "$SA02M_STACKS_CONF")" ] \
    && ok "policy set: equal value is a no-op" || bad "no-op set rewrote the file"

# 8d. valid foreign keys preserved, unknown lines dropped
reset_case
cat > "$SA02M_STACKS_CONF" <<'EOF'
STACK_MPLC=disabled
STACK_FOO=present
garbage line
EOF
sa02m_stack_policy_set NODERED present
grep -q '^STACK_MPLC=disabled$' "$SA02M_STACKS_CONF" \
    && ok "rewrite preserves a valid key's value (MPLC=disabled)" \
    || bad "rewrite lost STACK_MPLC=disabled"
if ! grep -q 'FOO\|garbage' "$SA02M_STACKS_CONF"; then
    ok "rewrite drops unknown keys and garbage lines"
else
    bad "unknown lines survived the rewrite"
fi

# 8e. invalid ID/value ⇒ rc 2, file untouched
before=$(cat "$SA02M_STACKS_CONF")
sa02m_stack_policy_set FOO present; rc1=$?
sa02m_stack_policy_set MPLC bogus;  rc2=$?
[ "$rc1" -eq 2 ] && [ "$rc2" -eq 2 ] && [ "$before" = "$(cat "$SA02M_STACKS_CONF")" ] \
    && ok "invalid ID/value: rc 2, file untouched" \
    || bad "invalid args: rc1=$rc1 rc2=$rc2, file changed=$([ "$before" != "$(cat "$SA02M_STACKS_CONF")" ] && echo yes || echo no)"

# 8f. ROOTFS build never writes the file
reset_case
rm -f "$SA02M_STACKS_CONF"
export SA02M_ROOTFS_BUILD=1
sa02m_stack_policy_set DOCKER present
sa02m_stack_policy_derive --write >/dev/null
[ ! -f "$SA02M_STACKS_CONF" ] \
    && ok "SA02M_ROOTFS_BUILD: set and derive --write both refuse to write" \
    || bad "rootfs build wrote the policy file"
unset SA02M_ROOTFS_BUILD

# 8g. derive --write creates from live state; a later hand-edit survives
reset_case
rm -f "$SA02M_STACKS_CONF"
seed_mplc_runtime                   # MPLC installed via the probe root
out=$(sa02m_stack_policy_derive --write)
grep -q '^STACK_MPLC=present$' "$SA02M_STACKS_CONF" && grep -q '^STACK_CODESYS=absent$' "$SA02M_STACKS_CONF" \
    && ok "derive --write: file created from live detection (MPLC=present)" \
    || bad "derive --write content wrong: $(cat "$SA02M_STACKS_CONF" 2>/dev/null)"
case "$out" in *"создан по текущему состоянию"*) ok "derive --write: RU log line" ;; *) bad "derive --write log line missing: $out" ;; esac

# 8g2. a half-removed MPLC (leftover init.d wrapper + bare /opt/mplc4, no
# start_mplc4.sh) is NOT installed — the state bench 1.135 was left in: the
# old probe read the wrappers and the refresh verdict overlaid a corpse.
rm -rf "$T/root/opt/mplc4"
mkdir -p "$T/root/opt/mplc4" "$T/root/etc/init.d"
: > "$T/root/etc/init.d/mplc4"; chmod +x "$T/root/etc/init.d/mplc4"
mkdir -p "$T/root/etc/systemd/system"
: > "$T/root/etc/systemd/system/mplc4.service"
if sa02m_stack_installed MPLC; then
    bad "stack_installed MPLC: half-removed (wrappers, no runtime payload) read as installed"
else
    ok "stack_installed MPLC: wrappers without start_mplc4.sh ⇒ not installed"
fi
rm -rf "$T/root/etc/init.d/mplc4" "$T/root/etc/systemd/system/mplc4.service"
if (
    mkdir -p "$T/root/opt/codesys/bin"
    touch "$T/root/etc/systemd/system/codesyscontrol.service" "$T/root/etc/init.d/codesyscontrol"
    chmod 755 "$T/root/etc/init.d/codesyscontrol"
    dpkg-query() {
        [ "$*" = '-W -f=${db:Status-Status} codesyscontrol' ] && printf '%s' "$pkg_status"
    }
    pkg_status=config-files
    ! sa02m_stack_installed CODESYS || exit 1
    pkg_status=installed
    sa02m_stack_installed CODESYS || exit 1
    pkg_status=not-installed
    touch "$T/root/opt/codesys/bin/codesyscontrol.bin"
    chmod 755 "$T/root/opt/codesys/bin/codesyscontrol.bin"
    sa02m_stack_installed CODESYS
); then
    ok "CODESYS installation follows the runtime or installed package after purge"
else
    bad "CODESYS installation disagrees with the package and runtime payload"
fi
rm -f "$T/root/etc/init.d/codesyscontrol" "$T/root/etc/systemd/system/codesyscontrol.service" "$T/root/opt/codesys/bin/codesyscontrol.bin"
sed -i 's/^STACK_MPLC=present$/STACK_MPLC=disabled/' "$SA02M_STACKS_CONF"
before=$(cat "$SA02M_STACKS_CONF")
out=$(sa02m_stack_policy_derive --write)
[ "$before" = "$(cat "$SA02M_STACKS_CONF")" ] && [ -z "$out" ] \
    && ok "derive --write: second call never overwrites the operator's disabled" \
    || bad "derive --write overwrote an existing file"

echo "── 9. verdict table (12 cells + --with-optional) ──"

# Fixture control: MPLC installed ⇔ the runtime payload exists (seed_mplc_runtime).
verdict_case() {  # verdict_case <policy> <installed yes|no> <mode> <expect>
    local pol=$1 inst=$2 mode=$3 expect=$4 got
    rm -f "$SA02M_STACKS_CONF"; rm -rf "$T/root/opt/mplc4"
    [ "$pol" != none ] && sa02m_stack_policy_set MPLC "$pol"
    [ "$inst" = yes ] && seed_mplc_runtime
    if [ "$mode" = refresh ]; then SA02M_INSTALL_MODE=refresh; else unset SA02M_INSTALL_MODE 2>/dev/null || true; fi
    got=$(sa02m_stack_verdict MPLC)
    [ "$got" = "$expect" ] \
        && ok "verdict: policy=$pol installed=$inst mode=$mode → $expect" \
        || bad "verdict: policy=$pol installed=$inst mode=$mode → got $got, want $expect"
}
reset_case
unset SA02M_WITH_OPTIONAL 2>/dev/null || true
verdict_case disabled yes full    skip-disabled
verdict_case disabled no  full    skip-disabled
verdict_case disabled yes refresh skip-disabled
verdict_case disabled no  refresh skip-disabled
verdict_case present  yes full    install
verdict_case present  no  full    install
verdict_case present  yes refresh overlay
verdict_case present  no  refresh skip-absent
verdict_case absent   yes full    install
verdict_case absent   no  full    install
verdict_case absent   yes refresh overlay
verdict_case absent   no  refresh skip-absent
export SA02M_WITH_OPTIONAL=1
verdict_case disabled no  refresh install
verdict_case disabled no  full    install
verdict_case absent   no  refresh install
unset SA02M_WITH_OPTIONAL

# invalid ID ⇒ rc 2
sa02m_stack_verdict FOO >/dev/null 2>&1
[ $? -eq 2 ] && ok "verdict: invalid ID rc 2" || bad "verdict invalid ID rc wrong"

echo "── 10. unmask-only helper ──"
reset_case
seed nft.service masked inactive
sa02m_svc_unmask nft.service
[ "$(verbs nft.service)" = "unmask" ] && [ "$SA02M_SVC_LAST_RESULT" = unmasked ] \
    && ok "sa02m_svc_unmask: masked unit unmasked, nothing else" \
    || bad "sa02m_svc_unmask masked: got '$(verbs nft.service)'"
reset_case
seed nft.service enabled active
sa02m_svc_unmask nft.service
[ -z "$(verbs nft.service)" ] \
    && ok "sa02m_svc_unmask: unmasked unit is a no-op (delta rule)" \
    || bad "sa02m_svc_unmask no-op case made calls: '$(verbs nft.service)'"

echo "── 11. kick ──"
reset_case
seed kick.service - inactive
sa02m_svc_kick sa02m-web-update-check.service
if grep -q 'systemctl start sa02m-web-update-check.service' "$CALLS" \
   && ! grep -q 'enable sa02m-web-update-check' "$CALLS"; then
    ok "kick: start only, never enable"
else
    bad "kick calls wrong: $(cat "$CALLS")"
fi

echo "── 12. restart-if-active (frpc dependency reload, never-widen) ──"
# 12a. active unit ⇒ restart (reload the freshly installed dependency)
reset_case
seed ria.service enabled active 100
sa02m_svc_restart_if_active ria.service
[ "$(verbs ria.service)" = "restart" ] && [ "$SA02M_SVC_LAST_RESULT" = restarted ]     && ok "restart-if-active: active unit ⇒ restart only, LAST_RESULT=restarted"     || bad "restart-if-active active: verbs='$(verbs ria.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"
# 12b. operator-stopped unit ⇒ NO restart, NO start (the never-widen guarantee)
reset_case
seed ria2.service disabled inactive
sa02m_svc_restart_if_active ria2.service
[ -z "$(verbs ria2.service)" ] && [ "$SA02M_SVC_LAST_RESULT" = left-inactive ]     && ok "restart-if-active: operator-stopped unit ⇒ zero calls (never starts it)"     || bad "restart-if-active WIDENED a stopped unit: verbs='$(verbs ria2.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"
# 12c. ROOTFS build ⇒ no calls at all
reset_case
seed ria3.service enabled active 100
SA02M_ROOTFS_BUILD=1 sa02m_svc_restart_if_active ria3.service
[ -z "$(verbs ria3.service)" ]     && ok "restart-if-active: ROOTFS build ⇒ no runtime restart"     || bad "restart-if-active in ROOTFS made calls: '$(verbs ria3.service)'"
# 12d. ABSENT unit ⇒ a LOGGED NO-OP the calling module survives. Measured on
# bench 1.136 (2026-09-09): `systemctl is-active <unknown-unit>` prints
# "inactive" and exits 4, and the helper's `local _act` / `_act=$(...)` split
# handed that rc to the assignment — so under a module's `set -euo pipefail`
# the HELPER aborted and took the whole module with it (rc=4). Three call sites
# name a unit a field board does not have; scripts/11-devices.sh lost its nginx
# /api/devices* block that way on every board without sa02m-stand-api.service.
# The subshell below is the installer module: the statement AFTER the call must
# run, and no systemctl verb may be issued (never-widen still holds).
reset_case
seed ria4.service - absent                  # not on disk; the manager answers
rm -f "$T/ria4.survived" "$T/ria4.result" "$T/ria4.log"
(
    set -euo pipefail
    sa02m_svc_restart_if_active ria4.service
    printf '%s' "$SA02M_SVC_LAST_RESULT" > "$T/ria4.result"
    printf '%s' "$LOGCAP" > "$T/ria4.log"
    : > "$T/ria4.survived"                  # reached only if the caller survived
)
ria4_rc=$?
if [ "$ria4_rc" -eq 0 ] && [ -e "$T/ria4.survived" ] && [ -z "$(verbs ria4.service)" ] \
   && [ "$(cat "$T/ria4.result" 2>/dev/null)" = left-inactive ] \
   && grep -q 'не активен' "$T/ria4.log" 2>/dev/null; then
    ok "12d absent unit ⇒ logged no-op, zero calls, the set -e caller runs on"
else
    bad "12d absent unit KILLED the caller: subshell rc=$ria4_rc, next-statement-ran=$([ -e "$T/ria4.survived" ] && echo yes || echo NO), verbs='$(verbs ria4.service)', LAST_RESULT='$(cat "$T/ria4.result" 2>/dev/null)'"
fi
# 12e. The SAME abort, one rc lower and far more common in the field: a unit
# that EXISTS and is simply stopped answers rc 3, not 4. 12b already proves the
# never-widen behaviour for that unit, but it calls the helper from the harness,
# which does not run under `set -e` — so before the fix 12b passed while a real
# installer module died. Without this case the pin would cover only the rarer
# absent-unit shape (ship review 1.0.6.41, round 2). scripts/06b-rules.sh:50
# names sa02m-cloud-control.service, which is stopped on any un-enrolled board.
reset_case
seed ria5.service enabled inactive
rm -f "$T/ria5.survived" "$T/ria5.result"
(
    set -euo pipefail
    sa02m_svc_restart_if_active ria5.service
    printf '%s' "$SA02M_SVC_LAST_RESULT" > "$T/ria5.result"
    : > "$T/ria5.survived"
)
ria5_rc=$?
if [ "$ria5_rc" -eq 0 ] && [ -e "$T/ria5.survived" ] && [ -z "$(verbs ria5.service)" ]    && [ "$(cat "$T/ria5.result" 2>/dev/null)" = left-inactive ]; then
    ok "12e stopped unit (is-active rc 3) ⇒ the set -e caller runs on, still zero calls"
else
    bad "12e stopped unit KILLED the caller: subshell rc=$ria5_rc, next-statement-ran=$([ -e "$T/ria5.survived" ] && echo yes || echo NO), verbs='$(verbs ria5.service)', LAST_RESULT='$(cat "$T/ria5.result" 2>/dev/null)'"
fi

echo "── 13. first install of a package that lays AND starts its own unit (12-docker.sh order) ──"
# docker.io's postinst writes the unit file and enables+starts it. `absent` —
# the only first-install signal — needs no unit file on disk, so the capture
# must run BEFORE the package install; a capture after it sees enabled+active
# and the never-widen preserve branch keeps the package's autostart (audit
# 2026-09-08, D3: «Docker по умолчанию выключен» was false on fresh installs).
# 13a. capture BEFORE the package: absent → app off ⇒ disable + stop
reset_case
seed pkg.service - inactive                 # nothing on disk yet
sa02m_svc_capture pkg.service
seed pkg.service enabled active 100         # the package lands: postinst enabled + started it
sa02m_svc_apply pkg.service app off norestart --stack=DOCKER
[ "$(verbs pkg.service)" = "disable stop" ] && [ "$SA02M_SVC_LAST_RESULT" = left-inactive ] \
    && has_log "первая установка — выключен по умолчанию" \
    && ok "13a first install, capture BEFORE the package: app off ⇒ disable+stop, LAST_RESULT=left-inactive" \
    || bad "13a capture-before-package: verbs='$(verbs pkg.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT (log: $LOGCAP)"
# 13b. the defect shape — capture AFTER the package ⇒ preserve branch, autostart kept
reset_case
seed pkg2.service enabled active 100
sa02m_svc_capture pkg2.service
sa02m_svc_apply pkg2.service app off norestart --stack=DOCKER
if [ -z "$(verbs pkg2.service)" ] && [ "$SA02M_SVC_LAST_RESULT" = kept ]; then
    ok "13b capture AFTER the package: apply preserves enabled+active (zero calls) — why the order in 12-docker.sh matters"
else
    bad "13b capture-after-package: verbs='$(verbs pkg2.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"
fi
# 13c. the shipped module keeps that order: capture line precedes the package install line
if . .ai-dev/quality/checks/lib_check.sh 2>/dev/null && declare -F stripped_first_line >/dev/null; then
    cap_line=$(stripped_first_line scripts/12-docker.sh 'sa02m_svc_capture docker\.service')
    pkg_line=$(stripped_first_line scripts/12-docker.sh 'sa02m_pkg_install_tier thirdparty docker\.io')
    if [ -n "$cap_line" ] && [ -n "$pkg_line" ] && [ "$cap_line" -lt "$pkg_line" ]; then
        ok "13c scripts/12-docker.sh captures docker.service (line $cap_line) BEFORE the package install (line $pkg_line)"
    else
        bad "13c scripts/12-docker.sh order: capture line='$cap_line' package-install line='$pkg_line' — a first install cannot end disabled"
    fi
else
    bad "13c .ai-dev/quality/checks/lib_check.sh could not be sourced — the 12-docker.sh order was NOT verified (a skip is not a pass)"
fi

echo "── 14. a 0-byte unit fragment is BROKEN, not operator-masked ──"
# Bench 1.136 (2026-09-08): a hard reset mid-install left
# /etc/systemd/system/sa02m-flasher.service as an EMPTY regular file; systemd
# reads that as `masked`, and the re-run's capture preserved it as an operator
# decision (never-widen) — the flasher stayed dead until a hand repair.
# systemd never masks a unit whose fragment lives in /etc (a mask is a symlink
# to /dev/null), so `masked` + a 0-byte REGULAR file there is a torn install:
# state `broken` ⇒ the module's first-install default, with a WARN naming it.
# (docs/bugs/bench-136-reset.md, D5 step C.)

# 14a. masked + 0-byte regular fragment ⇒ en=broken; app on ⇒ enable + start
reset_case
seed svc-broken.service masked inactive
: > "$T/units/svc-broken.service"
sa02m_svc_capture svc-broken.service
if [ "${SA02M_SVC_EN[svc-broken.service]-}" = broken ]; then
    ok "14a capture reads masked + empty /etc fragment as en=broken"
else
    bad "14a capture: en='${SA02M_SVC_EN[svc-broken.service]-unset}' (expected broken)"
fi
# the module reinstalls the fragment and daemon-reloads before apply
printf '[Service]\nExecStart=/bin/true\n' > "$T/units/svc-broken.service"; seed svc-broken.service disabled inactive
sa02m_svc_apply svc-broken.service app on
if [ "$(verbs svc-broken.service)" = "enable start" ] && [ "$SA02M_SVC_LAST_RESULT" = started ] \
   && has_log "файл юнита пуст (обрыв прошлой установки)"; then
    ok "14a broken app unit: enable + start (first-install default), LAST_RESULT=started, WARN names the torn install"
else
    bad "14a broken app unit: verbs='$(verbs svc-broken.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT log: $LOGCAP"
fi
rm -f "$T/units/svc-broken.service"

# 14b. masked via a /dev/null SYMLINK in the same dir ⇒ still masked (1d holds)
reset_case
if ln -s /dev/null "$T/units/svc-sym.service" 2>/dev/null && [ -L "$T/units/svc-sym.service" ]; then
    seed svc-sym.service masked inactive
    sa02m_svc_capture svc-sym.service
    sa02m_svc_apply svc-sym.service app on
    if [ "${SA02M_SVC_EN[svc-sym.service]-}" = masked ] && [ -z "$(verbs svc-sym.service)" ] \
       && [ "$SA02M_SVC_LAST_RESULT" = left-masked ]; then
        ok "14b /dev/null symlink fragment stays masked: zero calls, left-masked (the operator's mask is a decision)"
    else
        bad "14b symlink mask: en='${SA02M_SVC_EN[svc-sym.service]-}' verbs='$(verbs svc-sym.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT"
    fi
else
    echo "SKIP  14b this filesystem cannot create a symlink (Git Bash on Windows) — the symlink-mask case ran under WSL/Linux only"
fi
rm -f "$T/units/svc-sym.service"

# 14c. masked + NON-empty regular fragment ⇒ masked as before (only a 0-byte file is torn)
reset_case
printf '[Service]\nExecStart=/bin/true\n' > "$T/units/svc-full.service"
seed svc-full.service masked inactive
sa02m_svc_capture svc-full.service
if [ "${SA02M_SVC_EN[svc-full.service]-}" = masked ]; then
    ok "14c a non-empty fragment reported masked stays masked (broken is the 0-byte case only)"
else
    bad "14c non-empty fragment: en='${SA02M_SVC_EN[svc-full.service]-}' (expected masked)"
fi
rm -f "$T/units/svc-full.service"

# 14d. infra: masked + 0-byte fragment ⇒ no pointless unmask, WARN, then enable
reset_case
: > "$T/units/infra-broken.service"
seed infra-broken.service masked inactive
sa02m_svc_apply infra-broken.service infra
if [ "$(verbs infra-broken.service)" = "enable" ] && has_log "файл юнита пуст"; then
    ok "14d infra broken fragment: enable without unmask, WARN names the torn install"
else
    bad "14d infra broken fragment: verbs='$(verbs infra-broken.service)' log: $LOGCAP"
fi
rm -f "$T/units/infra-broken.service"

echo "── 15. an absent unit in the systemd >=250 shape (is-enabled: stdout not-found, rc 4) ──"
# Bench 1.135 (systemd 255, 2026-09-23): `systemctl is-enabled <unknown>` prints
# `not-found` and exits 4, where systemd <250 printed nothing and exited 1. The
# absent witness read only the old shape, so capture recorded `not-found` (an
# EXISTING unit — a first install of an app unit left disabled and stopped) and
# the infra apply tried to enable a unit that is not there and WARNed «не
# удалось включить автозапуск» on every refresh (sa02m-userspace-watchdog on a
# refresh-born board). Case 4e keeps the old shape covered.

# 15a. capture: not-found/rc 4 + manager alive + no file on disk ⇒ absent
reset_case
seed svc-nf.service not-found absent
sa02m_svc_capture svc-nf.service
if [ "${SA02M_SVC_EN[svc-nf.service]-}" = absent ]; then
    ok "15a capture reads is-enabled 'not-found' rc 4 as en=absent"
else
    bad "15a capture: en='${SA02M_SVC_EN[svc-nf.service]-unset}' (expected absent)"
fi

# 15b. infra apply of a not-found unit ⇒ nothing, LAST_RESULT=absent, no WARN
reset_case
seed infra-nf.service not-found absent
sa02m_svc_apply infra-nf.service infra start
if [ -z "$(verbs infra-nf.service)" ] && [ "$SA02M_SVC_LAST_RESULT" = absent ] \
   && ! has_log "[WARN]"; then
    ok "15b not-found infra unit: nothing asserted, LAST_RESULT=absent, no WARN"
else
    bad "15b not-found infra unit: verbs='$(verbs infra-nf.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT log: $LOGCAP"
fi

# 15c. app first install: captured not-found, the module lays the unit ⇒ enable + start
reset_case
seed svc-nf2.service not-found absent
sa02m_svc_capture svc-nf2.service
seed svc-nf2.service disabled inactive     # the module installed the fragment + daemon-reload
sa02m_svc_apply svc-nf2.service app on
if [ "$(verbs svc-nf2.service)" = "enable start" ] && [ "$SA02M_SVC_LAST_RESULT" = started ] \
   && has_log "первая установка — включён и запущен"; then
    ok "15c not-found app unit: first-install branch — enable + start, LAST_RESULT=started"
else
    bad "15c not-found app unit: verbs='$(verbs svc-nf2.service)' LAST_RESULT=$SA02M_SVC_LAST_RESULT log: $LOGCAP"
fi

# 15d. not-found but the manager did not answer is-active ⇒ timeout, never absent
reset_case
seed svc-nf3.service not-found timeout
sa02m_svc_capture svc-nf3.service
if [ "${SA02M_SVC_EN[svc-nf3.service]-}" = timeout ]; then
    ok "15d not-found with a silent manager is en=timeout (a wedged D-Bus is never a first install)"
else
    bad "15d not-found + is-active timeout: en='${SA02M_SVC_EN[svc-nf3.service]-unset}' (expected timeout)"
fi

echo ""
if [ "$fails" -eq 0 ]; then
    echo "installer-svc-helpers: ALL OK"
    exit 0
fi
echo "installer-svc-helpers: $fails FAILURE(S)"
exit 1
