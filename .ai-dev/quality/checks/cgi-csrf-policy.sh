#!/usr/bin/env bash
# cgi-csrf-policy — SET-WIDE static gate for docs/decisions/selective-csrf-policy.md:
# every session-authed CGI that runs a root helper or mutates state is POST-only
# and checks X-SA02M-CSRF (web_csrf_validate / web_csrf_require) BEFORE the
# mutation. Audit 2026-09-16 (M2) found two endpoints outside the policy —
# mqtt_scan.cgi (root bus scanner on POST AND GET, no token) and
# web_update_check.cgi (root update check on POST and on GET ?force=1, no
# token) — while the threat model said the class «держится (1.0.5.72)» and the
# only mechanical row (web-update-csrf-contract) covered ONE endpoint. This gate
# makes the claim set-wide and keeps it true: a NEW mutating CGI cannot pass the
# registry without the token.
#
# LEDGER (the one home for the inventory — decided per file, not discovered):
#   MUTATING        cgi|anchor  — the anchor is a literal on the MUTATING line
#                   (the sudo / mosquitto_pub / I2C write / upload receive);
#   READ_ONLY_SUDO  cgi|reason  — invokes sudo but only reads (no token needed);
#   EXCEPTIONS      cgi|reason  — documented policy exception (logout);
#   EXCLUDED        cgi|reason  — not session-authed / not an endpoint of the class.
#   DAEMON_MUTATING file|scope-def|dispatch-ERE — the two HTTP daemons behind
#                   nginx (1.0.6.65, audit 2026-09-24 M3): the flasher's
#                   `_dispatch` and devices-api's `do_POST` hold ONE rule («every
#                   POST needs X-SA02M-CSRF») as one `check_csrf(` CALL. The pin
#                   is GENERIC, not anchored on one route: inside the scope (the
#                   def line to the next def at the same or a lower indent) the
#                   csrf call must exist, and EVERY live line matching the row's
#                   dispatch ERE (a POST route test, a handler call, a body
#                   read) must come AFTER it — a new route added above the gate,
#                   or an existing one moved above it, FAILS naming the line
#                   (review B3, 1.0.6.65: the first cut pinned one literal
#                   route and stayed ALL OK on both mutations). >= 1 dispatch
#                   line after the call (non-vacuity). Paths are
#                   repo-root-relative, Python `#` comments blanked by the same
#                   lib_check.sh stripper; the import line (`import check_csrf`)
#                   carries no paren and cannot satisfy the call pin. Floor
#                   DAEMON_FLOOR rows. The ERE is per daemon (its own routing
#                   idiom) and is the thing to widen when a daemon grows a new
#                   dispatch shape. Refusal transport on the daemons is HTTP
#                   200 + the same E_CSRF body (decision «Демоны»); the
#                   behavioural half is the daemon-csrf-behaviour row.
#
# PINS per MUTATING row, read COMMENT-STRIPPED via lib_check.sh (capture, then
# match — never `| grep -q`, trap 1 of lib_check.sh):
#   (i)   >=1 live web_csrf_(validate|require) line;
#   (ii)  >=1 live REQUEST_METHOD line (the POST-only half);
#   (iii) the FIRST live csrf line precedes the anchor line (token before the
#         mutation — the web-update-csrf-contract ordering shape, set-wide);
#   (iv)  the anchor literal matches EXACTLY ONE live line — a moved or
#         duplicated anchor FAILS naming the file (re-anchor consciously).
# OPEN-WORLD SWEEP: every *.cgi in the directory whose live text carries a
# trigger token — a `sudo` word (also inside a python list: ["sudo", …]),
# mosquitto_pub, systemctl start|stop|restart|reload|enable|disable|mask|unmask,
# a redirect or tee into /etc/, or the hw_set.cgi write primitives
# sa02m_hw_i2c_write_channel_web / sa02m_hw_gpio_write_channel — must be in
# MUTATING, READ_ONLY_SUDO or EXCEPTIONS; a hit outside the ledger FAILS
# («new mutating CGI <x> is not in the CSRF ledger»).
# NON-VACUITY: a ledger row naming an absent file FAILS; MUTATING floor 28,
# READ_ONLY_SUDO floor 3; an empty *.cgi sweep FAILS; lib_check.sh absent FAILS.
#
# WHAT IT DOES NOT PROVE: that the POST branch is the ONLY branch reaching the
# anchor — a static ordering pin cannot see control flow. That is the
# behavioural row's job (cgi-csrf-behaviour, scripts/dev/test-cgi-csrf-behaviour.sh)
# for the two fixed endpoints, and reading for the rest. Also: a mutation through
# a primitive not in the trigger set is caught only by review (the ledger lists
# mutators by declaration, the sweep by the known primitives).
# OVERLAP: web-update-csrf-contract stays — its region check (csrf BETWEEN the
# legacy-OTA marker and the launch) is stricter than the anchor ordering here.
#
# PROVEN RED (2026-09-17, 1.0.6.49): against the 1.0.6.48 cgi-bin (git archive
# origin/main, CGI_DIR=<copy>) exactly two rows FAIL — mqtt_scan.cgi («no live
# web_csrf_validate/require line — the mutation at line 66 runs without the
# token») and web_update_check.cgi (same, mutation at line 25); the other 23
# MUTATING rows ok, sweep 28/42 all ledgered. GREEN on the fixed tree (25/25).
# Comment-out cases (mqtt_scan / web_update_check / services_ctrl csrf lines)
# registered in comment-mutation-proof.
# PROVEN RED again (2026-09-28, 1.0.6.65) for the DAEMON ledger: on the 1.0.6.56
# daemons both rows FAIL (no live check_csrf( call in the scope); GREEN with
# the gates in. Generic pin (2026-09-29, review B3): on copies of 5d898efa's
# daemons, M1a (a `/flash` POST route inserted above the gate in service.py)
# and M1b (the widgets/add block moved above check_csrf( in api.py) each FAIL
# naming the moved line; both stayed ALL OK under the first cut's literal
# anchor. Cases (`check_csrf(` in service.py and api.py) registered in
# comment-mutation-proof.
# RE-ANCHORED 2026-10-21 (1.0.7.5, UPD-01..03): the four update/reset rows moved
# from their sudo/nohup lines to the controller calls; on that tree the old
# ledger was RED exactly as the pins promise — 4 anchors matching 0 live lines
# and the sweep at 29/48 < floor 31 (the three lib-calling CGIs carried no
# trigger token until web_update_control joined TRIGGER_ERE). Case
# `web_csrf_require` in web_update_cancel.cgi registered in comment-mutation-proof.
#
# Run: bash .ai-dev/quality/checks/cgi-csrf-policy.sh
#      CGI_DIR=<dir> judges another copy of cgi-bin (the RED run).
set -uo pipefail
cd "$(dirname "${BASH_SOURCE[0]}")/../../.." || exit 1
[ -r .ai-dev/quality/checks/lib_check.sh ] || { echo "cgi-csrf-policy: FAIL — lib_check.sh absent"; exit 1; }
# shellcheck source=.ai-dev/quality/checks/lib_check.sh
. .ai-dev/quality/checks/lib_check.sh

CGI_DIR="${CGI_DIR:-www/network_config/cgi-bin}"
fails=0
ok()  { printf 'cgi-csrf-policy: ok    %s\n' "$*"; }
bad() { printf 'cgi-csrf-policy: FAIL  %s\n' "$*"; fails=$((fails + 1)); }

# ── the ledger ──────────────────────────────────────────────────────────────
MUTATING='
apply.cgi|sudo -n /usr/local/sbin/sa02m-iface-conf-write.sh "$conf"
cloud.cgi|sudo -n "$CLOUD_TRIGGER" pair
cmd_exec.cgi|sudo -n -u root "$HELPER"
cpu_profile.cgi|sudo -n "$CTL" set "$PROFILE"
gateway_config.cgi|sudo /usr/local/sbin/sa02m-gateway-config-apply.sh
gateway_ctrl.cgi|sudo /usr/bin/systemctl "$1" sa02m-serial-gateway
hw_set.cgi|sa02m_hw_i2c_write_channel_web "$CH" "$VAL"
kernel_ctrl.cgi|sudo -n "$CTL" set "$PROFILE"
mplc_project_deploy.cgi|sudo -n "$HELPER" --submit
mqtt_config.cgi|sudo /usr/local/sbin/sa02m-mqtt-config-apply.sh
mqtt_ctrl.cgi|sudo -n '"'"'$CTL'"'"' '"'"'$_act'"'"' mqtt-bridge
mqtt_scan.cgi|sudo /usr/bin/python3 "$SCAN_PY"
mqtt_set.cgi|timeout 5 mosquitto_pub
wb_dali.cgi|peer.sendall(wire)
wb_scenes.cgi|peer.sendall(json.dumps
mqtt_tcp_probe.cgi|timeout -k 1 "$PROBE_BUDGET_S" python3 -
reboot.cgi|sudo -n /usr/local/sbin/sa02m-web-reboot.sh
restart.cgi|sudo -n /usr/local/sbin/sa02m-web-restart-services.sh
sa02m_alice_api.cgi|sudo -n /usr/local/sbin/sa02m-alice-web-trigger.sh "$ACTION"
sa02m_homeconnect_api.cgi|TRIG_OUT=$(timeout 11 sudo -n /usr/local/sbin/sa02m-homeconnect-web-trigger.sh "$VERB" 2>/dev/null) || TRIG_RC=$?
sa02m_homekit_api.cgi|TRIG_OUT=$(timeout 11 sudo -n /usr/local/sbin/sa02m-homekit-web-trigger.sh "$VERB" 2>/dev/null) || TRIG_RC=$?
services_ctrl.cgi|nohup sudo -n "$CTL" "$ACTION" "$SID"
storage_format_set.cgi|sudo -n /usr/local/sbin/sa02m-set-storage-auto-format "$VAL"
variant.cgi|sudo /usr/local/sbin/sa02m-apply-variant.sh "$VARIANT"
web_creds.cgi|sudo -n /usr/local/sbin/sa02m-commit-web-env
web_factory_reset.cgi|sudo -n /usr/local/libexec/sa02m-update-control factory-reset SA02M-RESET true
web_update_apply.cgi|web_update_control apply "$CONFIRM"
web_update_cancel.cgi|web_update_control cancel
web_update_check.cgi|sudo -n /usr/local/sbin/sa02m-web-update-check --manual
config_archive.cgi|sudo -n /usr/local/libexec/sa02m-update-control config-archive
web_update_upload.cgi|web_update_control upload "${CONTENT_TYPE:-}" "${CONTENT_LENGTH:-}"
sa02m_agent_api.cgi|timeout 15 sudo -n /usr/local/sbin/sa02m-agent-api-ctl.sh enable
sa02m_audio_api.cgi|TRIG_OUT=$(timeout 11 sudo -n /usr/local/sbin/sa02m-audio-web-trigger.sh "$VERB" 2>/dev/null) || TRIG_RC=$?
'
# Notes on three anchors: services_ctrl.cgi runs `sudo CTL list` (a read) on
# GET at :58 BEFORE the token at :71 — the anchor is the ACTION launch, not the
# first sudo. Since 1.0.7.5 the four update/reset endpoints mutate through the
# fixed root controller: web_update_{apply,cancel,upload}.cgi call
# `web_update_control <op>` (lib_web_update_control.sh → `sudo -n
# /usr/local/libexec/sa02m-update-control`), so that lib call IS their trigger
# token (TRIGGER_ERE below) and their anchor; web_factory_reset.cgi still calls
# sudo itself (its one controller line). web_update_upload.cgi runs
# `web_update_control inspect` (a read) on its GET branch before the token; the
# mutation is the `upload` call on the POST branch after web_csrf_require.
# web_update_apply.cgi carries TWO controller calls — `apply` (the file POST
# branch) anchored here, `online` (the legacy GitHub branch) region-pinned by
# web-update-csrf-contract. cpu_profile / kernel_ctrl read `status --json` on GET;
# the anchor is the `set` on the POST branch. mqtt_tcp_probe.cgi carries no
# trigger token (www-data sockets, no sudo) so the sweep cannot discover it —
# ledgered by declaration; its "mutation" is the outbound probe launch, and it
# stays outside MUTATING_FLOOR (the sweep floor assumes triggered rows).
# sa02m_audio_api.cgi carries TWO mutators on one POST branch — the
# mosquitto_pub of a record/delete command and the sudo nudge; the anchor is
# the sudo line, and the publish sits after the same token check (read, not
# pinned: an anchor matches exactly one line). Its GET download is read-only.
READ_ONLY_SUDO='
mqtt_status.cgi|sudo -n cat /etc/sa02m_mqtt.env + sudo -n sa02m-mqtt-external-info.py: reads only, nothing written; both run only on the POST {"reveal":"password"} branch, which web_csrf_require guards (GET never reads the secret)
status.cgi|sudo -n CTL list + sudo -n rs485-stats-helper driver/inuse: reads only (dashboard poll)
web_backup.cgi|GET-only by design (refuses non-GET), streams sa02m-web-backup.sh output; the script writes only its own $TMP
'
EXCEPTIONS='
logout.cgi|self-scoped (revokes only the caller own session) — selective-csrf-policy.md §logout
'
EXCLUDED='
login.cgi|mints the session; not session-authed
index.cgi|302 redirect, no work
'
# The two HTTP daemons: repo-root path | the def line opening the gated scope |
# the generic mutation-route pattern every POST handler inside it matches (the
# csrf call must precede each match).
DAEMON_MUTATING='
opt/sa02m-flasher/sa02m_flasher/service.py|def _dispatch(|method == "POST" and (p|m)([^A-Za-z0-9_]|$)|return self\._handle_|_read_json_body\(|_extract_multipart\(
opt/sa02m-devices/sa02m_devices/api.py|def do_POST(|path (==|in|!=)[[:space:]]|path\.startswith|handle_[a-z_]+\(|_read_json\(|_handle_export\(
opt/sa02m-agent-api/sa02m_agent_api/service.py|def dispatch(|self\._route\(
'
MUTATING_FLOOR=28
READ_ONLY_FLOOR=3
DAEMON_FLOOR=3

# Trigger tokens (ERE on a comment-stripped line). The sudo form also catches
# the python-list spelling ["sudo", …] that a `sudo ` (trailing space) grep misses.
TRIGGER_ERE='(^|[^A-Za-z0-9_./-])sudo([^A-Za-z0-9_-]|$)|web_update_control([^A-Za-z0-9_]|$)|mosquitto_pub|systemctl[[:space:]]+(-n[[:space:]]+)?(start|stop|restart|reload|enable|disable|mask|unmask)([^-]|$)|>>?[[:space:]]*/etc/|tee[[:space:]]+(-a[[:space:]]+)?/etc/|sa02m_hw_i2c_write_channel_web|sa02m_hw_gpio_write_channel'

# ── helpers (capture-then-match; no early-exit pipe) ────────────────────────
rows_of() {  # $1 = ledger text → "cgi|rest" lines, blanks dropped
    printf '%s\n' "$1" | awk -F'|' 'NF >= 2 && $1 != "" { print }'
}
names_of() { rows_of "$1" | cut -d'|' -f1; }
in_list() {  # $1 = name, $2 = newline list
    case $'\n'"$2"$'\n' in *$'\n'"$1"$'\n'*) return 0 ;; *) return 1 ;; esac
}

# ── non-vacuity floors ──────────────────────────────────────────────────────
[ -d "$CGI_DIR" ] || { echo "cgi-csrf-policy: FAIL — $CGI_DIR is not a directory"; exit 1; }
all_cgis=$(cd "$CGI_DIR" && ls -- *.cgi 2>/dev/null)
n_all=$(printf '%s\n' "$all_cgis" | grep -c '\.cgi$')
[ "$n_all" -gt 0 ] || { echo "cgi-csrf-policy: FAIL — no *.cgi under $CGI_DIR (empty sweep)"; exit 1; }

n_mut=$(rows_of "$MUTATING" | grep -c .)
n_ro=$(rows_of "$READ_ONLY_SUDO" | grep -c .)
if [ "$n_mut" -ge "$MUTATING_FLOOR" ]; then ok "ledger: $n_mut MUTATING rows (floor $MUTATING_FLOOR)"
else bad "ledger: $n_mut MUTATING rows < floor $MUTATING_FLOOR — a row was dropped; deleting a mutating endpoint lowers the floor consciously"; fi
if [ "$n_ro" -ge "$READ_ONLY_FLOOR" ]; then ok "ledger: $n_ro READ_ONLY_SUDO rows (floor $READ_ONLY_FLOOR)"
else bad "ledger: $n_ro READ_ONLY_SUDO rows < floor $READ_ONLY_FLOOR"; fi

for ledger in MUTATING READ_ONLY_SUDO EXCEPTIONS EXCLUDED; do
    while IFS= read -r name; do
        [ -n "$name" ] || continue
        [ -f "$CGI_DIR/$name" ] || bad "$ledger row names an absent file: $name (a deleted endpoint is removed from the ledger consciously)"
    done <<<"$(names_of "${!ledger}")"
done

# ── pins per MUTATING row ───────────────────────────────────────────────────
while IFS='|' read -r name anchor; do
    [ -n "$name" ] || continue
    f="$CGI_DIR/$name"
    [ -f "$f" ] || continue   # already reported above
    text=$(stripped_text "$f")
    [ -n "$text" ] || { bad "$name: empty after comment-stripping — nothing to pin"; continue; }

    # (iv) the anchor: exactly one live line
    anchor_hits=$(grep -nF -- "$anchor" <<<"$text")
    n_anchor=$(printf '%s\n' "$anchor_hits" | grep -c .)
    if [ "$n_anchor" -ne 1 ]; then
        bad "$name: mutation anchor '$anchor' matches $n_anchor live line(s), expected exactly 1 — re-anchor this ledger row consciously"
        continue
    fi
    anchor_ln=${anchor_hits%%:*}

    # (i) a live csrf line, (ii) a live REQUEST_METHOD line
    csrf_hits=$(grep -nE 'web_csrf_(validate|require)' <<<"$text")
    n_csrf=$(printf '%s\n' "$csrf_hits" | grep -c .)
    n_method=$(grep -cE 'REQUEST_METHOD' <<<"$text")
    if [ "$n_csrf" -eq 0 ]; then
        bad "$name: no live web_csrf_validate/require line — the mutation at line $anchor_ln runs without the X-SA02M-CSRF token (policy: selective-csrf-policy.md)"
        continue
    fi
    if [ "$n_method" -eq 0 ]; then
        bad "$name: no live REQUEST_METHOD line — the endpoint is not method-gated (POST-only is half the policy)"
        continue
    fi
    # (iii) token before the mutation
    first_csrf=${csrf_hits%%$'\n'*}; first_csrf=${first_csrf%%:*}
    if [ "$first_csrf" -lt "$anchor_ln" ]; then
        ok "$name: csrf check at line $first_csrf precedes the mutation at line $anchor_ln; REQUEST_METHOD gated"
    else
        bad "$name: first live csrf check at line $first_csrf is NOT before the mutation at line $anchor_ln"
    fi
done <<<"$(rows_of "$MUTATING")"

# ── pins per DAEMON_MUTATING row ────────────────────────────────────────────
n_daemon=$(rows_of "$DAEMON_MUTATING" | grep -c .)
if [ "$n_daemon" -ge "$DAEMON_FLOOR" ]; then ok "ledger: $n_daemon DAEMON_MUTATING rows (floor $DAEMON_FLOOR)"
else bad "ledger: $n_daemon DAEMON_MUTATING rows < floor $DAEMON_FLOOR — a daemon row was dropped"; fi
while IFS='|' read -r file scope ere; do
    [ -n "$file" ] || continue
    [ -f "$file" ] || { bad "DAEMON row names an absent file: $file"; continue; }
    text=$(stripped_text "$file")
    [ -n "$text" ] || { bad "$file: empty after comment-stripping — nothing to pin"; continue; }
    scope_hits=$(grep -nF -- "$scope" <<<"$text")
    n_scope=$(printf '%s\n' "$scope_hits" | grep -c .)
    if [ "$n_scope" -ne 1 ]; then
        bad "$file: scope '$scope' matches $n_scope live line(s), expected exactly 1 — re-anchor this DAEMON row consciously"
        continue
    fi
    scope_ln=${scope_hits%%:*}
    # Scope end: the next live `def` at the same or a lower indent (or EOF).
    scope_end=$(awk -v s="$scope_ln" '
        NR == s { match($0, /^[[:space:]]*/); ind = RLENGTH; next }
        NR > s && /^[[:space:]]*def[[:space:]]/ { match($0, /^[[:space:]]*/); if (RLENGTH <= ind) { print NR; found = 1; exit } }
        END { if (!found) print NR + 1 }
    ' <<<"$text")
    in_scope=$(awk -v s="$scope_ln" -v e="$scope_end" 'NR > s && NR < e { printf "%d:%s\n", NR, $0 }' <<<"$text")
    csrf_hit=$(grep -E '^[0-9]+:.*check_csrf\(' <<<"$in_scope")
    if [ -z "$csrf_hit" ]; then
        bad "$file: no live check_csrf( call inside $scope (lines $scope_ln-$((scope_end - 1))) — a daemon POST runs without the X-SA02M-CSRF token (policy: selective-csrf-policy.md «Демоны»)"
        continue
    fi
    csrf_ln=${csrf_hit%%:*}
    dispatch=$(grep -E "^[0-9]+:.*($ere)" <<<"$in_scope")
    n_before=0; n_after=0
    while IFS= read -r d; do
        [ -n "$d" ] || continue
        ln=${d%%:*}
        if [ "$ln" -lt "$csrf_ln" ]; then
            n_before=$((n_before + 1))
            bad "$file: line $ln dispatches before the check_csrf( call at line $csrf_ln — '${d#*:}' (a route/handler/body read above the gate runs without the token)"
        else
            n_after=$((n_after + 1))
        fi
    done <<<"$dispatch"
    if [ "$n_after" -eq 0 ]; then
        bad "$file: no dispatch line matches the row's ERE after the check_csrf( call — the ERE stopped seeing the routes (non-vacuity)"
    elif [ "$n_before" -eq 0 ]; then
        ok "$file: check_csrf( call at line $csrf_ln precedes all $n_after dispatch lines of $scope"
    fi
done <<<"$(rows_of "$DAEMON_MUTATING")"

# ── open-world sweep ────────────────────────────────────────────────────────
ledgered=$(printf '%s\n%s\n%s\n' "$(names_of "$MUTATING")" "$(names_of "$READ_ONLY_SUDO")" "$(names_of "$EXCEPTIONS")")
n_hits=0
while IFS= read -r name; do
    [ -n "$name" ] || continue
    text=$(stripped_text "$CGI_DIR/$name")
    hits=$(grep -nE "$TRIGGER_ERE" <<<"$text")
    [ -n "$hits" ] || continue
    n_hits=$((n_hits + 1))
    if in_list "$name" "$ledgered"; then
        continue
    fi
    first=${hits%%$'\n'*}
    bad "new mutating CGI $name is not in the CSRF ledger — trigger at line ${first%%:*}: ${first#*:} (add a MUTATING row with its anchor, or a READ_ONLY_SUDO/EXCEPTIONS row with the reason)"
done <<<"$all_cgis"
if [ "$n_hits" -ge "$((MUTATING_FLOOR + READ_ONLY_FLOOR))" ]; then
    ok "sweep: $n_all CGIs read, $n_hits carry a trigger token, all ledgered"
else
    bad "sweep: only $n_hits of $n_all CGIs carry a trigger token (floor $((MUTATING_FLOOR + READ_ONLY_FLOOR))) — the trigger set or the stripping stopped seeing the files"
fi

echo
if [ "$fails" -eq 0 ]; then
    echo "cgi-csrf-policy: ALL OK — $n_mut mutating CGIs are POST-only + token-before-mutation; $n_ro read-only sudo, 1 exception, ledgered; $n_daemon daemons gate every POST on the token"
    exit 0
fi
echo "cgi-csrf-policy: $fails FAILURE(S)"
exit 1
