#!/bin/bash
# SA-02m update apply-core — installed as /usr/local/libexec/sa02m-update-runner.
#
# Network-free file/GitHub-shared apply path (plan §2.5–2.6):
#   - no install.sh / scripts/0*.sh / apt-get / git clone
#   - no rsync --delete on live trees
#   - no tar -xf -C /  (rollback restores journal backup paths only)
#   - imaging lock + the runtime watchdog held off (read back) for the apply window
#   - self-copy re-exec into $STATEDIR/runner/<txn>/runner before deploy
#
# Commands: apply (default) | recover | verify (post-boot health gate,
#           sa02m-update-verify.service) | reclaim (recover at runtime for a
#           transaction whose runner is gone) | version
# shellcheck shell=bash
set -euo pipefail

STATEDIR="${SA02M_UPDATE_STATEDIR:-/var/lib/sa02m-update}"
LOCKFILE="$STATEDIR/update.lock"
TXN_FILE="$STATEDIR/transaction.json"
LOGFILE="$STATEDIR/update.log"
PACKAGE_DEFAULT="$STATEDIR/incoming/package.sa02m"
IMAGING_LOCK="${SA02M_IMAGING_LOCK:-/run/sa02m-imaging.lock}"
VALIDATE_PY="${SA02M_UPDATE_VALIDATE_PY:-/opt/sa02m-update/lib/validate_package.py}"
VERSION_FILE="${SA02M_WEB_VERSION_FILE:-/var/www/network_config/VERSION}"
LEGACY_STATEDIR="${SA02M_WEB_BUILD_STATEDIR:-/var/lib/sa02m-web-build}"
# RuntimeWatchdogUSec (µs) READ BACK from the manager before the apply window
# held it off; empty = nothing was held, so nothing is restored. The old
# SA02M_RUNTIME_WATCHDOG_SEC seam restored a HARDCODED 15s over whatever the
# board really had, and only if the write worked at all (it never checked).
RUNTIME_WDT_PREV=""

# UPDATER_VERSION — what this runner reports against a package's min_updater.
# One home for "which release installed this runner": the stamp
# $STATEDIR/runner.version, written by every site that installs the runner
# binary — scripts/03-webserver.sh and scripts/update-www-only.sh
# (sa02m_stamp_runner_version in scripts/lib.sh) and this runner itself when a
# manifest deploys $RUNNER_BIN_DST (stamp_runner_version_after_deploy, below,
# journalled so an E_APPLY/E_HEALTH rollback restores the old stamp with the
# old binary). The stamp exists because the deployed VERSION file alone
# over-reports: scripts/update-www-only.sh on a delivery WITHOUT etc/ refreshes
# VERSION and not the runner, and such a board then claimed a runner it did
# not have (ship review 1.0.6.39, item 6). Derivation order: stamp → VERSION
# (a pre-1.0.6.40 board has no stamp yet; VERSION is right there because the
# runner ships in the same overlay) → the literal floor the first runner ever
# reported (a board with neither is a broken install, not an old one). The
# literal the derivation replaced was a 1.0.5.66 stamp every board reported
# forever, which made the packer's MIN_UPDATER unraisable (audit 2026-09-08,
# D2). Read once at start: apply deploys the new VERSION and stamp later, but
# the process running the compat gate is still the OLD runner, so the value is
# right. The env override stays for harnesses and the bench.
UPDATER_VERSION_FALLBACK=1.0.5.66
RUNNER_VERSION_FILE="$STATEDIR/runner.version"
RUNNER_BIN_DST="${SA02M_UPDATE_RUNNER_DST:-/usr/local/libexec/sa02m-update-runner}"
# The panel's nginx port on THIS board. Both manifests name it at the default
# 9999 — the packer seals the site file and the health URL on the build host,
# and the online manifest is generated from the same literal — so a board
# installed with `install.sh --port N` failed the health probe and rolled back
# every update, and an offline pack moved its panel to 9999 (audit 2026-09-28
# L4). The board's port has one home, read through the shared lib
# (etc/sa02m-web-port-lib.sh → /usr/local/lib); no lib on the board ⇒ the
# default, i.e. exactly the behaviour before the lib existed. Read-only here:
# only the installer writes the port file.
WEB_PORT_LIB="${SA02M_WEB_PORT_LIB:-/usr/local/lib/sa02m-web-port-lib.sh}"
WEB_PORT_PACKED=9999
NGINX_SITE_DST=/etc/nginx/sites-available/network_config
# Legacy password lines in the panel-served logs: the scrub has one home,
# shared with install.sh (etc/sa02m-web-log-scrub-lib.sh → /usr/local/lib).
WEB_LOG_SCRUB_LIB="${SA02M_WEB_LOG_SCRUB_LIB:-/usr/local/lib/sa02m-web-log-scrub-lib.sh}"
read_version_line() {  # $1=file → first "x.y[.z[.w]]" line, CRLF tolerated; empty when none
    if [ -f "$1" ]; then
        tr -d '\r' <"$1" | grep -E '^[0-9]+(\.[0-9]+){1,3}$' | head -1 || true
    fi
}
derive_updater_version() {
    local v=""
    v=$(read_version_line "$RUNNER_VERSION_FILE")
    [ -n "$v" ] || v=$(read_version_line "$VERSION_FILE")
    printf '%s\n' "${v:-$UPDATER_VERSION_FALLBACK}"
}
UPDATER_VERSION="${SA02M_UPDATER_VERSION:-$(derive_updater_version)}"

# Runner-owned preserve list (not in signed manifest) — plan §2.4.
# shellcheck disable=SC2034
PRESERVE_PATHS=(
    /etc/sa02m_web.env
    /etc/sa02m_*.conf
    /etc/network/interfaces.d/
    /etc/nginx/.htpasswd
    /etc/nginx/sites-enabled/000-sa02m-network_config
    /etc/sa02m-device-templates/
    /etc/sa02m-cloud/
    /var/lib/sa02m-flasher/
    /var/lib/sa02m-update/
    # Alice confs: the live layout is /etc/sa02m-alice/ (sa02m_alice
    # common/constants.py, scripts/06-alice.sh); the flat names are the older
    # layout factory reset still handles — kept so an old board stays covered.
    /etc/sa02m-alice/
    /etc/sa02m-alice-client.conf
    /etc/sa02m-alice-devices.conf
    /var/lib/sa02m-alice/
    # HomeKit bridge (docs/contracts/homekit-bridge.md §13-§14): the conf is the
    # operator's decision (enabled/interface/port), the state dir holds the
    # pairing keys — an OTA never overwrites either.
    /etc/sa02m-homekit/
    /var/lib/sa02m-homekit/
    # Home Connect client (docs/contracts/home-connect.md §12): the conf is the
    # operator's (enabled, Client ID), the state dir holds the OAuth tokens and
    # the call budget — an OTA never overwrites either.
    /etc/sa02m-homeconnect/
    /var/lib/sa02m-homeconnect/
    # Audio recorder (docs/contracts/audio-recorder.md §19): the conf and the
    # upload token are the operator's, the store holds the recordings and
    # the audit events — an OTA never overwrites any of them.
    /etc/sa02m-audio/
    /var/lib/sa02m-audio/
)

CMD="${1:-apply}"
IMAGING_HELD=0
LOCK_HELD=0
# `boot` while cmd_recover runs: sa02m-update-recover.service is ordered
# Before=nginx fcgiwrap, so a restart/reload job on either can never complete
# from inside it — restart_after_rollback skips them in this context.
RUNNER_CONTEXT=""
# The last deploy-side failure, for the transaction's error_message (1.0.6.52:
# rollback_from_journal used to stamp E_APPLY and no message on EVERY rollback,
# so the panel could not say why a board rolled back).
APPLY_FAIL_REASON=""
# What the last rollback_from_journal recorded — "rolled back" or "rollback
# incomplete" — for the callers' ERROR line, which used to say «rolled back»
# over a stage=error «rollback incomplete» transaction (review 1.0.6.54 R4-3).
ROLLBACK_OUTCOME=""

log() {
    local ts line
    # No forks: `date` + `mkdir` + `tee` per line were three processes on each
    # of the ~500 lines a deploy writes (1.0.6.54). Same `YYYY-MM-DD HH:MM:SS `
    # prefix (the panel tails this file). The state dir is created on demand —
    # the first line can precede ensure_dirs — and a log write never fails the
    # caller.
    printf -v ts '%(%Y-%m-%d %H:%M:%S)T' -1
    line="$ts $*"
    { printf '%s\n' "$line" >>"$LOGFILE"; } 2>/dev/null \
        || { mkdir -p "$STATEDIR" && printf '%s\n' "$line" >>"$LOGFILE"; } 2>/dev/null \
        || true
    printf '%s\n' "$line" >&2
}

die() {
    local code=$1
    shift
    log "ERROR [$code]: $*"
    local witness=null
    if [ "$code" = E_SIG ] && [ "${FILE_VALIDATION_BEFORE_DEPLOY:-0}" = 1 ]; then
        witness=$(boot_admission witness file-validator-rejected) || witness=null
    elif [ "$code" = E_BUSY ] && [ "${PREDEPLOY_PORT_REFUSAL:-0}" = 1 ]; then
        witness=$(boot_admission witness early-port-maintenance-refused) || witness=null
    fi
    txn_patch "stage=error" "result=failed" "error_code=$code" "error_message=$*" "finished_at=$(utc_now)" \
        "predeploy_failure=$witness" || true
    cleanup_imaging_lock || true
    exit 1
}

utc_now() { date -u +%Y-%m-%dT%H:%M:%SZ; }

ensure_dirs() {
    mkdir -p \
        "$STATEDIR/incoming" \
        "$STATEDIR/staging" \
        "$STATEDIR/rollback" \
        "$STATEDIR/state" \
        "$STATEDIR/runner" \
        "$STATEDIR/backup-export"
    chmod 0755 "$STATEDIR" 2>/dev/null || true
    chmod 0700 "$STATEDIR/incoming" 2>/dev/null || true
    chmod 0750 "$STATEDIR/staging" "$STATEDIR/rollback" "$STATEDIR/state" "$STATEDIR/runner" 2>/dev/null || true
}

migrate_legacy_state() {
    local f
    for f in deployed_commit deployed_at deployed_version; do
        if [ -f "$LEGACY_STATEDIR/$f" ] && [ ! -f "$STATEDIR/state/$f" ]; then
            install -m 644 "$LEGACY_STATEDIR/$f" "$STATEDIR/state/$f" 2>/dev/null || true
            log "legacy migrate: $LEGACY_STATEDIR/$f -> state/$f"
        fi
    done
    printf '%s\n' "$UPDATER_VERSION" >"$STATEDIR/state/updater_version"
    chmod 644 "$STATEDIR/state/updater_version" 2>/dev/null || true
}

# acquire_lock [WAIT_SECS] — the lock file's content is this process's pid; the
# status CGI reads it (lib_web_update.sh) to tell a live runner from a dead one.
# Opened for APPEND so a contender never truncates the holder's pid line; the
# pid is written only once the lock is ours. A wait is given by the two entry
# points that follow a handover: the cgroup-escaped runner (the handing-over
# process closes fd 9 just before systemd-run) and `verify` (recover may still
# be releasing).
try_lock() {  # [WAIT_SECS] — rc 1 when another runner holds the lock
    local wait=${1:-}
    mkdir -p "$STATEDIR"
    if [ "$(readlink /proc/$$/fd/9 2>/dev/null || true)" != "$LOCKFILE" ]; then
        exec 9>>"$LOCKFILE"
    fi
    if [ -n "$wait" ]; then
        flock -w "$wait" 9 || return 1
    else
        flock -n 9 || return 1
    fi
    printf '%s\n' "$$" >"$LOCKFILE"
    LOCK_HELD=1
    return 0
}

acquire_lock() {
    local wait=${1:-}
    if ! try_lock "$wait"; then
        log "ERROR [E_LOCK]: another update holds $LOCKFILE${wait:+ (waited ${wait}s)}"
        exit 1
    fi
}

# --- transaction.json helpers (temp → fdatasync → rename) --------------------

txn_exists() { [ -f "$TXN_FILE" ]; }

txn_get() {
    local key=$1
    python3 -c 'import json,sys
p,k=sys.argv[1],sys.argv[2]
try:
  d=json.load(open(p,encoding="utf-8"))
except Exception:
  sys.exit(0)
v=d.get(k,"")
if v is None: v=""
if isinstance(v,bool):
  print("true" if v else "false")
elif isinstance(v,(dict,list)):
  print(json.dumps(v,ensure_ascii=False))
else:
  print(v)
' "$TXN_FILE" "$key" 2>/dev/null || true
}

txn_has_key() {  # rc 0 when the transaction carries the key (even null/empty)
    python3 -c 'import json,sys
try:
  d=json.load(open(sys.argv[1],encoding="utf-8"))
except Exception:
  sys.exit(1)
sys.exit(0 if sys.argv[2] in d else 1)' "$TXN_FILE" "$1" 2>/dev/null
}

txn_patch() {
    # args: key=value ...
    TXN_FILE="$TXN_FILE" python3 - "$@" <<'PY'
import json, os, sys, time

path = os.environ["TXN_FILE"]
data = {}
if os.path.exists(path):
    with open(path, encoding="utf-8") as f:
        data = json.load(f)

def coerce(v):
    if v in ("true", "false"):
        return v == "true"
    if v.isdigit():
        return int(v)
    if v in ("null", ""):
        return None if v == "null" else v
    try:
        if v.startswith("{") or v.startswith("["):
            return json.loads(v)
    except Exception:
        pass
    return v

for arg in sys.argv[1:]:
    if "=" not in arg:
        continue
    k, v = arg.split("=", 1)
    data[k] = coerce(v)

now = time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())
data.setdefault("schema_version", 1)
data["updated_at"] = now

tmp = path + ".tmp.%d" % os.getpid()
with open(tmp, "w", encoding="utf-8") as f:
    json.dump(data, f, indent=2, sort_keys=True, ensure_ascii=False)
    f.write("\n")
    f.flush()
    os.fdatasync(f.fileno())
os.replace(tmp, path)
dirfd = os.open(os.path.dirname(path) or ".", os.O_RDONLY)
try:
    os.fsync(dirfd)
finally:
    os.close(dirfd)
PY
}

# --- imaging lock / watchdog (mandatory, plan §2.6) --------------------------

# ── BEGIN sa02m-runtime-watchdog (shared block — keep BYTE-IDENTICAL) ──────
# One home for "hold the systemd manager's hardware watchdog off while the
# live filesystem is being rewritten". Three callers cannot share a file:
# install.sh sources scripts/lib.sh out of an extracted tree, while
# etc/sa02m-update-runner.sh and etc/sa02m-factory-reset-runner.sh run
# standalone on the device, where scripts/ is not deployed. So the block is
# duplicated by construction and pinned byte-for-byte by
# scripts/dev/test-watchdog-hold.sh (the `cmp` idiom
# .ai-dev/quality/checks/watchdog-cap.sh already uses for the policy file).
# Nothing here logs: the three callers have different log() signatures — each
# logs what it got back.
#
# Policy home of the value being held off: etc/systemd/sa02m-watchdog.conf
# `[Manager] RuntimeWatchdogSec=15s` → /etc/systemd/system.conf.d/. At runtime
# the manager exposes it as the D-Bus property RuntimeWatchdogUSec (µs); on the
# bench board it reads 15000000. That property is WRITABLE only on systemd
# >= 250 — on an older manager `systemctl set-property --runtime Manager …`
# and the bus write are both silent no-ops. Nothing here trusts a write: the
# value is READ BACK and the caller is told what is really in force (the
# previous guard, etc/sa02m-update-runner.sh:216 before 1.0.6.41, logged
# «RuntimeWatchdogSec=0» without ever checking — quality-gate-rigor.md).
# The bus write is an OVERRIDE, so it survives the `daemon-reload` the modules
# do; restoring writes the previous value back as an override (the configured
# policy applies again from the next boot).
# `systemctl daemon-reexec` would also re-read the config and is deliberately
# NOT used here: re-execing PID 1 mid-install is a PID-1 event during the very
# window this hold protects, and there is no reason to add one when a runtime
# override does the job. It is NOT the incident's cause: D4 excludes it by
# timing, and the row that USED to lead there - the HW watchdog after a PID-1
# stall - is now excluded too, on the board (docs/bugs/bench-136-reset.md, D4
# addendum). Measured on 1.136, 2026-09-09: taking this hold makes PID 1 CLOSE
# /dev/watchdog0, so the timer is disarmed rather than merely unfed - the board
# then survives 40 s past its 16 s hardware timeout, and survives it again
# across a daemon-reexec, which is also why 01-system.sh:762 cannot undo the
# hold. So this helper is not what keeps the board alive during an install;
# what it does keep is the report honest.
sa02m_runtime_watchdog_usec() {   # prints RuntimeWatchdogUSec in µs; rc=1 when unreadable
    local v=""
    command -v busctl >/dev/null 2>&1 || return 1
    v=$(timeout -k 2s 10s busctl get-property org.freedesktop.systemd1 /org/freedesktop/systemd1 \
            org.freedesktop.systemd1.Manager RuntimeWatchdogUSec 2>/dev/null) || return 1
    v=${v##* }                      # "t 15000000" → "15000000"
    case "$v" in ''|*[!0-9]*) return 1 ;; esac
    printf '%s\n' "$v"
}

# <µs> → prints the value ACTUALLY in force after the attempt; rc=0 ONLY when
# that equals the requested one, rc=1 when the manager cannot be read at all
# (no busctl, chroot, dead D-Bus), rc=2 on a bad argument.
sa02m_runtime_watchdog_set() {
    local want=${1:-} now
    case "$want" in ''|*[!0-9]*) return 2 ;; esac
    now=$(sa02m_runtime_watchdog_usec) || return 1
    if [ "$now" != "$want" ] && command -v busctl >/dev/null 2>&1; then
        timeout -k 2s 10s busctl set-property org.freedesktop.systemd1 /org/freedesktop/systemd1 \
            org.freedesktop.systemd1.Manager RuntimeWatchdogUSec t "$want" >/dev/null 2>&1 || true
        now=$(sa02m_runtime_watchdog_usec) || return 1
    fi
    if [ "$now" != "$want" ] && command -v systemctl >/dev/null 2>&1; then
        timeout -k 2s 10s systemctl set-property --runtime Manager "RuntimeWatchdogSec=${want}us" >/dev/null 2>&1 || true
        now=$(sa02m_runtime_watchdog_usec) || return 1
    fi
    printf '%s\n' "$now"
    [ "$now" = "$want" ]
}
# ── END sa02m-runtime-watchdog ─────────────────────────────────────────────

# The value held off for the apply window lives in THREE processes at least —
# the launching runner, its self-copy after `exec`, the cgroup-escaped copy —
# and across a reboot into recover/verify. A shell variable survives none of
# that: until 1.0.6.52 every runner-path apply left RuntimeWatchdogUSec=0
# until the next reboot (field incident, H5). So the value is persisted in the
# transaction (runtime_wdt_prev_usec, empty when nothing was held) and every
# entry point that inherits an existing imaging lock reloads it here first.
# The configured policy is the fallback for a transaction an OLDER launcher
# wrote (no field) while the live value is 0 — the delivering update's shape.
runtime_wdt_policy_usec() {   # prints the policy RuntimeWatchdogSec in µs; rc=1 when unparseable
    local f="${SA02M_WATCHDOG_POLICY_FILE:-/etc/systemd/system.conf.d/sa02m-watchdog.conf}" raw num unit
    [ -r "$f" ] || return 1
    raw=$(grep -E '^[[:space:]]*RuntimeWatchdogSec=' "$f" | tail -n1) || true
    raw=${raw#*=}
    raw=$(printf '%s' "$raw" | tr -d '[:space:]\r')
    [ -n "$raw" ] || return 1
    num=${raw%%[!0-9]*}
    unit=${raw#"$num"}
    [ -n "$num" ] || return 1
    case "$unit" in
        ''|s|sec|seconds) printf '%s\n' $((num * 1000000)) ;;
        ms|msec)          printf '%s\n' $((num * 1000)) ;;
        us|usec)          printf '%s\n' "$num" ;;
        m|min|minutes)    printf '%s\n' $((num * 60000000)) ;;
        *) return 1 ;;
    esac
}

load_runtime_wdt_prev() {
    local v live policy
    v=$(txn_get runtime_wdt_prev_usec)
    case "$v" in ''|*[!0-9]*) v="" ;; esac
    if [ -n "$v" ]; then
        RUNTIME_WDT_PREV=$v
        return 0
    fi
    # Field present but empty: the earlier process found nothing to hold off.
    txn_has_key runtime_wdt_prev_usec && return 0
    live=$(sa02m_runtime_watchdog_usec 2>/dev/null) || live=""
    [ "$live" = "0" ] || return 0
    if policy=$(runtime_wdt_policy_usec); then
        RUNTIME_WDT_PREV=$policy
        log "runtime watchdog: previous value unknown (older launcher) — restoring the configured policy ${policy}us"
    else
        log "WARN: runtime watchdog: previous value unknown (older launcher) and no parsable policy file — left at 0 until reboot"
    fi
    return 0
}

install_imaging_lock() {
    date -Iseconds >"$IMAGING_LOCK"
    sync
    systemctl stop net-watchdog sa02m-watchdog-feed 2>/dev/null || true
    # The link monitor starts fix-eth@ on link-up, which must not run mid-update.
    _systemctl_bounded 10 stop sa02m-link-monitor || true
    local now=""
    # A value reloaded from the transaction (load_runtime_wdt_prev) wins: the
    # manager already reads 0 once a hold is in force, and "held off 0" would
    # restore 0.
    if [ -z "$RUNTIME_WDT_PREV" ]; then
        RUNTIME_WDT_PREV=$(sa02m_runtime_watchdog_usec 2>/dev/null) || RUNTIME_WDT_PREV=""
    fi
    # A manager already at 0 under a configured policy is an earlier hold's
    # residue (a killed recover, bench 1.135 2026-09-23), not a board without a
    # watchdog: holding off 0 would "restore" 0 at the end. Hold the policy value.
    if [ "$RUNTIME_WDT_PREV" = 0 ]; then
        local _policy
        if _policy=$(runtime_wdt_policy_usec); then
            log "runtime watchdog already 0 under a configured policy — an earlier hold's residue; ${_policy}us will be restored"
            RUNTIME_WDT_PREV=$_policy
        fi
    fi
    if [ -n "$RUNTIME_WDT_PREV" ] && [ "$RUNTIME_WDT_PREV" != 0 ]; then
        if now=$(sa02m_runtime_watchdog_set 0); then
            log "imaging lock installed ($IMAGING_LOCK); runtime watchdog held off (was ${RUNTIME_WDT_PREV}us, now ${now}us)"
        else
            RUNTIME_WDT_PREV=""
            log "imaging lock installed ($IMAGING_LOCK); WARNING: runtime watchdog still ${now:-unknown}us — the manager refused the change, the apply runs with it armed"
        fi
    else
        log "imaging lock installed ($IMAGING_LOCK); runtime watchdog ${RUNTIME_WDT_PREV:-unreadable} — nothing to hold off"
    fi
    IMAGING_HELD=1
    txn_patch "imaging_lock=true" "runtime_wdt_prev_usec=${RUNTIME_WDT_PREV:-}" || true
}

# Put the held-off value back; the outcome text lands in WDT_RESTORE_MSG (not
# printed: a `$(…)` caller would run this in a subshell and the clearing of
# RUNTIME_WDT_PREV would never reach it). Shared by cleanup_imaging_lock and
# the EXIT trap (which keeps the lock file at a rolling stage but must never
# leave the hardware watchdog off). Clears RUNTIME_WDT_PREV once restored so a
# later cleanup on the same process does not restore twice.
WDT_RESTORE_MSG=""
restore_runtime_wdt() {
    local now=""
    if [ -z "$RUNTIME_WDT_PREV" ]; then
        WDT_RESTORE_MSG='не менялся'
        return 0
    fi
    if now=$(sa02m_runtime_watchdog_set "$RUNTIME_WDT_PREV"); then
        WDT_RESTORE_MSG="restored to ${now}us"
    else
        WDT_RESTORE_MSG="RESTORE FAILED: wanted ${RUNTIME_WDT_PREV}us, in force ${now:-unknown}us"
    fi
    RUNTIME_WDT_PREV=""
    return 0
}

cleanup_imaging_lock() {
    if [ "$IMAGING_HELD" != "1" ] && [ ! -f "$IMAGING_LOCK" ]; then
        return 0
    fi
    local wdt
    restore_runtime_wdt
    wdt=$WDT_RESTORE_MSG
    # --no-block: at boot (recover, DefaultDependencies=no) the network is not
    # up yet and a blocking start would sit inside recover's own timeout.
    _systemctl_bounded 20 start --no-block net-watchdog || true
    # Given back only where enabled: an OTA-only board has the unit file, not the enablement.
    _systemctl_bounded 10 is-enabled --quiet sa02m-link-monitor && _systemctl_bounded 20 start --no-block sa02m-link-monitor || true
    # sa02m-watchdog-feed is optional; leave stopped if it was inactive.
    rm -f "$IMAGING_LOCK"
    IMAGING_HELD=0
    txn_patch "imaging_lock=false" || true
    log "imaging lock cleared; runtime watchdog $wdt"
}

# --- cancel / preflight ------------------------------------------------------

cancel_requested() { [ -f "$STATEDIR/cancel" ]; }

honour_cancel_if_early() {
    local stage
    stage=$(txn_get stage)
    case "$stage" in
        uploaded|validating|backing_up)
            if cancel_requested; then
                rm -f "$STATEDIR/cancel"
                wipe_incoming_staging
                txn_patch "stage=cancelled" "result=cancelled" "error_code=E_CANCEL" \
                    "error_message=cancelled by operator" "finished_at=$(utc_now)"
                cleanup_imaging_lock || true
                log "cancelled at stage=$stage"
                exit 0
            fi
            ;;
    esac
}

wipe_incoming_staging() {
    local txn
    txn=$(txn_get id)
    rm -f "$STATEDIR/incoming/package.partial" 2>/dev/null || true
    # Keep package.sa02m on cancel-after-upload? Plan recover wipes incoming on
    # uploaded/validating/cancelled. Apply-cancel does the same for early stages.
    rm -f "$PACKAGE_DEFAULT" 2>/dev/null || true
    if [ -n "$txn" ]; then
        rm -rf "$STATEDIR/staging/$txn" "$STATEDIR/runner/$txn" 2>/dev/null || true
    fi
}

preflight_commands() {
    local cmds=(
        /bin/bash /usr/bin/python3 /usr/bin/openssl
        /usr/bin/tar /usr/bin/gzip /usr/bin/sha256sum
        /usr/bin/flock /usr/bin/systemctl /usr/bin/install
        /usr/local/libexec/sa02m-update-runner
    )
    local c
    for c in "${cmds[@]}"; do
        if [ ! -x "$c" ] && [ ! -e "$c" ]; then
            # During bootstrap the installed path may be this script under /etc
            # before 03-webserver copies it; accept $0 as the runner.
            if [ "$c" = /usr/local/libexec/sa02m-update-runner ]; then
                continue
            fi
            die E_CMD "missing command: $c"
        fi
    done
}

preflight_space() {
    local pkg=$1
    local pkg_size free need
    pkg_size=$(stat -c%s "$pkg" 2>/dev/null || stat -f%z "$pkg")
    free=$(df -B1 --output=avail "$STATEDIR" | tail -1 | tr -d ' ')
    need=$((pkg_size * 3))
    if [ "$need" -lt 67108864 ]; then
        need=67108864
    fi
    if [ "${free:-0}" -lt "$need" ]; then
        die E_SPACE "free_bytes=$free need=$need"
    fi
}

# --- leave a foreign cgroup before anything destructive ---------------------
#
# Launched from the web panel («Применить» → web_update_apply.cgi →
# `nohup sudo -n sa02m-web-update-apply &`) this runner lives in
# 0::/system.slice/fcgiwrap.service: sudo's PAM stack on the board carries no
# pam_systemd, so nothing moves the process out (measured on bench 1.135,
# 2026-09-23). The health gate's first step after stage=verifying is
# `systemctl restart fcgiwrap`, and fcgiwrap.service is KillMode=mixed — once
# the main process exits every remaining member of the cgroup is SIGKILLed,
# this runner included: no EXIT trap, transaction.json frozen at verifying/85,
# imaging lock and watchdog hold left behind, nginx serving the new tree from
# disk (the Skolkovo incident, six boards). The runner therefore re-launches
# ITSELF as a transient system unit (systemd-run, KillMode=process) as soon as
# it starts, hands the lock over and exits 0 — at the very start of cmd_apply,
# before prepare/backup. HONEST LIMIT: self_reexec_before_deploy copies the
# INSTALLED runner (`readlink -f "$0"`) and execs the copy, so the update that
# DELIVERS this code to a ≤1.0.6.51 board runs entirely under the old runner —
# the escape first bites on the update after it; that first OTA still freezes
# at «Проверка сервисов 85 %» and completes at the next boot (recover → verify)
# or via `runner reclaim`. Runner-side rather than launcher-side on purpose: the
# launcher on the field boards is the OLD one too. The offline path
# (sa02m-update.service) and an SSH launch (session scope) never match and
# are only logged. Failure mode is «continue in place» (logged): a board with a
# broken systemd-run still updates and is now recoverable by recover→verify at
# boot. Harness: scripts/dev/test-update-cgroup-escape.sh.
ESCAPED=0
ESCAPE_UNIT=""
escape_foreign_cgroup() {
    local txn=$1 cgfile="${SA02M_UPDATE_CGROUP_FILE:-/proc/self/cgroup}" cg unit rc v self
    local -a args
    cg=$(tr '\n' ' ' <"$cgfile" 2>/dev/null) || cg=""
    cg=${cg% }
    log "runner cgroup: ${cg:-unreadable}"
    [ "${SA02M_UPDATE_ESCAPED:-0}" = 1 ] && return 0
    case "$cg " in
        */fcgiwrap.service\ *) ;;
        *) return 0 ;;
    esac
    if ! command -v systemd-run >/dev/null 2>&1; then
        log "WARN: systemd-run missing — continuing inside $cg (a fcgiwrap restart will kill this runner; a reboot then completes the update)"
        return 0
    fi
    unit="sa02m-update-apply-${txn:0:8}"
    log "re-launching as transient unit $unit: fcgiwrap KillMode=mixed SIGKILLs this cgroup when the health gate restarts fcgiwrap"
    args=(--unit="$unit" --collect --quiet
          -p Nice=5 -p IOSchedulingClass=best-effort -p IOSchedulingPriority=6
          -p KillMode=process -p TimeoutStopSec=30
          --setenv=SA02M_UPDATE_ESCAPED=1
          --setenv=SA02M_UPDATE_STATEDIR="$STATEDIR"
          --setenv=SA02M_UPDATE_REEXEC="${SA02M_UPDATE_REEXEC:-0}")
    for v in SA02M_IMAGING_LOCK SA02M_UPDATE_VALIDATE_PY SA02M_WEB_VERSION_FILE \
             SA02M_WEB_BUILD_STATEDIR SA02M_UPDATER_VERSION SA02M_UPDATE_RUNNER_DST; do
        if [ -n "${!v:-}" ]; then
            args+=(--setenv="$v=${!v}")
        fi
    done
    self=$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")
    # Release the lock so the new process can take it (acquire_lock waits 15 s
    # on the other side); re-take it if the launch fails — nobody else contends.
    exec 9>&-
    LOCK_HELD=0
    if timeout 30 systemd-run "${args[@]}" "$self" apply; then
        ESCAPED=1
        ESCAPE_UNIT=$unit
        return 0
    else
        rc=$?
    fi
    log "WARN: systemd-run failed (rc=$rc) — continuing in place"
    acquire_lock
    return 0
}

# --- self-copy re-exec before deploy -----------------------------------------

self_reexec_before_deploy() {
    if [ "${SA02M_UPDATE_REEXEC:-0}" = "1" ]; then
        return 0
    fi
    local txn dest src
    txn=$(txn_get id)
    [ -n "$txn" ] || die E_INTERNAL "missing transaction id before re-exec"
    dest="$STATEDIR/runner/$txn/runner"
    mkdir -p "$STATEDIR/runner/$txn"
    src=$(readlink -f "$0" 2>/dev/null || printf '%s' "$0")
    install -m 755 "$src" "$dest"
    sync
    log "self-copy re-exec: $dest"
    export SA02M_UPDATE_REEXEC=1
    export SA02M_UPDATE_STATEDIR="$STATEDIR"
    exec "$dest" apply
}

# --- GitHub overlay handoff (source=github, unsigned internal manifest) ------

prepare_github_overlay() {
    local txn=$1
    local overlay_src
    overlay_src=$(txn_get overlay_path)
    [ -n "$overlay_src" ] && [ -d "$overlay_src" ] || die E_TAR "github overlay_path missing"
    local stage_dir="$STATEDIR/staging/$txn"
    mkdir -p "$stage_dir/overlay" "$stage_dir/backups" "$stage_dir/meta"
    # Materialize overlay (repo checkout) into staging for per-file deploy. The
    # clone's own .git/ (the pack — ~6 MB, 1,100+ objects) is never deployed
    # (map_dst below maps nothing under it), so it is left out of the copy and
    # of the manifest rglob (1.0.6.54).
    if command -v rsync >/dev/null 2>&1; then
        rsync -a --delete --exclude=/.git "$overlay_src/" "$stage_dir/overlay/" || die E_APPLY "rsync overlay failed"
    else
        rm -rf "$stage_dir/overlay"
        mkdir -p "$stage_dir/overlay"
        cp -a "$overlay_src/." "$stage_dir/overlay/" || die E_APPLY "cp overlay failed"
        rm -rf "$stage_dir/overlay/.git"
    fi
    OVERLAY="$stage_dir/overlay" META="$stage_dir/meta" VALIDATE_LIB="${VALIDATE_PY:-/opt/sa02m-update/lib/validate_package.py}" \
    TARGET_VER="$(txn_get target_version)" TARGET_COMMIT="$(txn_get target_commit)" \
    PREV_VER="$(txn_get previous_version)" \
    python3 <<'PY' || die E_COMPAT "github manifest build failed"
import json, os, re
from pathlib import Path

overlay = Path(os.environ["OVERLAY"])
meta = Path(os.environ["META"])
meta.mkdir(parents=True, exist_ok=True)

# One of four copies of the destination allow-list (runner x2, packer, validator);
# the ota-dst-allowlist-parity row keeps them equal - change all four together.
DST_RE = re.compile(
    r"^/(var/www/network_config/|usr/local/(sbin|lib|libexec)/|"
    r"opt/sa02m-[a-z0-9-]+/|opt/mplc4/(mplc_cyntron|mplc_protocol_fast_modbus)\.so$|"
    r"etc/systemd/system/sa02m-|"
    r"etc/nginx/|etc/tmpfiles\.d/|etc/sudoers\.d/|"
    r"etc/default/sa02m-|"
    r"etc/sa02m-update/trusted-keys/|"
    r"usr/local/bin/fix-eth\.sh$|"
    r"usr/local/share/sa02m/(vendor-payloads\.json|nodered\.service)$|"
    r"etc/network/if-pre-up\.d/sa02m-ethernet-mac$|"
    r"etc/systemd/system/mplc4\.service\.d/sa02m-ethernet-identity\.conf$|"
    r"etc/dhcp/dhclient-exit-hooks\.d/eth1-default-route$)"
)
# Git-tracked MPLC plugins (firmware/mplc4/) → /opt/mplc4/<name>. Closed set —
# never map arbitrary firmware/* into the live RT tree.
MPLC_OTA_PLUGINS = frozenset({
    "mplc_cyntron.so",
    "mplc_protocol_fast_modbus.so",
})

def map_dst(rel: str):
    rel = rel.replace("\\", "/").lstrip("./")
    if rel in (
        "etc/systemd/system/sa02m-status-cache.service",
        "etc/systemd/system/sa02m-phase-energy.service",
    ):
        # Full installers own the libexec payload and initial service policy;
        # an OTA-only unit would be orphaned. Keep the offline packer's boundary.
        return None
    if rel == "etc/sa02m-update-state-migrate.sh":
        return None  # Checkout-only installer preflight; not a runtime helper.
    if rel == 'etc/sa02m-vendor-install.py':
        return '/usr/local/lib/sa02m-vendor-install.py'
    if rel == 'etc/vendor-payloads.json':
        return '/usr/local/share/sa02m/vendor-payloads.json'
    if rel == 'etc/systemd/system/nodered.service':
        return '/usr/local/share/sa02m/nodered.service'
    if rel.startswith("www/network_config/"):
        # rel is www/network_config/... → /var/www/network_config/...
        return "/var/" + rel
    if rel.startswith("opt/sa02m-"):
        return "/" + rel
    if rel.startswith("usr/local/"):
        return "/" + rel
    if rel.startswith("etc/sa02m-update/trusted-keys/"):
        return "/" + rel
    if rel.startswith("etc/tmpfiles.d/"):
        return "/" + rel
    if rel.startswith("etc/sudoers.d/"):
        return "/" + rel
    if rel.startswith("etc/systemd/system/") and "sa02m-" in rel:
        return "/" + rel
    if rel.startswith("etc/systemd/") and "sa02m-" in Path(rel).name:
        return "/etc/systemd/system/" + Path(rel).name
    name = Path(rel).name
    # MPLC RT plugins (licence publisher + Fast Modbus) — otherwise web OTA
    # never refreshes them and the licence card falls back to a log scrape.
    if rel.startswith("firmware/mplc4/") and name in MPLC_OTA_PLUGINS:
        return "/opt/mplc4/" + name
    # The static-IP watchdog (02-network.sh installs it to /usr/local/bin) —
    # the one exact /usr/local/bin path the allow-list admits (1.0.7.19); the
    # 1.0.7.12 late-cable fix reached boards only by install.sh without it.
    # Gate: fix-eth-ota-delivery.
    if rel in ("etc/network/if-pre-up.d/sa02m-ethernet-mac", "etc/systemd/system/mplc4.service.d/sa02m-ethernet-identity.conf"):
        return "/" + rel
    # Match the exact path used by RTC timers and pre-start ExecStop. The
    # installed runner builds the GitHub manifest; bootstrap an older runner
    # with a signed offline pack or full refresh before relying on this map.
    if rel in ("etc/sa02m-iface-canonical.sh", "etc/sa02m-pre-start.sh", "etc/sa02m-rtc-sync.sh"):
        return "/usr/local/sbin/" + Path(rel).name
    if rel == "etc/fix-eth.sh":
        return "/usr/local/bin/fix-eth.sh"
    # Helpers etc/sa02m-*.sh → /usr/local/sbin or lib
    if rel.startswith("etc/") and name.startswith("sa02m-"):
        if name.endswith("-lib.sh") or name in ("sa02m-web-build-lib.sh", "sa02m-web-auth-lib.sh", "sa02m-stacks-policy.sh"):
            return "/usr/local/lib/" + name
        # Privileged helpers sudo grants by an explicit path must land at THAT
        # path — a stripped extension deploys a twin nobody calls and leaves the
        # granted file stale (audit B1 deploy gap). Gate: sudoers-pin-contract.
        if name == "sa02m-mqtt-external-info.py":
            return "/usr/local/sbin/" + name
        if name.endswith(".sh") or name in (
            "sa02m-web-update-check", "sa02m-web-update-apply",
            "sa02m-set-cpu-profile", "sa02m-set-storage-auto-format",
        ):
            base = name[:-3] if name.endswith(".sh") and name not in (
                "sa02m-web-reboot.sh", "sa02m-web-restart-services.sh",
                "sa02m-web-service-ctl.sh", "sa02m-web-root-cmd.sh",
                "sa02m-rs485-stats.sh", "sa02m-kernel-select.sh",
                "sa02m-cpu-profile.sh", "sa02m-web-backup.sh",
                "sa02m-restore-backup.sh",
            ) else name
            # Keep .sh for scripts that install with extension
            if name in (
                "sa02m-web-reboot.sh", "sa02m-web-restart-services.sh",
                "sa02m-web-service-ctl.sh", "sa02m-web-root-cmd.sh",
                "sa02m-rs485-stats.sh", "sa02m-kernel-select.sh",
                "sa02m-cpu-profile.sh", "sa02m-web-backup.sh",
                "sa02m-restore-backup.sh", "sa02m-update-runner.sh",
                "sa02m-update-inspect.sh", "sa02m-update-control.sh", "sa02m-factory-reset-runner.sh",
                "sa02m-iface-conf-write.sh", "sa02m-usb-power.sh",
                "sa02m-ensure-eth1-dhcp-hook.sh",
                "sa02m-conf-rm.sh", "sa02m-mplc-project-deploy.sh",
            ):
                if "runner" in name or "inspect" in name or "factory-reset" in name or name == "sa02m-update-control.sh":
                    return "/usr/local/libexec/" + name.replace(".sh", "")
                return "/usr/local/sbin/" + name
            return "/usr/local/sbin/" + base
    # eth1 DHCP default-route exit-hook (panel/installer parity on OTA boards)
    if rel == "etc/dhcp/dhclient-exit-hooks.d/eth1-default-route":
        return "/etc/dhcp/dhclient-exit-hooks.d/eth1-default-route"
    # Template, not a live site. render_nginx_template() substitutes __PORT__
    # and __WEB_ROOT__ in the staged copy before this path is packed.
    if rel == "etc/nginx/network_config.conf":
        return "/etc/nginx/sites-available/network_config"
    return None

def render_nginx_template(overlay: Path) -> None:
    """Substitute the nginx template in the staged overlay.

    The repo file is a template. A raw copy would put __PORT__ into the live
    site and nginx -t would reject it. Port and root come from the site already
    on the board; a board with no site yet gets the installer defaults.
    """
    src = overlay / "etc/nginx/network_config.conf"
    if not src.is_file():
        return
    text = src.read_text(encoding="utf-8")
    if "__PORT__" not in text and "__WEB_ROOT__" not in text:
        return
    port, web_root = "9999", "/var/www/network_config"
    live = os.environ.get("SA02M_NGINX_SITE") or "/etc/nginx/sites-available/network_config"
    try:
        live_text = Path(live).read_text(encoding="utf-8", errors="replace")
    except OSError:
        live_text = ""
    found = re.search(r"(?m)^\s*listen\s+(\d{2,5})\s+default_server\s*;", live_text)
    if found:
        n = int(found.group(1))
        if 1 <= n <= 65535:
            port = found.group(1)
    found = re.search(r"(?m)^\s*root\s+(/[A-Za-z0-9_./-]*)\s*;", live_text)
    if found and ".." not in found.group(1).split("/"):
        web_root = found.group(1).rstrip("/") or found.group(1)
    src.write_text(
        text.replace("__PORT__", port).replace("__WEB_ROOT__", web_root),
        encoding="utf-8", newline="\n")

def deploy_mode(rel: str, dst: str) -> str:
    if dst == "/etc/network/if-pre-up.d/sa02m-ethernet-mac":
        return "0755"
    # Mode follows DESTINATION role, not source extension. Extension-less helpers
    # (sa02m-set-storage-auto-format, sa02m-set-cpu-profile) land in
    # /usr/local/sbin and must stay executable — see private/BUG-ota-mode-0644.md.
    if dst == "/usr/local/lib/sa02m-vendor-install.py":
        return "0755"
    if dst.startswith("/usr/local/sbin/") or dst.startswith("/usr/local/libexec/"):
        return "0755"
    if dst.startswith("/usr/local/bin/"):
        return "0755"
    if dst.startswith("/etc/dhcp/dhclient-exit-hooks.d/"):
        return "0755"
    if rel.endswith(".cgi") or rel.endswith(".sh"):
        return "0755"
    if dst.startswith("/opt/mplc4/") and rel.endswith(".so"):
        return "0755"
    return "0644"

deploy = []
# After `deploy = []`: ota-deploy-mode-contract extracts deploy_mode up to that
# line and execs the slice. A call above it runs during the extract.
render_nginx_template(overlay)
for p in overlay.rglob("*"):
    if not p.is_file():
        continue
    rel = p.relative_to(overlay).as_posix()
    if "__pycache__" in rel or rel.endswith(".pyc"):
        continue
    dst = map_dst(rel)
    if not dst or not DST_RE.match(dst):
        continue
    mode = deploy_mode(rel, dst)
    owner = "www-data:www-data" if dst.startswith("/var/www/") else "root:root"
    deploy.append({"src": rel, "dst": dst, "mode": mode, "owner": owner})

vendor_inputs = {"etc/sa02m-vendor-install.py", "etc/vendor-payloads.json", "etc/systemd/system/nodered.service"}
vendor_present = vendor_inputs.intersection(item["src"] for item in deploy)
if vendor_present and vendor_present != vendor_inputs:
    raise ValueError("incomplete pinned vendor installer boundary")
activation = any(i['src'].startswith(('opt/sa02m-runtime-transition/', 'opt/sa02m-python-manager/')) or
                 i['src'] in ('usr/local/libexec/sa02m-runtime-activate', 'usr/local/libexec/sa02m-python-consumer')
                 for i in deploy)
if activation:
    import sys
    sys.path.insert(0, str(Path(os.environ['VALIDATE_LIB']).parent))
    from runtime_delivery import ordered
    deploy = ordered(deploy, overlay)
ver = os.environ.get("TARGET_VER") or ""
if not ver:
    vf = overlay / "www/network_config/VERSION"
    if vf.is_file():
        for line in vf.read_text(encoding="utf-8", errors="replace").splitlines():
            s = line.strip()
            if s and not s.startswith("#") and re.match(r"^\d+(\.\d+){2,3}$", s):
                ver = s
                break
commit = os.environ.get("TARGET_COMMIT") or ("0" * 40)
manifest = {
    "schema_version": 1,
    "product": "SA-02m",
    "model": "A40i",
    "arch": "armv7l",
    "version": ver or "0.0.0.0",
    "repo_commit": commit if re.fullmatch(r"[0-9a-f]{40}", commit) else ("0" * 40),
    "built_at": __import__("time").strftime("%Y-%m-%dT%H:%M:%SZ", __import__("time").gmtime()),
    "signing_key_id": "github-unsigned",
    "min_updater": "1.0.8.3" if activation else "1.0.8.2" if vendor_present else "1.0.7.5",
    "min_version": "1.0.5.60",
    "payload": {"size": 0, "sha256": "0" * 64, "uncompressed_size_max": 1},
    "preflight": {
        "commands": ["/bin/bash", "/usr/bin/python3", "/usr/bin/install", "/usr/bin/systemctl"],
        "free_bytes_min": 67108864,
        "free_bytes_multiplier": 3,
    },
    "deploy": deploy,
    "services": {
        "daemon_reload": True,
        "stop_before_apply": ["sa02m-flasher"],
        "enable": [
            "sa02m-devices-api.service",
            "sa02m-devices-logger.service",
            # Boot-time DNS belt (docs/contracts/boot-network-dns.md). Deploying
            # the unit file is NOT enough: without an entry here no
            # multi-user.target.wants symlink is ever created and the unit stays
            # inert forever. Enable only, never restart[]: it is a Type=oneshot
            # whose job is the NEXT boot, and restart[] feeds the health check.
            "sa02m-dns-ensure.service",
        ],
        "restart": [
            "fcgiwrap",
            "nginx",
            "sa02m-flasher",
            "sa02m-devices-api",
            "sa02m-devices-logger",
            # Reload MPLC plugins after OTA (mplc_cyntron.so publishes licence).
            # Masked/disabled units are skipped by the health loop; restart uses
            # the same soft || true path as other optional services.
            "mplc4",
            # Telemetry owns its own device id and its legacy-retained clear
            # (1.0.6.22), so the new .py on disk changes nothing until the
            # process restarts. Safe here: it touches /proc, /sys and i2c bus 2
            # only, never an RS-485 port — unlike sa02m-modbus-mqtt, which
            # stays OUT of this list under the port-lease invariant.
            # HONEST LIMIT: this manifest is built by the runner ALREADY on the
            # board, so the entry first bites on the update AFTER the one that
            # delivers it. Landing 1.0.6.22 over the web leaves the old process
            # running until a reboot or `systemctl restart sa02m-telemetry`.
            # Must stay in step with scripts/pack-offline-update.py.
            "sa02m-telemetry",
            # Scenario engine holds /opt/sa02m-rules in memory: an OTA that
            # delivers new rules code must bounce it, or scenarios keep running
            # the stale engine until reboot (1.0.6.37 bench incident class:
            # cloud scenario push silently stripped trigger/end on stale code).
            # Core unit — enabled+started by 06b-rules.sh on every full
            # install, so the restart||start semantics of this list fits (same
            # as sa02m-telemetry). Must stay in step with
            # scripts/pack-offline-update.py.
            "sa02m-rules",
        ],
        # Conditional restarts (never-widen). `systemctl restart` on an INACTIVE
        # unit STARTS it, so opt-in units must never go into restart[]: the
        # Alice family ships disabled by default (scripts/06-alice.sh `app off`)
        # and an OTA must not turn the board's Alice/cloud profile on. All three
        # hold the scenario channel code in memory (sa02m_alice +
        # sa02m_rules.store from /opt/sa02m-rules) — without the restart a
        # deploy of new /opt code leaves them stale (the 1.0.6.37 incident).
        # HONEST LIMIT (same as sa02m-telemetry above): built by the on-board
        # runner, so these entries first bite on the update AFTER the one that
        # delivers this runner. Must stay in step with
        # scripts/pack-offline-update.py.
        "restart_if_active": [
            "sa02m-alice-client",
            "sa02m-alice-config",
            "sa02m-cloud-control",
            "sa02m-home-api",
            # HomeKit bridge: optional module, installed stopped/disabled
            # (scripts/06c-homekit.sh `app off`); it holds /opt/sa02m-homekit
            # and the Alice registry code in memory.
            "sa02m-homekit",
            # Home Connect client: optional module, installed stopped/disabled
            # (scripts/06d-homeconnect.sh `app off`); it holds
            # /opt/sa02m-homeconnect in memory.
            "sa02m-homeconnect",
            # Audio recorder: on every board, installed stopped/disabled
            # (scripts/15-audio.sh `app off`); it holds /opt/sa02m-audio in
            # memory.
            "sa02m-audio",
            # Agent API is off until the panel card enables it (13-agent-api.sh
            # `app off`). Bounce only a running daemon so new /opt code is not
            # left in memory, and never start one the operator left off.
            "sa02m-agent-api",
            # The two health daemons are long-lived bash loops: a replaced
            # script changes nothing until the process restarts (the
            # 1.0.7.36 heal-only watchdog stayed old on an upgraded board,
            # D36-02). Always on (infra units), so restart-if-active is the
            # right rule; restart_if_changed cannot name them, its validator
            # takes /opt-style directory prefixes only. A bounce just resets
            # their failure counters. Must stay in step with
            # scripts/pack-offline-update.py.
            "sa02m-userspace-watchdog",
            "sa02m-failure-monitor",
        ],
        # Change-gated conditional restart: unit -> /opt prefix watched in the
        # apply journal. sa02m-modbus-mqtt owns the RS-485 port lease: restart
        # it only when the bridge code actually changed (a www-only patch must
        # not bounce industrial polling) and only when it is already running —
        # a stopped bridge may be stopped FOR a flasher lease, never start it
        # (the port-lease invariant that keeps it out of restart[] above).
        # Must stay in step with scripts/pack-offline-update.py.
        "restart_if_changed": {
            "sa02m-modbus-mqtt": "/opt/sa02m-modbus-mqtt/",
        },
        "health": {
            "http_url": "http://127.0.0.1:9999/login.html",
            "units_active": ["nginx", "fcgiwrap", "sa02m-devices-api"],
            "version_file": "/var/www/network_config/VERSION",
        },
    },
    "delete": [],
    "migrations": [],
}
(meta / "manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True) + "\n", encoding="utf-8")
(meta / "signature_ok").write_text("0\n", encoding="utf-8")
print("OK github overlay deploy=%d version=%s" % (len(deploy), ver))
PY
    printf '1' >"$stage_dir/meta/github_overlay"
    log "github overlay prepared txn=$txn files via staging"
}

# --- validate + extract (Python module or bootstrap) -------------------------

run_validate_and_extract() {
    local pkg=$1
    local txn=$2
    local stage_dir="$STATEDIR/staging/$txn"
    mkdir -p "$stage_dir/overlay" "$stage_dir/backups" "$stage_dir/meta"

    local allow_unsigned=0
    if [ "$(txn_get source)" = "github" ]; then
        allow_unsigned=1
    fi

    if [ -f "$VALIDATE_PY" ] && [ "$allow_unsigned" != "1" ]; then
        local FILE_VALIDATION_BEFORE_DEPLOY=${EARLY_APPLY_ENTRY:-0}
        PACKAGE="$pkg" STAGING="$stage_dir" \
        INSTALLED="$(read_installed_version)" UPDATER="$UPDATER_VERSION" \
        VALIDATE_PY="$VALIDATE_PY" \
        python3 <<'PY' || die E_SIG "validate_package extract failed"
import json, os, sys
from pathlib import Path

lib = Path(os.environ["VALIDATE_PY"]).resolve().parent
root = lib.parent
sys.path.insert(0, str(root))
sys.path.insert(0, str(lib))
try:
    from lib.validate_package import validate_package
    from lib import PackageError
except ImportError:
    from validate_package import validate_package  # type: ignore
    from __init__ import PackageError  # type: ignore

staging = Path(os.environ["STAGING"])
meta = staging / "meta"
meta.mkdir(parents=True, exist_ok=True)
try:
    result = validate_package(
        Path(os.environ["PACKAGE"]),
        trusted_keys_dir=Path("/etc/sa02m-update/trusted-keys"),
        installed_version=os.environ.get("INSTALLED") or None,
        runner_version=os.environ.get("UPDATER") or None,
        extract_to=staging,
        check_compat=bool(os.environ.get("INSTALLED")),
    )
except PackageError as exc:
    print("%s: %s" % (exc.code, exc.message), file=sys.stderr)
    sys.exit(2)
(meta / "manifest.json").write_text(
    json.dumps(result["manifest"], indent=2, sort_keys=True) + "\n",
    encoding="utf-8",
)
(meta / "signature_ok").write_text("1\n" if result.get("signature_ok") else "0\n", encoding="utf-8")
print("OK version=%s" % result.get("version"))
PY
        return 0
    fi

    # Bootstrap extract (no module, or unsigned GitHub path): trailer + members +
    # payload hash + safe inner tar. File path requires Ed25519 unless allow_unsigned.
    STAGING="$stage_dir" PACKAGE="$pkg" \
    INSTALLED="$(read_installed_version)" UPDATER="$UPDATER_VERSION" \
    ALLOW_UNSIGNED="$allow_unsigned" \
    python3 <<'PY' || die E_TAR "bootstrap extract failed"
import hashlib, json, os, re, sys, tarfile

FOOTER = b"SA02M_UPDATE_END_V1" + b"\0\0"  # 21 bytes (magic 19 + NUL NUL)
FOOTER_LEN = len(FOOTER)
staging = os.environ["STAGING"]
package = os.environ["PACKAGE"]
installed = os.environ.get("INSTALLED") or ""
updater = os.environ.get("UPDATER") or ""
allow_unsigned = os.environ.get("ALLOW_UNSIGNED", "0") == "1"
overlay = os.path.join(staging, "overlay")
meta = os.path.join(staging, "meta")
os.makedirs(overlay, exist_ok=True)
os.makedirs(meta, exist_ok=True)

# One of four copies of the destination allow-list (runner x2, packer, validator);
# the ota-dst-allowlist-parity row keeps them equal - change all four together.
DST_RE = re.compile(
    r"^/(var/www/network_config/|usr/local/(sbin|lib|libexec)/|"
    r"opt/sa02m-[a-z0-9-]+/|opt/mplc4/(mplc_cyntron|mplc_protocol_fast_modbus)\.so$|"
    r"etc/systemd/system/sa02m-|"
    r"etc/nginx/|etc/tmpfiles\.d/|etc/sudoers\.d/|"
    r"etc/default/sa02m-|"
    r"etc/sa02m-update/trusted-keys/|"
    r"usr/local/bin/fix-eth\.sh$|"
    r"usr/local/share/sa02m/(vendor-payloads\.json|nodered\.service)$|"
    r"etc/network/if-pre-up\.d/sa02m-ethernet-mac$|"
    r"etc/systemd/system/mplc4\.service\.d/sa02m-ethernet-identity\.conf$|"
    r"etc/dhcp/dhclient-exit-hooks\.d/eth1-default-route$)"
)
DEL_RE = re.compile(
    r"^/(var/www/network_config|opt/sa02m-[a-z0-9-]+|usr/local/|etc/systemd/system/sa02m-)/"
)
PRESERVE_PREFIXES = (
    "/etc/sa02m_web.env",
    "/etc/network/interfaces.d/",
    "/etc/nginx/.htpasswd",
    "/etc/nginx/sites-enabled/000-sa02m-network_config",
    "/etc/sa02m-device-templates/",
    "/etc/sa02m-cloud/",
    "/var/lib/sa02m-flasher/",
    "/var/lib/sa02m-update/",
    "/etc/sa02m-alice/",
    "/etc/sa02m-alice-client.conf",
    "/etc/sa02m-alice-devices.conf",
    "/var/lib/sa02m-alice/",
    "/etc/sa02m-homekit/",
    "/var/lib/sa02m-homekit/",
    "/etc/sa02m-homeconnect/",
    "/var/lib/sa02m-homeconnect/",
    "/etc/sa02m-audio/",
    "/var/lib/sa02m-audio/",
)

def fail(code, msg):
    print("%s: %s" % (code, msg), file=sys.stderr)
    sys.exit(2)

size = os.path.getsize(package)
if size < 1024 + FOOTER_LEN:
    fail("E_TRAILER", "too small")
with open(package, "rb") as f:
    f.seek(-FOOTER_LEN, 2)
    footer = f.read(FOOTER_LEN)
if footer != FOOTER:
    fail("E_TRAILER", "bad trailer")
tar_size = size - FOOTER_LEN
if tar_size % 512 != 0:
    fail("E_TAR", "tar_size alignment")

required = {"manifest.json", "manifest.sig", "payload.tar.gz", "payload.sha256"}
members = {}
with open(package, "rb") as f:
    blob = f.read(tar_size)
with tarfile.open(fileobj=__import__("io").BytesIO(blob), mode="r:") as tf:
    for m in tf:
        name = m.name.split("/")[-1]
        if name not in required:
            fail("E_TAR", "unexpected member %s" % m.name)
        if m.isfile() is False:
            fail("E_TAR", "non-file member %s" % m.name)
        if m.name in members or name in members:
            fail("E_TAR", "duplicate member")
        ef = tf.extractfile(m)
        if ef is None:
            fail("E_TAR", "unreadable %s" % name)
        data = ef.read()
        members[name] = data
if set(members) != required:
    fail("E_TAR", "members=%s" % sorted(members))

manifest = json.loads(members["manifest.json"].decode("utf-8"))
for k in ("schema_version", "product", "model", "arch", "version",
          "repo_commit", "signing_key_id", "min_updater", "min_version",
          "payload", "deploy"):
    if k not in manifest:
        fail("E_COMPAT", "manifest missing %s" % k)

payload_meta = manifest["payload"]
want_hash = str(payload_meta.get("sha256", "")).lower()
want_size = int(payload_meta.get("size", -1))
got_hash = hashlib.sha256(members["payload.tar.gz"]).hexdigest()
member_hash = members["payload.sha256"].decode("utf-8").split()[0].strip().lower()
if got_hash != want_hash or member_hash != want_hash:
    fail("E_HASH", "payload sha256 mismatch")
if want_size >= 0 and len(members["payload.tar.gz"]) != want_size:
    fail("E_HASH", "payload size mismatch")

# Ed25519 required for file-path apply; GitHub OTA may set allow_unsigned (plan §2.9).
import base64, subprocess
sig_ok = False
if allow_unsigned:
    sig_ok = False
else:
    key_id = str(manifest.get("signing_key_id", ""))
    key_path = "/etc/sa02m-update/trusted-keys/%s.pem" % key_id
    if not os.path.isfile(key_path):
        keys = sorted(
            p for p in (
                os.path.join("/etc/sa02m-update/trusted-keys", n)
                for n in (os.listdir("/etc/sa02m-update/trusted-keys")
                          if os.path.isdir("/etc/sa02m-update/trusted-keys") else [])
                if n.endswith(".pem")
            )
            if os.path.isfile(p)
        )[:8]
        if not keys:
            fail("E_SIG", "no trusted key for signing_key_id=%s" % key_id)
        key_path = keys[0]
    canon = json.dumps(manifest, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    msg = b"SA02M-MANIFEST-V1\0" + canon
    sig_b64 = members["manifest.sig"].decode("utf-8").strip()
    sig_raw = base64.b64decode(sig_b64)
    msg_path = os.path.join(meta, "sigmsg")
    sig_path = os.path.join(meta, "manifest.sig.raw")
    with open(msg_path, "wb") as f:
        f.write(msg)
    with open(sig_path, "wb") as f:
        f.write(sig_raw)
    key_candidates = [key_path]
    if os.path.isdir("/etc/sa02m-update/trusted-keys"):
        for n in sorted(os.listdir("/etc/sa02m-update/trusted-keys")):
            if n.endswith(".pem"):
                kp = os.path.join("/etc/sa02m-update/trusted-keys", n)
                if kp not in key_candidates:
                    key_candidates.append(kp)
            if len(key_candidates) >= 8:
                break
    verified = False
    for kp in key_candidates:
        r = subprocess.run(
            ["openssl", "pkeyutl", "-verify", "-pubin", "-inkey", kp,
             "-rawin", "-in", msg_path, "-sigfile", sig_path],
            capture_output=True,
        )
        if r.returncode == 0:
            verified = True
            break
    if not verified:
        fail("E_SIG", "signature verify failed")
    sig_ok = True

def semver_tuple(s):
    parts = [int(x) for x in str(s).split(".")]
    while len(parts) < 4:
        parts.append(0)
    return tuple(parts[:4])

ver = str(manifest["version"])
min_v = str(manifest["min_version"])
min_u = str(manifest["min_updater"])
if installed:
    if semver_tuple(installed) < semver_tuple(min_v):
        fail("E_COMPAT", "installed %s < min_version %s" % (installed, min_v))
    if semver_tuple(ver) <= semver_tuple(installed):
        fail("E_COMPAT", "target %s not greater than installed %s" % (ver, installed))
if updater and semver_tuple(updater) < semver_tuple(min_u):
    fail("E_COMPAT", "updater %s < min_updater %s" % (updater, min_u))

for item in manifest.get("deploy", []):
    dst = item.get("dst", "")
    if not DST_RE.match(dst):
        fail("E_COMPAT", "dst not allowlisted: %s" % dst)
    for p in PRESERVE_PREFIXES:
        if dst == p or dst.startswith(p if p.endswith("/") else p + "/"):
            fail("E_COMPAT", "dst hits PRESERVE_PATHS: %s" % dst)
    if dst.startswith("/etc/sa02m_") and dst.endswith(".conf"):
        fail("E_COMPAT", "dst hits PRESERVE conf: %s" % dst)

for dpath in manifest.get("delete", []):
    if not DEL_RE.match(dpath):
        fail("E_COMPAT", "delete not allowlisted: %s" % dpath)

# Safe inner extract
raw = members["payload.tar.gz"]
max_un = int(payload_meta.get("uncompressed_size_max", 128 * 1024 * 1024))
import io
unc_total = 0
with tarfile.open(fileobj=io.BytesIO(raw), mode="r:gz") as tf:
    seen = set()
    safe_members = []
    for m in tf.getmembers():
        name = m.name.lstrip("./")
        if not name or name.startswith("/") or ".." in name.split("/"):
            fail("E_TAR_TRAV", name)
        if m.issym() or m.islnk():
            fail("E_TAR_SYMLINK", name)
        if m.isdev() or m.ischr() or m.isblk() or m.isfifo():
            fail("E_TAR_DEVICE", name)
        if name in seen:
            fail("E_TAR", "duplicate %s" % name)
        seen.add(name)
        if name.lower().endswith((".tar", ".tar.gz", ".sa02m", ".tgz")):
            fail("E_TAR_BOMB", "nested archive %s" % name)
        if m.isfile():
            unc_total += max(m.size, 0)
            if unc_total > max_un:
                fail("E_TAR_BOMB", "uncompressed_size_max exceeded")
            if len(raw) > 0 and unc_total > 20 * len(raw):
                fail("E_TAR_BOMB", "ratio > 20")
        m.name = name
        safe_members.append(m)
    kwargs = {}
    if hasattr(tarfile, "data_filter"):
        kwargs["filter"] = "data"
    tf.extractall(overlay, members=safe_members, **kwargs)

# Cap modes
for root, dirs, files in os.walk(overlay):
    for d in dirs:
        os.chmod(os.path.join(root, d), 0o755)
    for fn in files:
        p = os.path.join(root, fn)
        mode = os.stat(p).st_mode & 0o777
        os.chmod(p, mode & 0o755 if (mode & 0o111) else 0o644)

with open(os.path.join(meta, "manifest.json"), "w", encoding="utf-8") as f:
    json.dump(manifest, f, indent=2, sort_keys=True)
    f.write("\n")
with open(os.path.join(meta, "signature_ok"), "w", encoding="utf-8") as f:
    f.write("1\n" if sig_ok else "0\n")
print("OK version=%s sig_ok=%s" % (ver, sig_ok))
PY
}

read_installed_version() {
    if [ -f "$VERSION_FILE" ]; then
        tr -d '\r' <"$VERSION_FILE" | grep -E '^[0-9]+(\.[0-9]+){1,3}$' | head -1 || true
    fi
}

manifest_path() {
    local txn=$1
    printf '%s\n' "$STATEDIR/staging/$txn/meta/manifest.json"
}

# --- backup / apply / rollback -----------------------------------------------

build_rollback_archive() {
    local txn=$1
    local mf list archive
    mf=$(manifest_path "$txn")
    [ -f "$mf" ] || die E_INTERNAL "manifest missing for backup"
    list="$STATEDIR/staging/$txn/rollback.list"
    archive="$STATEDIR/rollback/pre-update-${txn}.tar.gz"
    python3 - "$mf" "$list" <<'PY'
import json, os, sys
mf, list_path = sys.argv[1], sys.argv[2]
manifest = json.load(open(mf, encoding="utf-8"))
paths = []
for item in manifest.get("deploy", []):
    dst = item.get("dst")
    if dst and os.path.lexists(dst) and not os.path.islink(dst) and os.path.isfile(dst):
        paths.append(dst)
with open(list_path, "w", encoding="utf-8") as f:
    for p in paths:
        f.write(p + "\n")
PY
    if [ ! -s "$list" ]; then
        python3 -c 'import tarfile,sys; tarfile.open(sys.argv[1],"w:gz").close()' "$archive"
    else
        # Create archive of absolute paths; restore never uses tar -C /.
        tar -czf "$archive" --verbatim-files-from -T "$list" || die E_APPLY "rollback archive failed"
    fi
    chmod 0600 "$archive"
    # Durable BEFORE the caller records stage=applying: on the board's ext4
    # (commit=600 + journal_data_writeback) an archive never fdatasync'ed can
    # be empty or partial after the very power loss the archive fallback
    # exists for — the R4-1 reasoning G6 applies to the journal's backups.
    # Checked, no bare-`sync` fallback (it cannot report an error); a failure
    # stops the update here, before any file is touched. Gate:
    # update-recover-rollback (j).
    sync -d -- "$archive" || die E_APPLY "rollback archive not durable (fdatasync failed)"
    sync -- "$STATEDIR/rollback" || die E_APPLY "rollback archive not durable (directory fsync failed)"
    # FIFO retention: keep max 2
    ls -1t "$STATEDIR/rollback"/pre-update-*.tar.gz 2>/dev/null | tail -n +3 | while read -r old; do
        rm -f "$old"
    done
    txn_patch "rollback_archive=$archive"
    log "rollback archive: $archive"
}

# journal_append TXN KEY=VALUE... — one JSON object per line, keys in
# argument order, values escaped so that json.loads returns the original
# string: `\`, `"`, and every [[:cntrl:]] character — the C0 set as
# json.dumps(ensure_ascii=False) writes it; DEL and, under a UTF-8 locale,
# the C1 set as `\u00XX`, which python would leave raw (parse-equal, not
# byte-equal, for those). Readers: rollback_from_journal and
# _journal_has_dst_prefix (json.loads per line). Built in bash and made
# durable with fdatasync BEFORE the caller renames the file the line
# describes (1.0.6.54): the python3 one-liner it replaces cost one
# interpreter start per changed file, raised on a dst carrying a `"` (the
# caller interpolated it raw — under cmd_apply's `if !` the line then went
# silently missing), and never synced the journal — a power cut could lose
# the last lines and leave those files NEW after a rollback.
journal_append() {
    local txn=$1
    shift
    local j="$STATEDIR/staging/$txn/journal.jsonl"
    local kv k v line="" sep="" esc c i
    for kv in "$@"; do
        k=${kv%%=*}
        v=${kv#*=}
        v=${v//\\/\\\\}
        v=${v//\"/\\\"}
        if [[ $v == *[[:cntrl:]]* ]]; then
            esc=""
            for ((i = 0; i < ${#v}; i++)); do
                c=${v:i:1}
                case $c in
                    $'\n') c='\n' ;;
                    $'\r') c='\r' ;;
                    $'\t') c='\t' ;;
                    $'\b') c='\b' ;;
                    $'\f') c='\f' ;;
                    [[:cntrl:]]) printf -v c '\\u%04x' "'$c" ;;
                esac
                esc+=$c
            done
            v=$esc
        fi
        line+="$sep\"$k\": \"$v\""
        sep=", "
    done
    # Returns 1 when the line cannot be written OR made durable; every caller
    # checks it and fails its step BEFORE the rename/delete the line describes
    # (G6 — round 4: both were unchecked, so a full disk renamed files the
    # journal never recorded; gate: update-deploy-skip 11b/11c/11d/12b). No
    # bare-`sync` fallback here: it cannot report an error, and every board's
    # coreutils (8.32 / 9.4) has the operand form.
    printf '{%s}\n' "$line" >>"$j" || return 1
    sync -d -- "$j" || return 1
}

atomic_install_file() {
    local src=$1 dst=$2 mode=$3 owner=$4
    local dstdir tmp
    dstdir=$(dirname "$dst")
    mkdir -p "$dstdir"
    tmp="${dst}.tmp.$$"
    # Every caller runs this under `if ! atomic_install_file …`, which suspends
    # set -e for the whole body, so every step below returns explicitly on
    # failure — otherwise the file is counted done (until 1.0.6.54 a
    # disk-full/EACCES/bad-mode install was swallowed and the update committed
    # over a mixed tree; gate: update-deploy-skip 9a/9b, 13a/13b). The caller
    # logs the dst.
    # install copies mode/owner when possible
    if [ -n "$owner" ]; then
        install -m "$mode" -o "${owner%:*}" -g "${owner#*:}" "$src" "$tmp" 2>/dev/null \
            || install -m "$mode" "$src" "$tmp" || { rm -f "$tmp"; return 1; }
    else
        install -m "$mode" "$src" "$tmp" || { rm -f "$tmp"; return 1; }
    fi
    # fdatasync(tmp) BEFORE the rename, fsync(dir) after it, through coreutils
    # `sync -d FILE` / `sync DIR` (>= 8.24; every board runs 8.32 or 9.4) —
    # each checked, with no bare-`sync` fallback: sync(2) cannot report an
    # error, so a failed fdatasync used to lead to the rename anyway (round 5;
    # gate: update-deploy-skip 13a/13b). A failed dir fsync comes after the
    # rename: the journal line already names the file, so the E_APPLY
    # rollback restores it. Until 1.0.6.54 both were python3 one-liners.
    sync -d -- "$tmp" || { rm -f "$tmp"; return 1; }
    mv -f "$tmp" "$dst" || { rm -f "$tmp"; return 1; }
    sync -- "$dstdir" || return 1
}

# Deploy-skip predicate: returns 0 (unchanged) ONLY when $dst already matches the
# manifest on ALL THREE axes — content, mode, and owner. Any mismatch, or any doubt
# (stat/cmp failure, unparseable mode), returns 1 (changed) so the caller deploys:
# fail-safe to deploying, never to a silently stale file. Caller ensures $dst exists
# (a missing dst is the create path, never a skip). Replaces the cp -a + install +
# 2x fsync + journal spawn a re-install of an identical file would otherwise cost.
is_unchanged() {
    local src=$1 dst=$2 mode=$3 owner=$4
    # Content — byte-identical (cmp is coreutils; present on device and in sandbox).
    cmp -s "$src" "$dst" || return 1
    # Mode — the manifest carries 4-digit "0755"/"0644"; stat '%a' returns "755"/
    # "644" (no leading zero). Validate both as pure octal, then compare numerically
    # so 0644 == 644 — a naive string == would treat every file as changed (skip
    # nothing). A right-content wrong-mode file (0644-vs-0755) mismatches here and is
    # re-deployed with the mode corrected.
    local live_mode
    live_mode=$(stat -c '%a' "$dst" 2>/dev/null) || return 1
    case "$live_mode" in ''|*[!0-7]*) return 1 ;; esac
    case "$mode"      in ''|*[!0-7]*) return 1 ;; esac
    [ "$((8#$live_mode))" -eq "$((8#$mode))" ] || return 1
    # Owner — only when the manifest owner is populated (matches the runner's own
    # owner-optional install fallback in atomic_install_file). Empty owner ⇒
    # content+mode only.
    if [ -n "$owner" ]; then
        local live_owner
        live_owner=$(stat -c '%U:%G' "$dst" 2>/dev/null) || return 1
        [ "$live_owner" = "$owner" ] || return 1
    fi
    return 0
}

# B1 deploy-gap: remove legacy sudoers + extension-less OTA helper twins after
# the manifest files land. Allow-list only — never glob /etc/sudoers.d/*.
cleanup_b1_deploy_artifacts() {
    local _name _path _p
    for _name in www-data sa02m-www.fragment; do
        _path="/etc/sudoers.d/$_name"
        if [ -f "$_path" ]; then
            rm -f "$_path" && log "cleanup: removed obsolete sudoers $_path"
        fi
    done
    # sa02m-stacks-policy: the pre-1.0.7.5 map_dst stripped the .sh and landed
    # the lib under sbin, beside the real /usr/local/lib/sa02m-stacks-policy.sh.
    for _p in /usr/local/sbin/sa02m-iface-conf-write /usr/local/sbin/sa02m-usb-power \
              /usr/local/sbin/sa02m-gateway-config-apply /usr/local/sbin/sa02m-mqtt-config-apply \
              /usr/local/sbin/sa02m-conf-rm /usr/local/sbin/sa02m-mplc-project-deploy \
              /usr/local/sbin/sa02m-stacks-policy; do
        if [ -f "$_p" ] && [ ! -L "$_p" ]; then
            rm -f "$_p" && log "cleanup: removed extension-less B1 helper twin $_p"
        fi
    done
    # The GitHub OTA of releases before 1.0.7.5 landed sa02m-* sudoers at the
    # source-tree mode 0644; visudo -c then fails and the grant is dead. Every
    # REGULAR $SA02M_SUDOERS_DIR/sa02m-* goes to 0440 root:root — allow-listed
    # by PREFIX, not the name list this replaces (a list cannot know the drop-in
    # a later module adds); symlinks skipped, each repair logged — and logged
    # as one only when the file reads back 440 root:root (a chown that did not
    # take is a WARN). Same rule as the installer's sa02m_normalise_sudoers_modes
    # (scripts/lib.sh); gate: sudoers-pin-contract 8c, 8d.
    local sudoers_dir=${SA02M_SUDOERS_DIR:-/etc/sudoers.d} _was _now _fail
    sudoers_dir=${sudoers_dir%/}
    for _path in "$sudoers_dir"/sa02m-*; do
        if [ ! -f "$_path" ] || [ -L "$_path" ]; then
            continue
        fi
        _was=$(stat -c '%a %U:%G' "$_path" 2>/dev/null) || continue
        if [ "$_was" = "440 root:root" ]; then
            continue
        fi
        chown root:root "$_path" 2>/dev/null || true
        _now="" _fail="chmod 0440 failed"
        if chmod 0440 "$_path" 2>/dev/null; then
            _now=$(stat -c '%a %U:%G' "$_path" 2>/dev/null) || _now=""
            _fail="read-back (stat) failed"
        fi
        if [ "$_now" = "440 root:root" ]; then
            log "cleanup: sudoers $(basename "$_path") $_was -> 0440 root:root"
        elif [ -n "$_now" ]; then
            log "WARN: cleanup: sudoers $(basename "$_path") $_was -> $_now, not 0440 root:root"
        else
            log "WARN: cleanup: sudoers $(basename "$_path") $_was -> not verified: $_fail"
        fi
    done
    if command -v visudo >/dev/null 2>&1; then
        visudo -c >/dev/null 2>&1 || log "WARN: visudo -c after B1 cleanup"
    fi
}

# /etc/sudoers.d/time-sync — `www-data ALL=(ALL) NOPASSWD: /bin/date, /sbin/hwclock`,
# laid by the very first installer on every board imaged from it, in no committed
# file, so no wholesale sudoers install ever replaced it; it re-opens the clock
# escalation sa02m-www closes (audit A8-01). Same rule as the installer's
# sa02m_remove_legacy_clock_sudoers (scripts/lib.sh): by NAME, only when the file
# is regular and every non-comment line is a www-data grant of date / hwclock /
# timedatectl, and only once sa02m-www names the clock helper and the helper is
# executable (this runs after the deploy, so a package carrying both has landed
# them); otherwise it is left and named in a WARN. Gate: sudoers-pin-contract.
remove_legacy_clock_sudoers() {
    local _dir=${SA02M_SUDOERS_DIR:-/etc/sudoers.d} _f _line _rest _c _n=0 _ok=1
    local _helper=${SA02M_CLOCK_HELPER:-/usr/local/sbin/sa02m-clock-set.sh}
    local -a _cmds
    _dir=${_dir%/}
    _f="$_dir/time-sync"
    [ -e "$_f" ] || [ -L "$_f" ] || return 0
    if [ -L "$_f" ] || [ ! -f "$_f" ]; then
        log "WARN: legacy sudoers $_f is not a regular file — left in place"
        return 0
    fi
    while IFS= read -r _line || [ -n "$_line" ]; do
        _line=${_line%$'\r'}
        _line=${_line#"${_line%%[![:space:]]*}"}
        _line=${_line%"${_line##*[![:space:]]}"}
        case "$_line" in ''|'#'*) continue ;; esac
        _n=$((_n + 1))
        if [[ "$_line" =~ ^www-data[[:space:]]+ALL=\(ALL(:ALL)?\)[[:space:]]+(NOPASSWD:[[:space:]]*)?(.+)$ ]]; then
            _rest=${BASH_REMATCH[3]}
        else
            _ok=0; break
        fi
        IFS=',' read -r -a _cmds <<< "$_rest"
        for _c in "${_cmds[@]}"; do
            _c=${_c#"${_c%%[![:space:]]*}"}
            _c=${_c%"${_c##*[![:space:]]}"}
            [[ "$_c" =~ ^/[A-Za-z0-9._/-]*/(date|hwclock|timedatectl)$ ]] || { _ok=0; break; }
        done
        [ "$_ok" = 1 ] || break
    done < "$_f"
    if [ "$_ok" != 1 ] || [ "$_n" -lt 1 ]; then
        log "WARN: legacy sudoers $_f carries more than a date/hwclock/timedatectl grant — left in place, remove it by hand"
        return 0
    fi
    if ! grep -qF 'sa02m-clock-set.sh' "$_dir/sa02m-www" 2>/dev/null || [ ! -x "$_helper" ]; then
        log "WARN: legacy sudoers $_f not removed: its replacement (sa02m-www naming sa02m-clock-set.sh) is not in place yet"
        return 0
    fi
    rm -f -- "$_f" \
        && log "cleanup: removed legacy sudoers $_f (date/hwclock grant, audit A8-01)" \
        || log "WARN: could not remove legacy sudoers $_f"
}

# The deploy loop. One python3 start for the whole manifest: it writes the deploy
# list as NUL-separated fields (src, dst, mode, owner per item) into staging and
# prints the count; the loop reads them with `read -d ''`. Until 1.0.6.54 every
# item paid FOUR interpreter starts to read its four fields (plus three per
# changed file in journal_append/atomic_install_file) — 2,134 starts for a
# 505-item tree, 33 minutes on the Cortex-A7 (bench 1.135, 2026-09-23; CHANGELOG
# 1.0.6.54).
# Gate: update-deploy-skip case 8 (a python3 PATH shim counts the starts).
apply_deploy_items() {
    local txn=$1
    local mf overlay items total done
    mf=$(manifest_path "$txn")
    overlay="$STATEDIR/staging/$txn/overlay"
    items="$STATEDIR/staging/$txn/deploy.items"
    # The board's install profile (docs/contracts/install-profile.md): an item
    # whose dst is an exact pattern of meta/profile.exclude, or lies under a
    # `/`-terminated one, is never written to deploy.items — so it is never
    # installed, journalled or counted (files_done == files_total holds on the
    # kept count) — and its dst goes to deploy.excluded for the log below. No
    # exclude file (no profile) ⇒ byte-identical to before. Same python start.
    local excl_pats="$STATEDIR/staging/$txn/meta/profile.exclude"
    local excluded="$STATEDIR/staging/$txn/deploy.excluded"
    total=$(python3 - "$mf" "$items" "$excl_pats" "$excluded" <<'PY'
import json, os, sys
mf, out, excl_pats, excluded = sys.argv[1:5]
deploy = json.load(open(mf, encoding="utf-8")).get("deploy", [])
pats = []
if os.path.isfile(excl_pats):
    pats = [l.rstrip("\n") for l in open(excl_pats, encoding="utf-8") if l.strip()]
if os.path.exists(excluded):
    os.remove(excluded)
def is_excluded(dst):
    for p in pats:
        if (p.endswith("/") and dst.startswith(p)) or dst == p:
            return True
    return False
kept = 0
skipped = []
with open(out, "wb") as f:
    for it in deploy:
        fields = []
        for k in ("src", "dst", "mode", "owner"):
            s = str(it.get(k, "0644" if k == "mode" else ""))
            # NUL is the field separator: one inside a value would shift every
            # field after it (the last item landing with a garbage dst/mode).
            # Unreachable from a real path or a signed manifest — refused
            # anyway: the exit fails the capture below (gate: case 10).
            if "\0" in s:
                sys.exit("deploy.items: NUL inside manifest field %r of item %r" % (k, it.get("dst")))
            fields.append(s)
        if pats and is_excluded(fields[1]):
            skipped.append(fields[1])
            continue
        for s in fields:
            f.write(s.encode("utf-8") + b"\0")
        kept += 1
if skipped:
    with open(excluded, "w", encoding="utf-8") as g:
        g.write("".join(d + "\n" for d in skipped))
print(kept)
PY
) || {
        # Checked EXPLICITLY: cmd_apply calls this function under `if !`, which
        # suspends errexit for its whole body, so a failed capture would
        # otherwise leave total="" and "deploy" a truncated or empty list with
        # status 0 (review 1.0.6.54 round 2, F-A; gates: cases 10, 10b).
        log "ERROR: deploy list: manifest emit failed ($mf)"
        APPLY_FAIL_REASON="deploy list: manifest emit failed"
        return 1
    }
    case "$total" in
        ''|*[!0-9]*)
            log "ERROR: deploy list: bad item count '$total'"
            APPLY_FAIL_REASON="deploy list: bad item count"
            return 1
            ;;
    esac
    if [ -s "$excluded" ]; then
        local xdst xn=0
        while IFS= read -r xdst; do
            log "apply: profile skip $xdst"
            xn=$((xn + 1))
        done <"$excluded"
        log "apply: install profile excluded $xn item(s) (/etc/sa02m_install_profile.conf)"
    fi
    txn_patch "files_total=$total" "files_done=0" "progress_pct=0"
    done=0
    # Progress cadence: a txn_patch is a JSON rewrite + two fsyncs + one python3
    # start, so it runs at most every $every seconds (never per item) — the
    # every-10-items cadence (1.0.6.8) left the bar frozen ~40 s between moves
    # on a 505-item tree; time-based, it moves on every panel poll whatever
    # the item rate. The final files_done == files_total patch is issued ONCE,
    # after the loop. Harnesses set SA02M_UPDATE_PROGRESS_S=0 to patch per item.
    local sudoers_dir=${SA02M_SUDOERS_DIR:-/etc/sudoers.d}
    sudoers_dir=${sudoers_dir%/}
    local last_patch=$SECONDS every=${SA02M_UPDATE_PROGRESS_S:-3}
    case "$every" in ''|*[!0-9]*) every=3 ;; esac

    local src_rel dst mode owner src_abs bak pct home_masked home_mask_path home_mask_target
    while IFS= read -r -d '' src_rel && IFS= read -r -d '' dst \
          && IFS= read -r -d '' mode && IFS= read -r -d '' owner; do
        src_abs="$overlay/$src_rel"
        if [ ! -f "$src_abs" ]; then
            log "ERROR: missing staged src: $src_rel"
            APPLY_FAIL_REASON="missing staged src: $src_rel"
            return 1
        fi
        bak=""
        home_masked=0
        if [ "$dst" = /etc/systemd/system/sa02m-home-api.service ]; then
            # Preserve operator policy before backup/journal/install. A mask
            # cannot be copied and fdatasync'd as a normal file; a new /etc
            # fragment would also shadow a runtime /run mask. Other targets
            # keep the existing deploy policy. Processed skips still count,
            # exactly like the unchanged-file branch below.
            for home_mask_path in "$dst" /run/systemd/system/sa02m-home-api.service; do
                if [ -L "$home_mask_path" ]; then
                    home_mask_target=$(readlink "$home_mask_path") || {
                        APPLY_FAIL_REASON="cannot inspect Home API mask: $home_mask_path"
                        log "ERROR: $APPLY_FAIL_REASON"
                        return 1
                    }
                    [ "$home_mask_target" != /dev/null ] || home_masked=1
                fi
            done
        fi
        if [ "$home_masked" -eq 1 ]; then
            log "apply: preserve masked Home API unit $dst"
        elif [ -e "$dst" ] && is_unchanged "$src_abs" "$dst" "$mode" "$owner"; then
            # Already installed identically (content + mode + owner) — skip the
            # backup, the journal line, AND the install entirely. Suppressing all
            # three together keeps content ⇄ backup ⇄ journal consistent, so a later
            # rollback never tries to restore a backup that was never taken. Still
            # counted as done below so files_done reaches files_total (the recover-
            # verify invariant); the log line keeps an all-skipped run visible.
            log "apply: skip unchanged $dst"
        else
            # A sudoers drop-in is validated on the STAGED bytes before anything
            # else: one syntax error there breaks sudo globally — every root CGI
            # helper and the update launcher itself — and the panel could no
            # longer update its way out. Refusal = E_APPLY (the rollback keeps
            # the live grant). No visudo on the board: WARN and proceed, as the
            # installer and the legacy launcher do (audit 2026-09-24 M2; gate:
            # update-deploy-skip 16a/16b).
            case "$dst" in
                "$sudoers_dir"/*)
                    if command -v visudo >/dev/null 2>&1; then
                        local vout
                        if ! vout=$(visudo -cf "$src_abs" 2>&1); then
                            log "ERROR: sudoers validation failed: $dst — ${vout//$'\n'/ }"
                            APPLY_FAIL_REASON="sudoers validation failed: $dst"
                            return 1
                        fi
                    else
                        log "WARN: visudo not found - $dst installed unvalidated"
                    fi
                    ;;
            esac
            # Backup, then journal line, then rename — each checked, because
            # errexit is off in here (cmd_apply's `if !`): a backup that failed
            # would be journalled as existing (rollback then keeps the NEW
            # file), a journal line that failed would leave the file renamed
            # with no record (G6; gate: update-deploy-skip 11a-11c).
            if [ -e "$dst" ]; then
                # The backup is named by the dst's sha256 — checked: an empty
                # name made the backups/ DIRECTORY the "backup" (gate: 11f).
                bak=$(printf '%s' "$dst" | sha256sum) || bak=""
                bak=${bak%% *}
                [ "${#bak}" -eq 64 ] && bak="$STATEDIR/staging/$txn/backups/$bak" || bak=""
                # The copy is fdatasync'd BEFORE the journal line that names
                # it: the root fs is commit=600 + journal_data_writeback, so
                # the journal's own fdatasync commits the copy's inode but not
                # its data, and after a power cut the rollback restored a
                # 0-byte file over the live one (review 1.0.6.54 R4-1; gate:
                # update-deploy-skip 6, 11g). A copy that is not durable is a
                # failed backup.
                if [ -z "$bak" ] || ! { mkdir -p "$(dirname "$bak")" && cp -a "$dst" "$bak" && sync -d -- "$bak"; }; then
                    log "ERROR: backup failed: $dst"
                    APPLY_FAIL_REASON="backup failed: $dst"
                    return 1
                fi
                if ! journal_append "$txn" "op=replace" "dst=$dst" "backup=$bak" "mode=$mode" "owner=$owner"; then
                    log "ERROR: journal write failed: $dst"
                    APPLY_FAIL_REASON="journal write failed: $dst"
                    return 1
                fi
            elif ! journal_append "$txn" "op=create" "dst=$dst" "mode=$mode" "owner=$owner"; then
                log "ERROR: journal write failed: $dst"
                APPLY_FAIL_REASON="journal write failed: $dst"
                return 1
            fi
            if ! atomic_install_file "$src_abs" "$dst" "$mode" "$owner"; then
                log "ERROR: atomic install failed: $dst"
                APPLY_FAIL_REASON="atomic install failed: $dst"
                return 1
            fi
        fi
        done=$((done + 1))
        if [ "$done" -lt "$total" ] && [ $((SECONDS - last_patch)) -ge "$every" ]; then
            pct=$((done * 100 / total))
            txn_patch "files_done=$done" "progress_pct=$pct"
            log "apply: files $done/$total (${pct}%)"
            last_patch=$SECONDS
        fi
    done <"$items"
    # Every early failure above returns 1, so a short count here can only be a
    # read of the list that ended early (EIO / EMFILE / the file gone) — the
    # loop cannot tell that from the end of the list (review R3-2; gate 10c).
    if [ "$done" -ne "$total" ]; then
        log "ERROR: deploy list: read $done of $total items"
        APPLY_FAIL_REASON="deploy list: read $done of $total items"
        return 1
    fi
    txn_patch "files_done=$done" "progress_pct=100"
    log "apply: files $done/$total (100%)"
    return 0
}

# Stamp "which release installed this runner" when THIS transaction deployed
# the runner binary (the UPDATER_VERSION block at the top names the homes).
# Goes THROUGH THE JOURNAL — a replace/create record with the old stamp backed
# up — so rollback_from_journal (E_APPLY, E_HEALTH, recover after power loss)
# restores the pre-update stamp together with the pre-update binary and a
# board never reports a runner it rolled back from. A manifest that does not
# deploy $RUNNER_BIN_DST (a www-only pack) leaves the stamp alone: that is the
# case the stamp exists for. Soft on an unusable manifest version (no write,
# one log line, apply continues — the stale stamp is at worst one release old
# and the next runner deploy corrects it); hard on a failed write (caller rolls
# back — the state dir is the transaction's own home, so it must be writable).
# Called from cmd_apply, NOT from inside apply_deploy_items: the dev harnesses
# extract that function as a single slice and must keep running it unchanged.
stamp_runner_version_after_deploy() {
    local txn=$1
    local mf ver n src bak
    mf=$(manifest_path "$txn")
    # The two reads stay soft (a stale stamp is at worst one release old) but
    # say so: errexit is off here (cmd_apply's `if !`), so a failed read used
    # to look exactly like "manifest does not deploy the runner" (gate: 11e).
    n=$(python3 -c 'import json,sys
m=json.load(open(sys.argv[1],encoding="utf-8"))
print(sum(1 for it in m.get("deploy",[]) if it.get("dst")==sys.argv[2]))' "$mf" "$RUNNER_BIN_DST") || {
        log "WARN: runner stamp: manifest read failed (deploy list) - stamp unchanged"
        return 0
    }
    if [ "${n:-0}" -eq 0 ]; then
        log "runner stamp: manifest does not deploy $RUNNER_BIN_DST - stamp unchanged"
        return 0
    fi
    ver=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8")).get("version",""))' "$mf") || {
        log "WARN: runner stamp: manifest read failed (version) - stamp unchanged"
        return 0
    }
    if ! [[ "$ver" =~ ^[0-9]+(\.[0-9]+){1,3}$ ]]; then
        log "WARN: runner stamp: manifest version '$ver' unusable - stamp unchanged"
        return 0
    fi
    src="$STATEDIR/staging/$txn/runner.version.new"
    if ! printf '%s\n' "$ver" >"$src"; then
        log "ERROR: runner stamp: cannot write $src"
        return 1
    fi
    # Backup (fdatasync'd, as in the deploy loop) and journal record checked
    # before the install (G6; gates: 11d, 11h).
    if [ -e "$RUNNER_VERSION_FILE" ]; then
        bak=$(printf '%s' "$RUNNER_VERSION_FILE" | sha256sum) || bak=""
        bak=${bak%% *}
        [ "${#bak}" -eq 64 ] && bak="$STATEDIR/staging/$txn/backups/$bak" || bak=""
        if [ -z "$bak" ] || ! { mkdir -p "$(dirname "$bak")" && cp -a "$RUNNER_VERSION_FILE" "$bak" && sync -d -- "$bak"; }; then
            rm -f "$src"
            log "ERROR: runner stamp: backup failed: $RUNNER_VERSION_FILE"
            return 1
        fi
        if ! journal_append "$txn" "op=replace" "dst=$RUNNER_VERSION_FILE" "backup=$bak" "mode=0644" "owner=root:root"; then
            rm -f "$src"
            log "ERROR: runner stamp: journal write failed: $RUNNER_VERSION_FILE"
            return 1
        fi
    elif ! journal_append "$txn" "op=create" "dst=$RUNNER_VERSION_FILE" "mode=0644" "owner=root:root"; then
        rm -f "$src"
        log "ERROR: runner stamp: journal write failed: $RUNNER_VERSION_FILE"
        return 1
    fi
    if ! atomic_install_file "$src" "$RUNNER_VERSION_FILE" 0644 root:root; then
        rm -f "$src"
        log "ERROR: runner stamp: install of $RUNNER_VERSION_FILE failed"
        return 1
    fi
    rm -f "$src"
    log "runner stamp: $RUNNER_VERSION_FILE = $ver (manifest deployed $RUNNER_BIN_DST)"
    return 0
}

# Called under cmd_apply's `if !` (errexit off): every step is checked. The
# list is captured, then iterated — a `done < <(python3 …)` never reports a
# failed read, so the list was just empty and the step "succeeded" (round 4;
# gate: update-deploy-skip 12a-12d).
apply_deletes() {
    local txn=$1
    local mf dpath bak list
    mf=$(manifest_path "$txn")
    list=$(python3 -c 'import json,sys
for p in json.load(open(sys.argv[1],encoding="utf-8")).get("delete",[]):
    print(p)
' "$mf") || {
        log "ERROR: delete list: manifest read failed ($mf)"
        APPLY_FAIL_REASON="delete list: manifest read failed"
        return 1
    }
    while IFS= read -r dpath; do
        [ -n "$dpath" ] || continue
        if [ -e "$dpath" ]; then
            bak=$(printf '%s' "$dpath" | sha256sum) || bak=""
            bak=${bak%% *}
            [ "${#bak}" -eq 64 ] && bak="$STATEDIR/staging/$txn/backups/del-$bak" || bak=""
            if [ -f "$dpath" ]; then
                # fdatasync'd before its journal line, as in the deploy loop
                # (gate: 12e).
                if [ -z "$bak" ] || ! { mkdir -p "$(dirname "$bak")" && cp -a "$dpath" "$bak" && sync -d -- "$bak"; }; then
                    log "ERROR: backup failed: $dpath"
                    APPLY_FAIL_REASON="backup failed: $dpath"
                    return 1
                fi
                if ! journal_append "$txn" "op=delete" "dst=$dpath" "backup=$bak"; then
                    log "ERROR: journal write failed: $dpath"
                    APPLY_FAIL_REASON="journal write failed: $dpath"
                    return 1
                fi
                if ! rm -f "$dpath"; then
                    log "ERROR: delete failed: $dpath"
                    APPLY_FAIL_REASON="delete failed: $dpath"
                    return 1
                fi
            else
                log "ERROR: delete target not a regular file: $dpath"
                APPLY_FAIL_REASON="delete target not a regular file: $dpath"
                return 1
            fi
        fi
    done <<< "$list"
    return 0
}

run_migrations() {
    local txn=$1
    local mf
    mf=$(manifest_path "$txn")
    local count
    # A failed read stays soft — count ≠ "0", so the migrate step below runs
    # and reads the manifest itself — but is logged (round 4).
    count=$(python3 -c 'import json,sys; print(len(json.load(open(sys.argv[1],encoding="utf-8")).get("migrations",[])))' "$mf") \
        || log "WARN: migrations: manifest read failed (migrations count) - running the migrate step anyway"
    if [ "$count" = "0" ]; then
        return 0
    fi
    # Hash-checked migrations require the Python helper for script materialization.
    if [ ! -f "$VALIDATE_PY" ]; then
        log "ERROR [E_CMD]: migrations present but validate_package.py missing"
        return 1
    fi
    if ! python3 "$VALIDATE_PY" migrate --staging "$STATEDIR/staging/$txn"; then
        log "ERROR [E_APPLY]: migration failed"
        return 1
    fi
    return 0
}

# rollback_from_journal TXN [CODE] [MESSAGE] — CODE/MESSAGE land in the
# transaction (default E_APPLY, the pre-1.0.6.52 blanket); the health gate
# passes E_HEALTH + its reason, recover passes E_POWER + the stage.
#
# The journal replay (round 6 — review R3-1 / audit M1). It used to json.loads
# and copy2 with no per-record guard, in reverse order: a torn last line (a
# write cut by ENOSPC or power) or a NUL tail killed it before ANY restore, and
# under errexit the runner died at rolling_back — every recover replayed the
# same crash, the board never converged. Now:
#   - an unparseable LAST line is skipped and logged: a file is renamed only
#     after its line was written AND synced (journal_append → atomic_install_
#     file), so a torn trailing line never describes a renamed file; an
#     unparseable line anywhere else is a failure (it may describe one);
#   - each record is restored on its own; a failure is logged and the rest go on;
#   - a restore is tmp in the same dir → owner/mode from the backup → fsync →
#     rename → dir fsync, never a truncate-then-fill of the live path;
#   - any failure ends in stage=error «rollback incomplete (…)» with the
#     caller's code, never rolled_back over a partly restored tree.
# With no journal (staging lost), the ARCHIVE FALLBACK restores the
# pre-update archive under the same rules: each member atomically through
# atomic_install_file, and only from an archive tar read to the end (an
# unreadable archive restores nothing); a failed member / an unreadable
# archive / no archive at all each end in «rollback incomplete (…)».
# Gates: update-deploy-skip 15a-15e, update-recover-boot R10,
# update-recover-rollback (c)-(j).
rollback_from_journal() {
    local txn=$1 code=${2:-E_APPLY} message=${3:-}
    local j="$STATEDIR/staging/$txn/journal.jsonl"
    local incomplete="" replay_out="" replay_rc=0 line
    ROLLBACK_OUTCOME=""
    log "rollback from journal txn=$txn (${code}${message:+: $message})"
    txn_patch "stage=rolling_back" "result=pending"
    if [ -f "$j" ]; then
        replay_out=$(python3 - "$j" <<'PY'
import json, os, shutil, sys
path = sys.argv[1]
with open(path, "rb") as f:
    raw = f.read()
lines = [ln for ln in raw.split(b"\n") if ln.strip(b" \t\r\x00")]
failed = 0
last = len(lines) - 1
for idx in range(last, -1, -1):
    ln = lines[idx]
    try:
        rec = json.loads(ln.decode("utf-8"))
        if not isinstance(rec, dict):
            raise ValueError("not an object")
    except Exception:
        if idx == last:
            print("SKIP unparseable last journal line (a torn write; its file was never renamed): %r" % ln[:80])
        else:
            failed += 1
            print("FAIL unparseable journal line %d of %d: %r" % (idx + 1, len(lines), ln[:80]))
        continue
    op, dst, bak = rec.get("op"), rec.get("dst"), rec.get("backup")
    try:
        if op in ("replace", "delete"):
            if not dst or not bak:
                raise ValueError("record without dst/backup")
            if not os.path.isfile(bak):
                raise FileNotFoundError("backup missing: %s" % bak)
            d = os.path.dirname(dst) or "."
            os.makedirs(d, exist_ok=True)
            tmp = "%s.rb.%d" % (dst, os.getpid())
            try:
                shutil.copy2(bak, tmp)
                st = os.stat(bak)
                # The board is Linux and root. The guards below (and the RDWR
                # open for the fsync) exist for the dev harnesses only: a
                # non-root sandbox cannot chown, and update-recover-boot also
                # runs this replay under Windows CPython, which has no os.chown,
                # cannot open a directory, and refuses fsync on a read-only fd.
                if hasattr(os, "chown"):
                    try:
                        os.chown(tmp, st.st_uid, st.st_gid)
                    except PermissionError:
                        pass
                fd = os.open(tmp, os.O_RDWR)   # RDWR: Windows fsync refuses a read-only fd
                try:
                    os.fsync(fd)
                finally:
                    os.close(fd)
                os.replace(tmp, dst)
            except BaseException:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                raise
            if os.name != "nt":
                dfd = os.open(d, os.O_RDONLY)
                try:
                    os.fsync(dfd)
                finally:
                    os.close(dfd)
        elif op == "create":
            if dst and os.path.isfile(dst) and not os.path.islink(dst):
                os.remove(dst)
        else:
            raise ValueError("unknown op %r" % (op,))
    except Exception as e:
        failed += 1
        print("FAIL %s %s: %s" % (op, dst, e))
print("SUMMARY %d record(s) not restored of %d" % (failed, len(lines)))
sys.exit(3 if failed else 0)
PY
) || replay_rc=$?
        while IFS= read -r line; do
            [ -n "$line" ] && log "rollback: $line"
        done <<< "$replay_out"
        if [ "$replay_rc" -ne 0 ]; then
            line=$(printf '%s\n' "$replay_out" | grep '^SUMMARY ' || true)
            incomplete="${line#SUMMARY }"
            [ -n "$incomplete" ] || incomplete="journal replay failed (rc=$replay_rc)"
        fi
    else
        # Fall back to rollback archive members → temp → install (never tar -C /).
        local archive
        archive=$(txn_get rollback_archive)
        if [ -n "$archive" ] && [ -f "$archive" ]; then
            local tmp
            # $STATEDIR/staging is guaranteed by ensure_dirs, but staging/$txn is
            # gone after a power loss (tmpfs/lost staging) — the very case recover
            # exists for. mktemp under staging itself so extraction never fails.
            tmp=$(mktemp -d "$STATEDIR/staging/rollback-extract.XXXXXX")
            # -p preserves each member's mode/owner so the restore keeps exec bits
            # (else systemd 203/EXEC on the restored scripts) and restrictive perms.
            # A tar failure restores NOTHING (fail-closed) and ends «rollback
            # incomplete». The only integrity check over the payload is the
            # gzip CRC, verified once at the END of the stream, so when tar
            # fails no extracted byte is proven: GNU tar leaves the member it
            # was writing truncated (and without its -p mode), and a corrupt —
            # not truncated — stream can yield a same-size member with wrong
            # bytes, which no per-member size check would catch. Restoring
            # the extracted tree would atomically put a torn file over a valid
            # live one (1.0.6.60 review B6). tar rc 0 is the one point where
            # every member is CRC-proven. Gate: update-recover-rollback (h), (h2).
            local tar_rc=0
            tar -xpzf "$archive" -C "$tmp" || tar_rc=$?
            # Archive stored absolute paths; walk and restore each with its real
            # mode/owner through atomic_install_file (tmp beside the target →
            # fdatasync → rename-over → dir fsync) — the same old-or-new
            # guarantee the journal replay above gives. Until 1.0.6.60 this was
            # a bare `install -m … "$f" "$rel"`: truncate-then-fill of a LIVE
            # path (/usr/local/**, /etc/systemd/system/** are what the archive
            # holds) on the one path that runs when the board is already
            # mid-failure. The loop runs in THIS shell (process substitution,
            # not `find | while`) so a failed member reaches $incomplete — a
            # subshell's count would be lost, and under errexit its death used
            # to kill the runner at rolling_back. Gate: update-recover-rollback
            # (c)-(g).
            local n_failed=0 n_total=0 f rel
            if [ "$tar_rc" -ne 0 ]; then
                log "rollback: archive $archive unreadable (tar rc=$tar_rc) - nothing restored from it (no member is CRC-proven)"
                incomplete="rollback archive unreadable (tar rc=$tar_rc); nothing restored from it"
            else
                while IFS= read -r f; do
                    rel="${f#"$tmp"}"
                    [ -n "$rel" ] || continue
                    n_total=$((n_total + 1))
                    if ! atomic_install_file "$f" "$rel" "$(stat -c '%a' "$f")" "$(stat -c '%u:%g' "$f")"; then
                        n_failed=$((n_failed + 1))
                        log "rollback: FAIL restore $rel from archive"
                    fi
                done < <(find "$tmp" -type f)
                if [ "$n_failed" -gt 0 ]; then
                    incomplete="$n_failed of $n_total archive member(s) not restored"
                fi
            fi
            rm -rf "$tmp"
        else
            # No journal AND no archive: nothing can be restored, so this is
            # not a rollback. The archive is built at stage=backing_up before
            # any file is deployed, and recover's backing_up branch never gets
            # here without one — reaching this means the archive was lost.
            # Until 1.0.6.60 it ended rolled_back. Gate: update-recover-rollback (i).
            log "rollback: no journal and no rollback archive (${archive:-unset}) - nothing restored"
            incomplete="no journal and no rollback archive; nothing restored"
        fi
    fi
    restart_after_rollback "$txn" || true
    if [ "${RUNNER_CONTEXT:-}" != boot ]; then
        restore_port_consumers || incomplete="UART service restoration failed"
    fi
    if [ -z "$incomplete" ] && [ "${RUNNER_CONTEXT:-}" != boot ]; then
        queue_runtime_after_update || incomplete="restored runtime activation could not be queued"
    fi
    if [ -n "$incomplete" ]; then
        # Terminal and honest: not rolled_back over a partly restored tree, and
        # not a crash either (a crash here would freeze the stage at
        # rolling_back and every recover would retry the same failure).
        txn_patch "stage=error" "result=failed" "error_code=$code" \
            "error_message=rollback incomplete ($incomplete; see update.log)${message:+ after: $message}" \
            "finished_at=$(utc_now)"
        cleanup_imaging_lock || true
        ROLLBACK_OUTCOME="rollback incomplete"
        log "ERROR: rollback INCOMPLETE: $incomplete"
        return 0
    fi
    if [ "${RUNNER_CONTEXT:-}" = boot ] &&
       { txn_has_key port_services || [ -f /opt/sa02m-runtime-transition/runtime_transition.py ]; }; then
        txn_patch "stage=rolling_back" "result=pending" "port_restore_pending=true" \
            "error_code=$code" "error_message=${message:-null}"
        systemctl start --no-block sa02m-update-verify.service || return 1
        BOOT_VERIFY_QUEUED=1
        log "rollback files restored; service restoration queued after boot"
        return 0
    fi
    rm -f "$STATEDIR/maintenance"
    txn_patch "stage=rolled_back" "result=rolled_back" "error_code=$code" \
        "error_message=${message:-null}" "finished_at=$(utc_now)"
    cleanup_imaging_lock || true
    ROLLBACK_OUTCOME="rolled back"
    log "rollback complete"
}

# After the files are restored, the units restart_services_and_health bounced
# are still running the NEW code from memory over the OLD files on disk — an
# E_HEALTH rollback used to leave them that way until reboot (audit 2026-09-08,
# D9; the bounced set since 1.0.6.37 is 8 units, not 4). Same discipline as the
# apply path minus the health gate: daemon-reload, restart[] unconditionally
# (nginx via -t + reload, as on apply), restart_if_active[] and
# restart_if_changed{} only when active (never-widen — a rollback must not start
# a unit the operator keeps off), the change gate read from the same journal the
# restore just replayed (absent ⇒ changed). Every step is soft: a rollback that
# restored the files never fails on a restart. No manifest (recover after a lost
# staging) ⇒ logged, nothing bounced — the operator reboots.
restart_after_rollback() {
    local txn=$1 mf u prefix
    mf=$(manifest_path "$txn" 2>/dev/null) || mf=""
    if [ -z "$mf" ] || [ ! -f "$mf" ]; then
        log "rollback: no manifest for txn=$txn — units NOT restarted (reboot to drop in-memory code)"
        return 0
    fi
    if [ "${RUNNER_CONTEXT:-}" = boot ]; then
        # From sa02m-update-recover.service (Before=nginx fcgiwrap multi-user)
        # nothing has started yet: a job on nginx/fcgiwrap can only time out,
        # and every other unit starts from the restored files the moment
        # recover exits. Bench 1.135, 2026-09-23: the restart set here (60 s
        # bounds each) ran recover into its own TimeoutStartSec=300 and it was
        # SIGKILLed mid-rollback — stage rolling_back, imaging lock and a
        # watchdog held at 0 left behind. Boot context: daemon-reload only.
        log "rollback: boot context — daemon-reload only; every unit starts from the restored tree when recover exits"
        _systemctl_bounded 60 daemon-reload || true
        return 0
    fi
    log "rollback: daemon-reload + restart sets on the restored tree..."
    # Each set captured, then iterated. Soft by design (a rollback that has
    # restored the files never fails on a restart), but no longer silent: the
    # old `done < <(python3 … || true)` bounced nothing and logged nothing on a
    # dead read. A set that cannot be read is WARNed by name and skipped; the
    # others still run (round 5; gate: update-conditional-restart run 5c).
    local restart_list if_active_list if_changed_list
    restart_list=$(python3 -c 'import json,sys
for u in json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("restart",[]):
    print(u)
' "$mf") || { log "WARN: rollback: manifest read failed (restart) - that set is not restarted"; restart_list=""; }
    if_active_list=$(python3 -c 'import json,sys
for u in json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("restart_if_active",[]):
    print(u)
' "$mf") || { log "WARN: rollback: manifest read failed (restart_if_active) - that set is not restarted"; if_active_list=""; }
    if_changed_list=$(python3 -c 'import json,sys
m=json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("restart_if_changed",{})
for u,p in m.items():
    print(u+"\t"+p)
' "$mf") || { log "WARN: rollback: manifest read failed (restart_if_changed) - that set is not restarted"; if_changed_list=""; }
    _systemctl_bounded 60 daemon-reload || true
    while IFS= read -r u; do
        [ -n "$u" ] || continue
        case "$u" in
            nginx|nginx.service)
                if nginx -t 2>/dev/null; then
                    _systemctl_bounded 30 reload nginx || _systemctl_bounded 45 restart nginx || true
                else
                    log "rollback: nginx -t failed on the restored config"
                fi
                continue
                ;;
        esac
        _systemctl_bounded 60 restart "$u" || _systemctl_bounded 45 start "$u" || true
        log "restarted after rollback: $u"
    done <<< "$restart_list"
    while IFS= read -r u; do
        [ -n "$u" ] || continue
        case "$u" in sa02m-port-coordinator|sa02m-flasher|sa02m-modbus-mqtt|sa02m-serial-gateway) txn_has_key port_services && continue ;; esac
        if systemctl is-active --quiet "$u"; then
            _systemctl_bounded 60 restart "$u" || true
            log "restarted after rollback (if-active): $u"
        fi
    done <<< "$if_active_list"
    while IFS=$'\t' read -r u prefix; do
        [ -n "$u" ] && [ -n "${prefix:-}" ] || continue
        _journal_has_dst_prefix "$txn" "$prefix" || continue
        case "$u" in sa02m-port-coordinator|sa02m-flasher|sa02m-modbus-mqtt|sa02m-serial-gateway) txn_has_key port_services && continue ;; esac
        if systemctl is-active --quiet "$u"; then
            _systemctl_bounded 60 restart "$u" || true
            log "restarted after rollback (changed, if-active): $u"
        fi
    done <<< "$if_changed_list"
    return 0
}

# systemctl restart can block indefinitely when stop waits on busy CGI children
# (web UI polls web_update_apply.cgi during verify). Always bound the wait.
_systemctl_bounded() {
    local secs=$1
    shift
    if command -v timeout >/dev/null 2>&1; then
        timeout "$secs" systemctl "$@" 2>/dev/null
    else
        systemctl "$@" 2>/dev/null
    fi
}

# True when the apply journal recorded a deployed/replaced/deleted dst under
# $prefix (skipped-unchanged files never reach the journal — apply_deploy_items
# suppresses the journal line together with the install). Journal absent
# (power-loss recover with tmpfs staging) => CHANGED: the failure mode this
# gate exists for is STALE in-memory code, not a spare restart. The same rule
# for a read that FAILS (round 5): "not found" is its own exit code (3), so a
# crashed/killed python (1, 137, 127 …) or an unparseable journal line counts
# as CHANGED, with a WARN — it used to share exit 1 with "not found" and a dead
# read kept the bridge on stale code (gate: update-conditional-restart run 3b).
_journal_has_dst_prefix() {
    local txn=$1 prefix=$2 rc=0
    local j="$STATEDIR/staging/$txn/journal.jsonl"
    [ -f "$j" ] || return 0
    python3 - "$j" "$prefix" <<'PY' || rc=$?
import json, sys
j, p = sys.argv[1], sys.argv[2]
with open(j, encoding="utf-8") as f:
    for ln in f:
        ln = ln.strip()
        if not ln:
            continue
        try:
            rec = json.loads(ln)
        except Exception:
            sys.exit(4)   # a line we cannot read may name the prefix
        d = rec.get("dst", "")
        if isinstance(d, str) and d.startswith(p):
            sys.exit(0)
sys.exit(3)
PY
    case "$rc" in
        0) return 0 ;;
        3) return 1 ;;
        *)
            log "WARN: journal read failed (rc=$rc) for $prefix - treated as changed"
            return 0
            ;;
    esac
}

# --- post-deploy: enable + tmpfiles, restart sets, health gate --------------
# Three named halves since 1.0.6.52, because the post-boot verification unit
# (cmd_verify) needs enable+tmpfiles and the health gate WITHOUT the restart
# sets — at boot every unit already started from the deployed tree, and a
# restart job on nginx/fcgiwrap from inside a unit ordered BEFORE them can never
# complete (the field rollback class, cmd_recover). restart_services_and_health
# stays as the composition the apply path and the harnesses call by name.

# daemon-reload, the named tmpfiles confs, services.enable[]. Idempotent.
services_enable_and_tmpfiles() {
    local txn=$1
    local mf
    mf=$(manifest_path "$txn")
    # Reads first, each status-checked (round 4): callers run this under `if !`
    # or check its status, so errexit never catches a failed read, and the old
    # `done < <(python3 …)` could not report one at all — the enable list was
    # just empty. A dead enable[] read fails the step; a dead daemon_reload
    # read reloads anyway (fail safe). Gate: update-conditional-restart run 7.
    local daemon_reload enable_list
    enable_list=$(python3 -c 'import json,sys
for u in json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("enable",[]):
    print(u)
' "$mf") || {
        log "ERROR: health: manifest read failed (services.enable) $mf"
        HEALTH_FAIL_REASON="manifest read failed: services.enable"
        return 1
    }
    daemon_reload=$(python3 -c 'import json,sys; print("true" if json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("daemon_reload",True) else "false")' "$mf") || {
        log "WARN: health: manifest read failed (services.daemon_reload) - reloading anyway (fail safe)"
        daemon_reload=true
    }
    if [ "$daemon_reload" = "true" ]; then
        log "health: daemon-reload..."
        _systemctl_bounded 60 daemon-reload || true
    fi
    # Apply the freshly deployed tmpfiles confs without waiting for a reboot:
    # the enroll CGI needs the www-data-writable Alice state dir right away, and
    # the login throttle in lib_web_auth.sh fails OPEN until /run/sa02m-web-login
    # exists — www-data cannot create either dir itself (security review
    # 1.0.6.24, F1). Named list, not a glob: /etc/tmpfiles.d/ also holds distro
    # files this runner has no business re-applying mid-update.
    if command -v systemd-tmpfiles >/dev/null 2>&1; then
        for _tf in sa02m-alice.conf sa02m-web-login.conf sa02m-i2c-lock.conf sa02m-agent-api.conf; do
            [ -f "/etc/tmpfiles.d/$_tf" ] || continue
            timeout 30 systemd-tmpfiles --create "/etc/tmpfiles.d/$_tf" 2>/dev/null || true
        done
    fi
    # Enable new/updated units so they survive reboot (e.g. sa02m-devices-*).
    while IFS= read -r u; do
        [ -n "$u" ] || continue
        _systemctl_bounded 60 enable "$u" || true
        log "enabled after apply: $u"
    done <<< "$enable_list"
    return 0
}

# fcgiwrap → nginx -t && reload → restart[] → restart_if_active[] →
# restart_if_changed{}. Returns 1 only when `nginx -t` rejects the config.
services_restart_sets() {
    local txn=$1
    local mf restart_list if_active_list if_changed_list
    mf=$(manifest_path "$txn")
    # The three sets are read BEFORE anything is bounced, each status-checked:
    # the loops used to read them through `done < <(python3 …)`, which never
    # reports a failure — a dead read restarted nothing and the step returned 0,
    # leaving stale code in memory behind a green gate (round 4; gate:
    # update-conditional-restart run 7).
    restart_list=$(python3 -c 'import json,sys
for u in json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("restart",[]):
    print(u)
' "$mf") && if_active_list=$(python3 -c 'import json,sys
for u in json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("restart_if_active",[]):
    print(u)
' "$mf") && if_changed_list=$(python3 -c 'import json,sys
m=json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("restart_if_changed",{})
for u,p in m.items():
    print(u+"\t"+p)
' "$mf") || {
        log "ERROR: health: manifest read failed (services.restart / restart_if_active / restart_if_changed) $mf - nothing restarted"
        HEALTH_FAIL_REASON="manifest read failed: services.restart sets"
        return 1
    }
    # Ordered: fcgiwrap → nginx -t && reload → other restart[] (e.g. sa02m-flasher).
    # Bound fcgiwrap restart: UI polling keeps CGI children alive and can stall
    # an unbounded systemctl restart for many minutes (looks like "stuck on verifying").
    # This restart is the one that used to SIGKILL the runner itself: launched
    # from the web panel it lived in fcgiwrap's cgroup (KillMode=mixed) — since
    # 1.0.6.52 escape_foreign_cgroup moves it out before the first file is written.
    log "health: restarting fcgiwrap..."
    if ! _systemctl_bounded 45 restart fcgiwrap \
        && ! _systemctl_bounded 45 restart fcgiwrap.service; then
        log "health: fcgiwrap restart timed out - SIGTERM workers and continue"
        _systemctl_bounded 15 kill -s SIGTERM fcgiwrap || true
        _systemctl_bounded 30 start fcgiwrap || _systemctl_bounded 30 start fcgiwrap.service || true
    fi
    log "health: nginx -t / reload..."
    if nginx -t 2>/dev/null; then
        _systemctl_bounded 30 reload nginx || _systemctl_bounded 45 restart nginx || true
    else
        log "health: nginx -t failed"
        HEALTH_FAIL_REASON="nginx -t failed on the deployed config"
        return 1
    fi
    while IFS= read -r u; do
        [ -n "$u" ] || continue
        case "$u" in
            fcgiwrap|fcgiwrap.service|nginx|nginx.service|sa02m-port-coordinator|sa02m-flasher|sa02m-modbus-mqtt|sa02m-serial-gateway) continue ;;
        esac
        log "health: restarting $u..."
        _systemctl_bounded 60 restart "$u" || _systemctl_bounded 45 start "$u" || true
        log "restarted after apply: $u"
    done <<< "$restart_list"

    # restart_if_active[] — opt-in units (never-widen): `systemctl restart` on
    # an INACTIVE unit STARTS it, so the plain restart[] loop above would widen
    # an operator's OFF (the Alice family ships disabled — scripts/06-alice.sh
    # `app off`). Here: restart ONLY a currently-active unit, never start one.
    while IFS= read -r u; do
        [ -n "$u" ] || continue
        case "$u" in sa02m-port-coordinator|sa02m-flasher|sa02m-modbus-mqtt|sa02m-serial-gateway) txn_has_key port_services && continue ;; esac
        if systemctl is-active --quiet "$u"; then
            log "health: restarting (if-active) $u..."
            _systemctl_bounded 60 restart "$u" || true
            log "restarted after apply: $u"
        else
            log "health: $u not active — conditional restart skipped"
        fi
    done <<< "$if_active_list"

    # restart_if_changed{unit: prefix} — the same if-active discipline, plus a
    # change gate on the unit's /opt tree: when every file under the prefix
    # deployed skip-identical, the service must not be bounced (sa02m-modbus-mqtt
    # holds the RS-485 port lease — a restart mid-polling is a bus hiccup the
    # operator did not ask for when the update never touched the bridge).
    while IFS=$'\t' read -r u prefix; do
        [ -n "$u" ] && [ -n "${prefix:-}" ] || continue
        if ! _journal_has_dst_prefix "$txn" "$prefix"; then
            log "health: $u — $prefix unchanged, conditional restart skipped"
            continue
        fi
        case "$u" in sa02m-port-coordinator|sa02m-flasher|sa02m-modbus-mqtt|sa02m-serial-gateway) txn_has_key port_services && continue ;; esac
        if systemctl is-active --quiet "$u"; then
            log "health: restarting (changed, if-active) $u..."
            _systemctl_bounded 60 restart "$u" || true
            log "restarted after apply: $u"
        else
            log "health: $u not active — conditional restart skipped"
        fi
    done <<< "$if_changed_list"
    return 0
}

# Settle probe for one required unit: rc 0 on TWO CONSECUTIVE `active` samples
# within HEALTH_SETTLE_SEC (every HEALTH_SETTLE_STEP s), rc 1 on timeout with
# HEALTH_LAST_STATE = the last state seen. One sample is not enough in either
# direction: `systemctl restart` on a Type=simple unit returns at exec, so the
# unit is still `activating` when a single probe would read it as DOWN (the
# 1.135 sample of 2026-08-20 rolled a good update back on sa02m-devices-api that
# way), and a Restart=always crash loop alternates activating↔active, so a
# single `active` would wave a dying unit through.
HEALTH_SETTLE_SEC=""
HEALTH_LAST_STATE=""
HEALTH_FAIL_REASON=""
unit_settled() {
    local u=$1 state consecutive=0 start step
    # Resolved here, not at file top: the harnesses extract this function alone.
    HEALTH_SETTLE_SEC="${SA02M_UPDATE_HEALTH_SETTLE_SEC:-30}"
    step="${SA02M_UPDATE_HEALTH_SETTLE_STEP:-2}"
    start=$SECONDS
    HEALTH_LAST_STATE=""
    while :; do
        state=$(systemctl is-active "$u" 2>/dev/null || true)
        state=${state%%[[:space:]]*}
        HEALTH_LAST_STATE=${state:-unknown}
        if [ "$state" = active ]; then
            consecutive=$((consecutive + 1))
            [ "$consecutive" -ge 2 ] && return 0
        else
            consecutive=0
        fi
        [ $((SECONDS - start)) -lt "$HEALTH_SETTLE_SEC" ] || return 1
        sleep "$step"
    done
}

# Scrub the legacy `Логин: admin / <value>` summary lines older installers left
# in the panel-served logs (audit 2026-10-24 F1). Runs on EVERY apply, before
# the outcome is known — the lines are a leak whether or not this update
# lands — and never fails it: no lib (a board installed before 1.0.7.11) is a
# no-op, the lib itself never returns non-zero. Logs the file, never a line.
scrub_cred_banner_logs() {
    local f
    [ -f "$WEB_LOG_SCRUB_LIB" ] || return 0
    # shellcheck disable=SC1090
    while IFS= read -r f; do
        case "$f" in
            'scrub error:'*) log "WARN $f" ;;
            '') ;;
            *) log "log scrub: the panel password removed from old install summary lines in $f" ;;
        esac
    done < <(. "$WEB_LOG_SCRUB_LIB" && sa02m_scrub_cred_banner_logs 2>&1 || true)
    return 0
}

# board_web_port → the port the panel is served on HERE (see WEB_PORT_LIB at
# the top). No lib ⇒ the packed default, silently (a pre-lib board). A port file
# the lib refuses, or a lib that does not load, ⇒ the default with a WARN line:
# never a half-parsed value in a URL or a listen line.
board_web_port() {
    local p="" rc=0
    if [ ! -f "$WEB_PORT_LIB" ]; then
        printf '%s\n' "$WEB_PORT_PACKED"
        return 0
    fi
    # shellcheck disable=SC1090
    p=$(. "$WEB_PORT_LIB" && sa02m_web_port) || rc=$?
    case "$p" in
        ''|*[!0-9]*)
            log "WARN: web port: $WEB_PORT_LIB did not load (rc=$rc) - using $WEB_PORT_PACKED"
            p=$WEB_PORT_PACKED
            ;;
        *)
            [ "$rc" -eq 0 ] || log "WARN: web port: the saved panel port is not a valid port - using $p"
            ;;
    esac
    printf '%s\n' "$p"
}

# Fit the STAGED package to this board's panel port before deploy. Both
# manifests name the panel at the packed default port: the offline packer seals
# the nginx site rendered at 9999 (it cannot know a board's port), and both
# generators write the health URL http://127.0.0.1:9999/…. On a board serving
# another port this re-points (1) the staged site's `listen … default_server;`
# and (2) services.health.http_url when it is that loopback default-port URL —
# so the update neither moves the panel nor probes a port nothing listens on
# and rolls itself back. health_check, cmd_verify and cmd_recover read the same
# staged manifest, so the probe is right on every path. Staging is the runner's
# own scratch (the signature was checked at extract); the live site is replaced
# by apply_deploy_items as usual — journalled, so a rollback restores it.
# A board on the default port, a manifest with no site file (every GitHub OTA,
# a www-only pack) or a non-loopback URL are left exactly as they are.
# Idempotent (the resume path runs it again). rc 1 with APPLY_FAIL_REASON when
# a rewrite cannot be proven: deploying the 9999 file would move the panel.
localize_staged_package_port() {
    local txn=$1 p mf fit src f tmp got line
    p=$(board_web_port)
    [ "$p" = "$WEB_PORT_PACKED" ] && return 0
    mf=$(manifest_path "$txn")
    fit=$(python3 - "$mf" "$NGINX_SITE_DST" "$WEB_PORT_PACKED" "$p" <<'PY'
import json, os, sys
mf, site, packed, port = sys.argv[1:5]
with open(mf, encoding="utf-8") as fh:
    m = json.load(fh)
src = ""
for it in m.get("deploy", []):
    if it.get("dst") == site:
        src = str(it.get("src", ""))
        break
health = m.get("services", {}).get("health", {})
pre = "http://127.0.0.1:%s/" % packed
url = health.get("http_url", "")
if isinstance(url, str) and url.startswith(pre):
    health["http_url"] = "http://127.0.0.1:%s/%s" % (port, url[len(pre):])
    tmp = mf + ".port.tmp"
    with open(tmp, "w", encoding="utf-8") as fh:
        fh.write(json.dumps(m, indent=2, sort_keys=True) + "\n")
        fh.flush()
        os.fsync(fh.fileno())
    os.replace(tmp, mf)
    print("url")
if src:
    print("site " + src)
PY
) || {
        log "ERROR: web port: staged manifest read/rewrite failed ($mf)"
        APPLY_FAIL_REASON="web port: staged manifest not fitted to port $p"
        return 1
    }
    src=""
    while IFS= read -r line; do
        case "$line" in
            url) log "apply: health probe re-pointed at this board's panel port $p (packed $WEB_PORT_PACKED)" ;;
            "site "*) src=${line#site } ;;
        esac
    done <<< "$fit"
    [ -n "$src" ] || return 0
    f="$STATEDIR/staging/$txn/overlay/$src"
    tmp="$f.port.$$"
    # shellcheck disable=SC1090
    if [ -f "$f" ] && (. "$WEB_PORT_LIB" && sa02m_web_port_set_listen "$p") <"$f" >"$tmp"; then
        got=$(. "$WEB_PORT_LIB" && sa02m_web_port_from_site "$tmp") || got=""
    else
        got=""
    fi
    if [ "$got" != "$p" ] || ! mv -f "$tmp" "$f"; then
        rm -f "$tmp"
        log "ERROR: web port: could not re-point the staged nginx site ($src) at port $p"
        APPLY_FAIL_REASON="web port: nginx site not re-pointed at port $p"
        return 1
    fi
    log "apply: nginx site re-pointed at this board's panel port $p (packed $WEB_PORT_PACKED)"
    return 0
}

# The health gate proper: units_active (settled), the http probe, the version
# file. Returns 1 with HEALTH_FAIL_REASON set — the reason lands in
# transaction.json (rollback_from_journal E_HEALTH) and in the panel.
health_check() {
    local txn=$1
    local mf
    mf=$(manifest_path "$txn")
    HEALTH_FAIL_REASON=""
    local http_url version_want version_file facts u
    # ONE status-checked read of every health fact (round 4). Three unchecked
    # `$(python3 …)` and a `done < <(python3 …)` used to feed this gate: under
    # cmd_apply's `if !` a read that died left the value EMPTY, and empty meant
    # "not configured" — no unit checked, no HTTP probe, no version check, gate
    # green. Now a dead read FAILS the gate; a key ABSENT by design (http_url
    # "", no units_active) still skips — .get() defaults, not the exit status,
    # carry that (gate: update-conditional-restart run 7). Line layout:
    # http_url, version_file, version, then one required unit per line.
    facts=$(python3 -c 'import json,sys
m=json.load(open(sys.argv[1],encoding="utf-8"))
h=m.get("services",{}).get("health",{})
vals=[h.get("http_url",""),h.get("version_file","/var/www/network_config/VERSION"),m.get("version","")]
vals+=list(h.get("units_active",[]))
for v in vals:
    v=str(v)
    if "\n" in v or "\r" in v: sys.exit("health: newline inside a manifest value")
    print(v)
' "$mf") || {
        log "ERROR: health: manifest read failed (services.health / version) $mf"
        HEALTH_FAIL_REASON="manifest read failed: services.health"
        return 1
    }
    local -a _hf
    mapfile -t _hf <<< "$facts"
    http_url=${_hf[0]:-}
    version_file=${_hf[1]:-}
    version_want=${_hf[2]:-}

    for u in "${_hf[@]:3}"; do
        [ -n "$u" ] || continue
        if ! unit_settled "$u"; then
            # An operator-disabled required unit is NOT a health failure: the
            # operator deliberately took it out of service (never-widen). A shared
            # HardPy stand masks sa02m-devices-api because the stand app serves
            # the devices API instead — requiring it active would wrongly roll back every
            # update there. masked / masked-runtime / disabled ⇒ skip; an ENABLED
            # unit that is merely down still fails (a real regression).
            local _en_state _cond
            _en_state=$(systemctl is-enabled "$u" 2>/dev/null || true)
            _en_state=${_en_state%%[[:space:]]*}
            case "$_en_state" in
                masked|masked-runtime|disabled)
                    log "health: $u is $_en_state (operator-disabled) — not required active"
                    continue
                    ;;
            esac
            # A unit whose own Condition*= says no (the 1.135 stand drop-in sets
            # ConditionPathExists=!…stand_web_api.py) is not started by systemd
            # on any restart either — the board's declared configuration, not a
            # regression. Same never-widen skip. ConditionResult alone is not
            # enough: systemd reports `no` for a unit whose start was never
            # attempted this boot too (the result is false until a start
            # evaluates the conditions), and such an enabled required unit IS a
            # regression — so the skip also requires the condition to have been
            # evaluated (ConditionTimestampMonotonic != 0).
            local _cts
            _cond=$(systemctl show -p ConditionResult --value "$u" 2>/dev/null || true)
            _cond=${_cond%%[[:space:]]*}
            _cts=$(systemctl show -p ConditionTimestampMonotonic --value "$u" 2>/dev/null || true)
            _cts=${_cts%%[[:space:]]*}
            case "$_cts" in ''|*[!0-9]*) _cts=0 ;; esac
            if [ "$_cond" = no ] && [ "$_cts" -ne 0 ]; then
                log "health: $u not started by its own Condition (operator-configured) — not required active"
                continue
            fi
            log "health: unit not active: $u (state=$HEALTH_LAST_STATE after ${HEALTH_SETTLE_SEC}s)"
            local _excerpt _line
            _excerpt=$(_systemctl_bounded 15 status --no-pager -n 5 "$u" | head -12 || true)
            while IFS= read -r _line; do
                [ -n "$_line" ] || continue
                log "health:   status | $_line"
            done <<< "$_excerpt"
            HEALTH_FAIL_REASON="unit not active: $u ($HEALTH_LAST_STATE)"
            return 1
        fi
    done

    if [ -n "$http_url" ]; then
        if command -v curl >/dev/null 2>&1; then
            # nginx was just reloaded: three attempts 3 s apart before the
            # probe counts as a failure.
            local _try _http_ok=0
            for _try in 1 2 3; do
                if curl -fsS -o /dev/null --max-time 10 "$http_url"; then
                    _http_ok=1
                    break
                fi
                [ "$_try" -lt 3 ] && sleep 3
            done
            if [ "$_http_ok" != 1 ]; then
                log "health: http failed: $http_url"
                HEALTH_FAIL_REASON="http failed: $http_url"
                return 1
            fi
        fi
    fi
    if [ -f "$version_file" ]; then
        local got
        got=$(tr -d '\r' <"$version_file" | grep -E '^[0-9]+(\.[0-9]+){1,3}$' | head -1 || true)
        if [ -n "$version_want" ] && [ "$got" != "$version_want" ]; then
            log "health: version_file=$got want=$version_want"
            HEALTH_FAIL_REASON="version_file=$got want=$version_want"
            return 1
        fi
    fi
    return 0
}

# Returns 0 on success, 1 on failure (does not exit — caller may rollback).
restart_services_and_health() {
    local txn=$1
    services_enable_and_tmpfiles "$txn" || return 1
    restore_port_consumers || { HEALTH_FAIL_REASON="UART service restoration failed"; return 1; }
    services_restart_sets "$txn" || return 1
    health_check "$txn"
}

commit_markers() {
    local txn=$1
    local mf ver commit
    mf=$(manifest_path "$txn")
    ver=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8"))["version"])' "$mf")
    commit=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8")).get("repo_commit",""))' "$mf")
    printf '%s\n' "$ver" >"$STATEDIR/state/deployed_version"
    printf '%s\n' "$commit" >"$STATEDIR/state/deployed_commit"
    utc_now >"$STATEDIR/state/deployed_at"
    chmod 644 "$STATEDIR/state/deployed_version" "$STATEDIR/state/deployed_commit" "$STATEDIR/state/deployed_at" 2>/dev/null || true
    # Mirror legacy paths for old status.js
    mkdir -p "$LEGACY_STATEDIR"
    cp -a "$STATEDIR/state/deployed_commit" "$LEGACY_STATEDIR/deployed_commit" 2>/dev/null || true
    cp -a "$STATEDIR/state/deployed_at" "$LEGACY_STATEDIR/deployed_at" 2>/dev/null || true
}

# Stops the units the manifest names (sa02m-flasher: it holds the RS-485
# ports) before anything is deployed. The list is captured and a failed read
# DIES (E_APPLY, nothing deployed yet — the rollback archive only): the old
# `done < <(python3 …)` could not report a dead read, so the apply went on with
# the flasher still running (round 5; gate: update-deploy-skip 14a/14b).
stop_before_apply() {
    local txn=$1
    local mf list u
    mf=$(manifest_path "$txn")
    list=$(python3 -c 'import json,sys
for u in json.load(open(sys.argv[1],encoding="utf-8")).get("services",{}).get("stop_before_apply",[]):
    print(u)
' "$mf") || die E_APPLY "manifest read failed (services.stop_before_apply) - nothing deployed"
    while IFS= read -r u; do
        [ -n "$u" ] || continue
        _systemctl_bounded 30 stop "$u" || die E_APPLY "cannot stop $u before apply"
        log "stopped before apply: $u"
    done <<< "$list"
}

# Shared gate survives self-reexec; the broker preserves the lock inode on restart.
acquire_port_maintenance() {
    local gate=/run/sa02m-port-coordinator/maintenance.lock
    if [ "$(readlink /proc/$$/fd/10 2>/dev/null || true)" = "$gate" ]; then
        flock -n 10
        return $?
    fi
    mkdir -p "$(dirname "$gate")" || return 1
    exec 10>>"$gate"
    flock -n 10 || return 1
    # Boot recovery precedes all UART units; runtime recovery may find all of
    # them stopped by this transaction. In either case the durable snapshot was
    # written only after a successful idle check under this same gate.
    if [ "${RUNNER_CONTEXT:-}" = boot ]; then
        return 0
    fi
    if txn_has_key port_services; then
        local active=0 u
        for u in sa02m-port-coordinator sa02m-flasher sa02m-modbus-mqtt sa02m-serial-gateway; do
            case "$(systemctl show -p ActiveState --value "$u" 2>/dev/null)" in
                active|activating|reloading|deactivating) active=1 ;;
            esac
        done
        [ "$active" = 0 ] && return 0
    fi
    python3 -I -c 'import sys; sys.path.insert(0,"/opt/sa02m-port-coordinator"); from sa02m_ports import assert_idle_for_maintenance; assert_idle_for_maintenance()' || return 1
}

stop_port_consumers() {
    local snapshot u active
    if ! txn_has_key port_services; then
        snapshot=$(python3 - <<'PORTSTATE'
import json,subprocess
units=["sa02m-port-coordinator", "sa02m-flasher", "sa02m-modbus-mqtt", "sa02m-serial-gateway"]
states={}
for unit in units:
    p=subprocess.run(["systemctl","show","-p","ActiveState","--value",unit],capture_output=True,text=True,timeout=10)
    state=p.stdout.strip()
    if state not in {"active","activating","reloading","inactive","failed"}:
        load=subprocess.run(["systemctl","show","-p","LoadState","--value",unit],capture_output=True,text=True,timeout=10)
        if load.stdout.strip() != "not-found":
            raise RuntimeError("cannot snapshot stable service state: "+unit)
    states[unit]=state in {"active","activating","reloading"}
print(json.dumps(states))
PORTSTATE
        ) || return 1
        txn_patch "port_services=$snapshot" || return 1
    fi
    for u in sa02m-serial-gateway sa02m-modbus-mqtt sa02m-flasher sa02m-port-coordinator; do
        active=$(txn_get port_services | python3 -c 'import json,sys; print("yes" if json.load(sys.stdin).get(sys.argv[1]) else "no")' "$u") || return 1
        if [ "$active" = yes ]; then
            _systemctl_bounded 30 stop "$u" || return 1
        fi
    done
}

# Boot jobs must evaluate inactive consumers before verify removes these guards.
guard_boot_port_consumers() {
    [ "${RUNNER_CONTEXT:-}" = boot ] || return 0
    txn_has_key port_services || return 0
    [ ! -e /run/sa02m-update-inactive-port-permit ] && [ ! -L /run/sa02m-update-inactive-port-permit ] || return 1
    local u active dir
    for u in sa02m-port-coordinator sa02m-flasher sa02m-modbus-mqtt sa02m-serial-gateway; do
        active=$(txn_get port_services | python3 -c 'import json,sys; print("yes" if json.load(sys.stdin).get(sys.argv[1]) else "no")' "$u") || return 1
        if [ "$active" = no ]; then
            dir="/run/systemd/system/$u.service.d"
            mkdir -p "$dir" || return 1
            printf '[Unit]\nConditionPathExists=/run/sa02m-update-inactive-port-permit\n' > "$dir/90-sa02m-update-inactive.conf" || return 1
        fi
    done
    _systemctl_bounded 30 daemon-reload
}

restore_port_consumers() {
    txn_has_key port_services || return 0
    local u active removed=0 guard
    for u in sa02m-port-coordinator sa02m-flasher sa02m-modbus-mqtt sa02m-serial-gateway; do
        guard="/run/systemd/system/$u.service.d/90-sa02m-update-inactive.conf"
        if [ -f "$guard" ]; then
            rm -f "$guard" || return 1
            removed=1
        fi
    done
    [ "$removed" = 0 ] || _systemctl_bounded 30 daemon-reload || return 1
    for u in sa02m-port-coordinator sa02m-flasher sa02m-modbus-mqtt sa02m-serial-gateway; do
        active=$(txn_get port_services | python3 -c 'import json,sys; print("yes" if json.load(sys.stdin).get(sys.argv[1]) else "no")' "$u") || return 1
        if [ "$active" = yes ]; then
            _systemctl_bounded 45 start "$u" || return 1
            systemctl is-active --quiet "$u" || return 1
        fi
    done
}

# --- main apply / recover ----------------------------------------------------

# The board's install profile → meta/profile.exclude (the dst patterns of every
# skipped module), read by apply_deploy_items. Computed ONCE per transaction,
# under the lock, before anything is touched; persisted in staging so the
# post-re-exec deploy reads the same snapshot. The patterns come from the lib
# (the one home of the module table), sourced in a SUBSHELL so it can neither
# exit this process nor shadow its functions. Fail closed: a profile that
# marks anything skip (checked without the lib — wider than the lib's reader,
# never narrower) and no working reader ⇒ refuse the update, nothing deployed
# (Operator decision Q5, 2026-10-14). No profile ⇒ no exclude file ⇒ the
# deploy is byte-identical to before. Contract: docs/contracts/install-profile.md.
prepare_profile_excludes() {
    local txn=$1
    local conf=${SA02M_PROFILE_CONF:-/etc/sa02m_install_profile.conf}
    local lib=${SA02M_INSTALL_PROFILE_LIB:-/usr/local/lib/sa02m-install-profile-lib.sh}
    local meta="$STATEDIR/staging/$txn/meta" out n
    mkdir -p "$meta"
    rm -f "$meta/profile.exclude"
    [ -f "$conf" ] || return 0
    grep -qE '^[[:space:]]*MODULE_[A-Z_]+[[:space:]]*=[[:space:]"]*skip' "$conf" 2>/dev/null || return 0
    if [ ! -r "$lib" ] || ! out=$( . "$lib" && sa02m_profile_ota_excludes ); then
        die E_COMPAT "install profile present but its reader is missing: run install.sh --refresh"
    fi
    if [ -z "$out" ]; then
        log "apply: install profile present, nothing skipped"
        return 0
    fi
    printf '%s\n' "$out" | cut -f2 >"$meta/profile.exclude" \
        || die E_INTERNAL "cannot write $meta/profile.exclude"
    n=$(grep -c . "$meta/profile.exclude")
    log "apply: install profile skips $(printf '%s\n' "$out" | cut -f1 | sort -u | tr '\n' ' ')($n pattern(s))"
}

pause_runtime_for_update() {
    if [ -e /run/sa02m-svcctl/owned-v1 ] || [ -d /var/lib/sa02m-runtime-transition ]; then
        /bin/sh /usr/local/lib/sa02m-service-cache.sh --pause-epoch
    fi
}

queue_runtime_after_update() {
    if [ -f /opt/sa02m-runtime-transition/runtime_transition.py ]; then
        systemctl start --no-block sa02m-runtime-activate.service || return 1
        log "Runtime activation queued; independent result in /var/lib/sa02m-runtime-transition/status.json"
    fi
}

cmd_apply() {
    ensure_dirs
    migrate_legacy_state
    # After a cgroup handover the previous process has just closed its lock fd:
    # wait for it instead of failing on the race.
    acquire_lock 15

    if ! txn_exists; then
        log "apply: no transaction.json — no-op"
        exit 0
    fi

    local stage result EARLY_APPLY_ENTRY=0 PREDEPLOY_PORT_REFUSAL=0
    stage=$(txn_get stage)
    case "$stage" in uploaded|validating) [ "${SA02M_UPDATE_REEXEC:-0}" = 1 ] || EARLY_APPLY_ENTRY=1 ;; esac
    result=$(txn_get result)
    case "$stage" in
        idle|done|error|cancelled|rolled_back)
            log "apply: stage=$stage — no-op"
            exit 0
            ;;
    esac

    # Before anything destructive: out of fcgiwrap's cgroup (see the function).
    escape_foreign_cgroup "$(txn_get id)"
    if [ "$ESCAPED" = 1 ]; then
        log "handed over to $ESCAPE_UNIT"
        exit 0
    fi
    scrub_cred_banner_logs || true

    if ! acquire_port_maintenance; then
        # The witness is scoped to this refusal before any service stop/deploy,
        # only for a first entry from a proven pre-deploy journal stage.
        PREDEPLOY_PORT_REFUSAL="$EARLY_APPLY_ENTRY" die E_BUSY "port coordinator unavailable or operation active; refresh/recover first"
    fi
    [ ! -e /var/lib/sa02m-runtime-transition/capture.json ] || die E_BUSY "runtime image capture in progress"
    honour_cancel_if_early

    local pkg txn previous source overlay_src
    pkg=$(txn_get package_path)
    [ -n "$pkg" ] || pkg=$PACKAGE_DEFAULT
    txn=$(txn_get id)
    previous=$(read_installed_version)
    source=$(txn_get source)
    overlay_src=$(txn_get overlay_path)

    if [ -z "$txn" ]; then
        die E_INTERNAL "transaction id empty"
    fi

    # Resume after self-copy re-exec: skip validate/backup if overlay ready.
    if [ "${SA02M_UPDATE_REEXEC:-0}" = "1" ] && [ -f "$(manifest_path "$txn")" ]; then
        log "apply: resume after re-exec txn=$txn"
    else
        txn_patch "stage=validating" "previous_version=${previous:-}" "progress_pct=5"
        honour_cancel_if_early
        preflight_commands
        if [ "$source" = "github" ] && [ -n "$overlay_src" ] && [ -d "$overlay_src" ]; then
            log "apply: source=github overlay=$overlay_src"
            prepare_github_overlay "$txn"
            txn_patch "signature_ok=false" "progress_pct=15"
        else
            [ -f "$pkg" ] || die E_TAR "package missing: $pkg"
            preflight_space "$pkg"
            run_validate_and_extract "$pkg" "$txn"
            local sig_ok=false
            if [ -f "$STATEDIR/staging/$txn/meta/signature_ok" ] && [ "$(cat "$STATEDIR/staging/$txn/meta/signature_ok")" = "1" ]; then
                sig_ok=true
            fi
            local target_ver target_commit
            target_ver=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8"))["version"])' "$(manifest_path "$txn")")
            target_commit=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1],encoding="utf-8")).get("repo_commit",""))' "$(manifest_path "$txn")")
            txn_patch "target_version=$target_ver" "target_commit=$target_commit" "signature_ok=$sig_ok" "progress_pct=15"
        fi

        honour_cancel_if_early
        prepare_profile_excludes "$txn"
        txn_patch "stage=backing_up" "progress_pct=25"
        honour_cancel_if_early
        build_rollback_archive "$txn"

        exec 8>>"$STATEDIR/control.lock"
        flock -x 8
        honour_cancel_if_early
        printf '%s\n' "$txn" > "$STATEDIR/maintenance.tmp"
        sync "$STATEDIR/maintenance.tmp"
        mv -f "$STATEDIR/maintenance.tmp" "$STATEDIR/maintenance"
        sync "$STATEDIR"
        txn_patch "stage=applying" "progress_pct=35"
        flock -u 8
        exec 8>&-
        if ! pause_runtime_for_update; then
            rollback_from_journal "$txn" E_BUSY "cannot quiesce service operations"
            exit 1
        fi
        if ! stop_port_consumers; then
            rollback_from_journal "$txn" E_APPLY "cannot stop UART consumers"
            exit 1
        fi
        if ! (stop_before_apply "$txn"); then
            rollback_from_journal "$txn" E_APPLY "cannot stop services before apply"
            exit 1
        fi
        install_imaging_lock
        self_reexec_before_deploy
    fi

    # Post re-exec (or if re-exec was skipped somehow). An inherited lock means
    # an earlier process took the watchdog hold — reload its value (F6).
    if [ ! -f "$IMAGING_LOCK" ]; then
        install_imaging_lock
    else
        IMAGING_HELD=1
        load_runtime_wdt_prev
    fi

    txn_patch "stage=applying" "progress_pct=40"
    # Extract already done before re-exec. Runs on the resume path too (it is
    # idempotent): the staged package must carry this board's panel port.
    if ! localize_staged_package_port "$txn"; then
        rollback_from_journal "$txn" E_APPLY "${APPLY_FAIL_REASON:-web port: package not fitted}"
        log "ERROR [E_APPLY]: panel port fit failed (${ROLLBACK_OUTCOME:-rollback attempted})"
        exit 1
    fi
    # Deploy now.
    if ! pause_runtime_for_update; then
        rollback_from_journal "$txn" E_BUSY "cannot quiesce service operations"
        exit 1
    fi
    if ! apply_deploy_items "$txn"; then
        rollback_from_journal "$txn" E_APPLY "${APPLY_FAIL_REASON:-deploy failed}"
        log "ERROR [E_APPLY]: deploy failed (${ROLLBACK_OUTCOME:-rollback attempted})"
        exit 1
    fi
    if ! stamp_runner_version_after_deploy "$txn"; then
        rollback_from_journal "$txn" E_APPLY "runner stamp failed"
        log "ERROR [E_APPLY]: runner stamp failed (${ROLLBACK_OUTCOME:-rollback attempted})"
        exit 1
    fi
    cleanup_b1_deploy_artifacts
    remove_legacy_clock_sudoers
    if ! apply_deletes "$txn"; then
        rollback_from_journal "$txn" E_APPLY "${APPLY_FAIL_REASON:-delete failed}"
        log "ERROR [E_APPLY]: delete failed (${ROLLBACK_OUTCOME:-rollback attempted})"
        exit 1
    fi
    if ! run_migrations "$txn"; then
        rollback_from_journal "$txn" E_APPLY "migrations failed"
        log "ERROR [E_APPLY]: migrations failed (${ROLLBACK_OUTCOME:-rollback attempted})"
        exit 1
    fi

    txn_patch "stage=verifying" "progress_pct=85"
    if ! restart_services_and_health "$txn"; then
        rollback_from_journal "$txn" E_HEALTH "${HEALTH_FAIL_REASON:-health gate failed}"
        log "ERROR [E_HEALTH]: health gate failed (${ROLLBACK_OUTCOME:-rollback attempted}): ${HEALTH_FAIL_REASON:-}"
        exit 1
    fi

    if ! queue_runtime_after_update; then
        rollback_from_journal "$txn" E_APPLY "runtime activation could not be queued"
        exit 1
    fi
    txn_patch "stage=committing" "progress_pct=95"
    commit_markers "$txn"
    txn_patch "stage=done" "result=success" "progress_pct=100" "error_code=null" \
        "error_message=null" "finished_at=$(utc_now)"
    cleanup_imaging_lock
    sync
    rm -f "$STATEDIR/maintenance"
    log "DONE: update applied successfully txn=$txn"
    exit 0
}

# Systemd opts in only for boot; normal apply/reclaim/verify do not start a
# conflicting boot service. PID 1 publishes the candidate only after this
# process exits successfully. A failed or killed process cannot release writers.
boot_admission() {
    python3 -I -c 'import sys; sys.path.insert(0,sys.argv.pop(1)); from lib.boot_admission import main; sys.exit(main(sys.argv[1:]))' \
        "$(dirname "$(dirname "$VALIDATE_PY")")" "$STATEDIR" "$IMAGING_LOCK" "$@"
}

cmd_recover() {
    local strict="${SA02M_BOOT_WRITER_GATE:-0}" before BOOT_VERIFY_QUEUED=0
    if [ "$strict" = 1 ]; then
        # Reject untrusted path types/owners before ensure_dirs chmods them or
        # the lockfile is opened. Re-read under lock for the actual decision.
        boot_admission before >/dev/null
    fi
    ensure_dirs
    migrate_legacy_state
    acquire_lock
    if [ "$strict" = 1 ]; then
        before=$(boot_admission before)
    fi
    if ! txn_exists; then
        log "recover: no transaction — no-op"
    else
        RUNNER_CONTEXT=boot
        recover_transaction
    fi
    if [ "$strict" = 1 ]; then
        local outcome
        outcome=$(boot_admission after "$before" "${BOOT_VERIFY_QUEUED:-0}")
        (umask 077; set -C; printf '%s\n' "$outcome" > "${SA02M_BOOT_CANDIDATE:-/run/sa02m-boot-writers.candidate}")
    fi
    exit 0
}

# `runner reclaim` — the same recovery at RUNTIME, for a transaction whose
# runner is gone while the board never rebooted: a recover killed by its own
# timeout mid-rollback (bench 1.135, 2026-09-23) leaves stage=rolling_back,
# the imaging lock and the hardware watchdog at 0 until the next boot. Refuses
# to touch anything while a runner holds the lock. Outside boot context the
# rollback restarts its sets as usual (the web stack is up) and a complete
# verifying/committing tree is handed to sa02m-update-verify.service, which
# runs at once. Field entry point: scripts/sa02m-update-remedy.sh.
cmd_reclaim() {
    ensure_dirs
    if ! try_lock; then
        # Distinct exit code: the remedy script must STOP here (it would
        # otherwise arm the watchdog and start the flasher under a live runner
        # that took the lock after its own liveness check).
        log "reclaim: an update runner holds $LOCKFILE — refused (rc 3)"
        exit 3
    fi
    if ! txn_exists; then
        if [ -f "$IMAGING_LOCK" ]; then
            log "reclaim: leftover imaging lock with no transaction — clearing"
            load_runtime_wdt_prev
            IMAGING_HELD=1
            cleanup_imaging_lock || true
        else
            log "reclaim: nothing to reclaim (no transaction)"
        fi
        exit 0
    fi
    RUNNER_CONTEXT=runtime
    recover_transaction
    exit 0
}

# Shared by cmd_recover (boot) and cmd_reclaim (runtime); RUNNER_CONTEXT tells
# restart_after_rollback whether restarts can complete.
recover_transaction() {
    local stage txn
    stage=$(txn_get stage)
    txn=$(txn_get id)
    log "recover: stage=$stage txn=$txn context=${RUNNER_CONTEXT:-runtime}"
    if [ "$(txn_get operation)" = factory_reset ]; then
        case "$stage" in
            done|rolled_back|cancelled|idle) return 0 ;;
            *) log "E_RECOVERY_REQUIRED: factory reset journal requires explicit root recovery; OTA journal unchanged"; return 1 ;;
        esac
    fi
    # Recovery inherits the previous runner's watchdog hold. An early guard or
    # queue refusal must restore it through on_exit while retaining the journal.
    load_runtime_wdt_prev
    case "$stage" in
        backing_up|applying|verifying|committing|rolling_back)
            if [ -f "$IMAGING_LOCK" ]; then IMAGING_HELD=1; fi
            guard_boot_port_consumers || return 1
            acquire_port_maintenance || { log "ERROR: recovery blocked by UART operation/coordinator; journal retained"; return 1; } ;;
    esac

    case "$stage" in
        uploaded|validating|cancelled)
            local witness=null
            if [ "${SA02M_BOOT_WRITER_GATE:-0}" = 1 ]; then
                # Preserve conflicting residue; never prove safety by deleting it.
                witness=$(boot_admission witness recovered-before-deploy) || return 1
            fi
            wipe_incoming_staging
            txn_patch "predeploy_failure=$witness" "stage=error" "result=failed" "error_code=E_POWER" \
                "error_message=power loss before apply" "finished_at=$(utc_now)"
            ;;
        backing_up)
            local archive
            archive=$(txn_get rollback_archive)
            if [ -n "$archive" ] && [ -f "$archive" ]; then
                rollback_from_journal "$txn" E_POWER "power loss during backup"
            else
                txn_patch "stage=error" "result=failed" "error_code=E_POWER" \
                    "error_message=power loss during backup" "finished_at=$(utc_now)"
                cleanup_imaging_lock || true
            fi
            ;;
        applying)
            install_imaging_lock || true
            rollback_from_journal "$txn" E_POWER "power loss during apply (deploy incomplete)"
            ;;
        verifying|committing)
            # Deploy finished (files on disk) but the health gate never
            # completed — the runner died (SIGKILL, power loss, hard reset).
            # A COMPLETE tree is never rolled back here: this unit is ordered
            # Before=nginx fcgiwrap, so every restart/reload job the health
            # path would queue on them can only time out, `units_active` would
            # then find nginx down, and a good update would be rolled back
            # after ≈3–4 min without web (field incident 2026-09-23 — six
            # Skolkovo boards). The health gate runs instead from
            # sa02m-update-verify.service, ordered AFTER the web stack
            # (schedule_boot_verify); only a real failure there rolls back.
            install_imaging_lock || true
            if [ -n "$txn" ] && [ -f "$(manifest_path "$txn")" ]; then
                local files_done files_total ver_got ver_want
                files_done=$(txn_get files_done)
                files_total=$(txn_get files_total)
                ver_want=$(txn_get target_version)
                ver_got=$(tr -d '\r' <"$VERSION_FILE" 2>/dev/null | grep -E '^[0-9]+(\.[0-9]+){1,3}$' | head -1 || true)
                if [ -n "$files_total" ] && [ "$files_total" -gt 0 ] 2>/dev/null \
                    && [ "$files_done" = "$files_total" ] \
                    && [ -n "$ver_want" ] && [ "$ver_got" = "$ver_want" ]; then
                    log "recover: $stage with deploy complete ($files_done/$files_total, VERSION=$ver_got) - post-boot verification"
                    if [ "${RUNNER_CONTEXT:-}" != boot ]; then
                        # At RUNTIME (reclaim) nothing restarted the daemons
                        # after the deploy — the dead runner never reached
                        # its restart sets — so old code is still in memory.
                        # Run the same sets the apply would have (fcgiwrap,
                        # nginx -t + reload, restart[] …) before the health
                        # gate; at boot every unit already started from the
                        # deployed tree and this must stay off (R1/R9).
                        if ! services_restart_sets "$txn"; then
                            log "recover: restart sets failed at runtime - rollback"
                            rollback_from_journal "$txn" E_HEALTH "${HEALTH_FAIL_REASON:-restart sets failed}"
                            return 0
                        fi
                    fi
                    schedule_boot_verify "$txn"
                else
                    log "recover: $stage incomplete (done=$files_done total=$files_total ver=$ver_got want=$ver_want) - rollback"
                    rollback_from_journal "$txn" E_POWER "power loss during $stage (deploy incomplete: $files_done/$files_total, VERSION=$ver_got)"
                fi
            else
                rollback_from_journal "$txn" E_POWER "power loss during $stage (manifest missing)"
            fi
            ;;
        rolling_back)
            if [ "$(txn_get port_restore_pending)" = true ]; then
                systemctl start --no-block sa02m-update-verify.service || return 1
                BOOT_VERIFY_QUEUED=1
                return 0
            fi
            install_imaging_lock || true
            rollback_from_journal "$txn" E_POWER "power loss during rollback"
            ;;
        done|rolled_back)
            # A crash after the terminal journal write may precede marker cleanup.
            rm -f "$STATEDIR/maintenance"
            sync "$STATEDIR"
            log "recover: terminal transaction cleanup for stage=$stage"
            cleanup_imaging_lock || true
            ;;
        error|idle)
            log "recover: no-op for stage=$stage"
            cleanup_imaging_lock || true
            ;;
        *)
            log "recover: unknown stage=$stage — mark E_POWER"
            txn_patch "stage=error" "result=failed" "error_code=E_POWER" \
                "error_message=unknown stage after power loss" "finished_at=$(utc_now)"
            cleanup_imaging_lock || true
            ;;
    esac
    return 0
}

# Hand a complete-but-unverified tree to sa02m-update-verify.service (static;
# After=nginx fcgiwrap sa02m-devices-api). Fallback on an older tree without
# the unit file: a transient unit with the same ordering — enqueued with
# --no-block, because its start job waits for nginx, whose start job waits for
# THIS unit (recover is Before=nginx): a blocking systemd-run could only time
# out here. When neither can be scheduled the transaction is LEFT at verifying
# — the next boot retries and the panel reports it stale (lib_web_update.sh)
# — never rolled back.
schedule_boot_verify() {
    local txn=$1 unit="sa02m-update-verify-${txn:0:8}"
    txn_patch "stage=verifying" "progress_pct=85" "boot_verify_pending=true"
    if _systemctl_bounded 30 start --no-block sa02m-update-verify.service; then
        BOOT_VERIFY_QUEUED=1
        log "recover: sa02m-update-verify.service scheduled (runs after nginx/fcgiwrap)"
        return 0
    fi
    log "recover: sa02m-update-verify.service unavailable - trying a transient unit $unit"
    if command -v systemd-run >/dev/null 2>&1 \
        && timeout 30 systemd-run --unit="$unit" --collect --quiet --no-block \
            -p After=nginx.service -p After=fcgiwrap.service -p After=sa02m-devices-api.service \
            --setenv=SA02M_UPDATE_STATEDIR="$STATEDIR" "$RUNNER_BIN_DST" verify; then
        BOOT_VERIFY_QUEUED=1
        log "recover: transient unit $unit scheduled"
        return 0
    fi
    cleanup_imaging_lock || true
    log "ERROR [E_CMD]: cannot schedule post-boot verification — stage left at verifying (next boot retries; the panel reports the transaction as stale)"
    return 0
}

# `runner verify` — the health gate after boot, from sa02m-update-verify.service
# (After=nginx fcgiwrap). Idempotent: a second run on a terminal stage is a
# no-op; a power loss mid-verify leaves `verifying` and the next boot repeats
# recover → verify. No restart sets: every unit already started from the
# deployed tree; enable[] + tmpfiles are the two things a boot does not do.
cmd_verify() {
    ensure_dirs
    acquire_lock 60

    if ! txn_exists; then
        log "verify: no transaction — no-op"
        exit 0
    fi
    local stage txn
    stage=$(txn_get stage)
    txn=$(txn_get id)
    case "$stage" in
        rolling_back|verifying|committing) ;;
        *)
            log "verify: stage=$stage — no-op"
            exit 0
            ;;
    esac
    load_runtime_wdt_prev
    if [ -f "$IMAGING_LOCK" ]; then IMAGING_HELD=1; fi
    if [ "$stage" = rolling_back ]; then
        [ "$(txn_get port_restore_pending)" = true ] || return 1
        if txn_has_key port_services; then
            acquire_port_maintenance || return 1
            restore_port_consumers || return 1
        fi
        queue_runtime_after_update || { log "verify: restored runtime activation queue refused; rollback pending"; return 1; }
        txn_patch "stage=rolled_back" "result=rolled_back" "port_restore_pending=false" "finished_at=$(utc_now)"
        rm -f "$STATEDIR/maintenance"
        cleanup_imaging_lock || true
        return 0
    fi
    if [ -z "$txn" ] || [ ! -f "$(manifest_path "$txn")" ]; then
        log "ERROR [E_INTERNAL]: verify: manifest missing for txn=$txn — stage left at $stage (the panel reports it stale; a reboot retries)"
        exit 1
    fi
    acquire_port_maintenance || { log "ERROR: verification blocked by UART operation/coordinator; journal retained"; exit 1; }
    restore_port_consumers || { log "ERROR: UART services not restored; journal retained"; exit 1; }
    log "verify: post-boot verification txn=$txn stage=$stage"
    if [ "$IMAGING_HELD" != 1 ]; then install_imaging_lock; fi
    txn_patch "stage=verifying" "boot_verify_pending=false"
    # Both steps can fail (a dead manifest read — round 4); at top level under
    # set -e an unchecked failure would kill verify mid-way (stage frozen at
    # verifying) instead of deciding. Either one is a health failure.
    if ! services_enable_and_tmpfiles "$txn" || ! health_check "$txn"; then
        rollback_from_journal "$txn" E_HEALTH "${HEALTH_FAIL_REASON:-health gate failed}"
        log "ERROR [E_HEALTH]: post-boot health failed (${ROLLBACK_OUTCOME:-rollback attempted}): ${HEALTH_FAIL_REASON:-}"
        exit 1
    fi
    if ! queue_runtime_after_update; then
        rollback_from_journal "$txn" E_APPLY "runtime activation could not be queued"
        exit 1
    fi
    txn_patch "stage=committing" "progress_pct=95"
    commit_markers "$txn"
    txn_patch "stage=done" "result=success" "progress_pct=100" "error_code=null" \
        "error_message=null" "finished_at=$(utc_now)"
    cleanup_imaging_lock
    sync
    rm -f "$STATEDIR/maintenance"
    log "DONE: update verified after boot txn=$txn"
    exit 0
}

# Trap: never leave the runtime watchdog held off if we held the lock.
on_exit() {
    local ec=$?
    if [ "$IMAGING_HELD" = "1" ] && [ "$ec" -ne 0 ]; then
        # Failed mid-apply: keep the imaging lock only if still rolling (the
        # next boot / `reclaim` finishes); otherwise clear. Either way the
        # hardware watchdog goes back: recover's own TimeoutStartSec SIGTERMed a
        # rollback on bench 1.135 (2026-09-23) and the board then ran with the
        # watchdog held at 0 until someone noticed.
        local stage
        stage=$(txn_get stage 2>/dev/null || echo error)
        case "$stage" in
            backing_up|applying|verifying|rolling_back|committing)
                restore_runtime_wdt
                log "exit $ec at stage=$stage: imaging lock kept for recover/reclaim; runtime watchdog $WDT_RESTORE_MSG"
                ;;
            *) cleanup_imaging_lock || true ;;
        esac
    fi
}
trap on_exit EXIT
# A SIGTERM (systemd's TimeoutStartSec, a `systemctl stop`) becomes an exit so
# the EXIT trap above runs; bash would otherwise die without it.
trap 'exit 143' INT TERM

case "$CMD" in
    apply) cmd_apply ;;
    recover) cmd_recover ;;
    verify) cmd_verify ;;
    reclaim) cmd_reclaim ;;
    capabilities) printf '%s\n' '{"control_v1":true,"port_maintenance_v1":true}' ;;
    version) printf '%s\n' "$UPDATER_VERSION" ;;
    *)
        echo "usage: $0 apply|recover|verify|reclaim|version" >&2
        exit 2
        ;;
esac
