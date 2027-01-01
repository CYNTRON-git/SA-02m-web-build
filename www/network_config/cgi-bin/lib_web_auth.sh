#!/bin/bash
# Безопасное чтение/запись /etc/sa02m_web.env (без command substitution при source).
# Используется CGI и sa02m-commit-web-env / sa02m-repair-web-env.

# ── Server-side sessions ────────────────────────────────────────────────────
# Replaces the former fixed token `cyntron_session` (identical on every device,
# committed → any LAN client could forge the cookie). A login now mints a random
# token stored server-side with an expiry; every endpoint validates the cookie
# against that store; logout / password change revoke it. Fail CLOSED: if the
# store is unreadable or the token is absent/expired, access is denied.
SA02M_SESSION_DIR="${SA02M_SESSION_DIR:-/run/sa02m-web-sessions}"
SA02M_SESSION_TTL="${SA02M_SESSION_TTL:-864000}"   # 10 days, matches the cookie Max-Age

web_session__ensure_dir() {
    # Idempotent + SELF-HEALING: enforce the intended ownership/perms on EVERY
    # call, not only on first creation. setgid + group-accessible — the
    # sa02m-flasher daemon runs in the www-data group and reads the session files
    # by group, so the dir must be traversable by the group (2750) and files
    # group-readable (640, see web_session_create). If any other path created it
    # weaker (a stale tmpfiles spec once created it 0700 → daemon 401), a dir the
    # daemon cannot traverse is not correctable by a first-creation-only check;
    # so this is the single source of truth for the perms and re-applies them
    # each call. Best-effort: a chgrp/chmod failure must NEVER break login, so
    # each is guarded — only an unwritable mkdir (no dir at all) fails closed.
    mkdir -p "$SA02M_SESSION_DIR" 2>/dev/null || return 1
    chgrp www-data "$SA02M_SESSION_DIR" 2>/dev/null || true
    chmod 2750 "$SA02M_SESSION_DIR" 2>/dev/null || true
    return 0
}

# Lock the session directory inode, shared by login/renewal and exclusive
# during credential changes. It survives replacement of the credentials.
# Keep fd 9 only for the calling CGI (or a short renewal subshell).
web_session_lock() {
    [ -d "$SA02M_SESSION_DIR" ] && [ ! -L "$SA02M_SESSION_DIR" ] || return 1
    exec 9< "$SA02M_SESSION_DIR" || return 1
    if command -v flock >/dev/null 2>&1; then
        flock "$1" -w 8 9
    else
        python3 -I -c 'import fcntl, signal, sys
signal.alarm(8)
fcntl.flock(9, fcntl.LOCK_SH if sys.argv[1] == "-s" else fcntl.LOCK_EX)' "$1"
    fi
}

# sha256 of the token. The session file is named by this hash — never the raw
# token — so listing the store never reveals a live token, and it MUST match the
# flasher daemon (opt/sa02m-flasher/sa02m_flasher/auth.py) and the login layer.
web_session__hash() {
    printf '%s' "$1" | sha256sum 2>/dev/null | cut -d' ' -f1
}

# Print a fresh 32-byte hex token to stdout (nothing else).
web_session__gen_token() {
    if [ -r /dev/urandom ]; then
        head -c 32 /dev/urandom | od -An -tx1 | tr -d ' \n'
    else
        # Fallback — still unpredictable enough for a LAN device, but urandom is
        # expected to exist on the target.
        printf '%s%s%s' "$$" "$(date +%s%N 2>/dev/null)" "$RANDOM" | sha256sum | cut -d' ' -f1
    fi
}

# Extract the session_token value from the Cookie header (hex only).
web_session__cookie_token() {
    local c="${HTTP_COOKIE:-}"
    [[ "$c" =~ session_token=([a-f0-9]{32,128}) ]] || return 1
    printf '%s' "${BASH_REMATCH[1]}"
}

# Create a session, print its token. Returns 1 if the store cannot be written.
# File name = sha256(token); content = "<expiry_epoch> <user>" — the daemon reads
# the expiry from the content, and the file is group-readable (640) so it can.
# Also mints a CSRF token file (<hash>.csrf) for mutating POSTs (plan §2.10 / §6.1).
web_session_create() {
    web_session__ensure_dir || return 1
    local tok hash f exp user
    tok=$(web_session__gen_token)
    [ -n "$tok" ] || return 1
    hash=$(web_session__hash "$tok")
    [ -n "$hash" ] || return 1
    exp=$(( $(date +%s 2>/dev/null) + SA02M_SESSION_TTL ))
    user="${1:-${SA02M_WEB_USER:-admin}}"
    f="$SA02M_SESSION_DIR/$hash"
    ( umask 027; printf '%s %s\n' "$exp" "$user" > "$f" ) 2>/dev/null || return 1
    web_csrf_create_for_hash "$hash" >/dev/null || true
    printf '%s' "$tok"
}

# ── CSRF (X-SA02M-CSRF) ─────────────────────────────────────────────────────
# Token file: /run/sa02m-web-sessions/<sha256(session_token)>.csrf
# UI sends the value in the X-SA02M-CSRF request header (and may mirror it in a
# non-HttpOnly cookie set at login for JS read).

web_csrf__path_for_hash() {
    printf '%s/%s.csrf' "$SA02M_SESSION_DIR" "$1"
}

# Write a fresh CSRF token for session hash $1; print the token. Returns 1 on I/O fail.
web_csrf_create_for_hash() {
    local hash="$1" f tok
    [ -n "$hash" ] || return 1
    web_session__ensure_dir || return 1
    tok=$(web_session__gen_token)
    [ -n "$tok" ] || return 1
    f=$(web_csrf__path_for_hash "$hash")
    ( umask 027; printf '%s\n' "$tok" > "$f" ) 2>/dev/null || return 1
    printf '%s' "$tok"
}

# CSRF token for the raw session token $1 (create if missing). Prints token.
web_csrf_token_for_session() {
    local tok="$1" hash f cur
    [ -n "$tok" ] || return 1
    hash=$(web_session__hash "$tok") || return 1
    f=$(web_csrf__path_for_hash "$hash")
    if [ -f "$f" ]; then
        IFS= read -r cur < "$f" 2>/dev/null || true
        cur="${cur//$'\r'/}"
        if [ -n "$cur" ]; then
            printf '%s' "$cur"
            return 0
        fi
    fi
    web_csrf_create_for_hash "$hash"
}

# CSRF token for the current Cookie session (create if missing). Prints token.
web_csrf_get_or_create() (
    local tok hash
    tok=$(web_session__cookie_token) || return 1
    hash=$(web_session__hash "$tok") || return 1
    web_session_lock -s && [ -f "$SA02M_SESSION_DIR/$hash" ] || return 1
    web_csrf_token_for_session "$tok"
)

# Validate X-SA02M-CSRF against the session's .csrf file. Fail closed.
# On a deny the reason is left in WEB_CSRF_FAIL_REASON (1.0.6.53) — metadata,
# never a decision: no_session (no cookie token) · no_token_file (no <hash>.csrf
# or it is empty) · no_header (X-SA02M-CSRF absent/empty) · mismatch. The panel
# needs it to tell a proxy that strips the header (cloud.cyntron.ru, 2026-09-23)
# from a session that lost its token, instead of logging the user out on both
# (docs/decisions/selective-csrf-policy.md «Реакция панели»).
WEB_CSRF_FAIL_REASON=""
web_csrf_validate() {
    local tok hash f stored got
    WEB_CSRF_FAIL_REASON=""
    tok=$(web_session__cookie_token) || { WEB_CSRF_FAIL_REASON=no_session; return 1; }
    hash=$(web_session__hash "$tok") || { WEB_CSRF_FAIL_REASON=no_session; return 1; }
    f=$(web_csrf__path_for_hash "$hash")
    [ -f "$f" ] || { WEB_CSRF_FAIL_REASON=no_token_file; return 1; }
    IFS= read -r stored < "$f" 2>/dev/null || { WEB_CSRF_FAIL_REASON=no_token_file; return 1; }
    stored="${stored//$'\r'/}"
    [ -n "$stored" ] || { WEB_CSRF_FAIL_REASON=no_token_file; return 1; }
    got="${HTTP_X_SA02M_CSRF:-}"
    [ -n "$got" ] || { WEB_CSRF_FAIL_REASON=no_header; return 1; }
    # Constant-time-ish compare via salted hashes (same pattern as web_auth_verify).
    local s h1 h2
    s=$(head -c 16 /dev/urandom 2>/dev/null | od -An -tx1 | tr -d ' \n')
    h1=$(printf '%s' "${s}:$got" | sha256sum | cut -d' ' -f1)
    h2=$(printf '%s' "${s}:$stored" | sha256sum | cut -d' ' -f1)
    [ "$h1" = "$h2" ] && return 0
    WEB_CSRF_FAIL_REASON=mismatch
    return 1
}

# The reason of the last deny as one of the four enum words (or `unknown`) —
# a closed set, so it is safe to interpolate into JSON without an escaper.
web_csrf_fail_reason() {
    case "${WEB_CSRF_FAIL_REASON:-}" in
        no_session|no_token_file|no_header|mismatch) printf '%s' "$WEB_CSRF_FAIL_REASON" ;;
        *) printf 'unknown' ;;
    esac
}

# The shared E_CSRF body (one home): every inline `web_csrf_validate` site
# prints this after its own headers; web_csrf_require prints it after the
# lib's. `reason` is additive — an older bundle ignores it.
web_csrf_error_body() {
    printf '{"ok":false,"error":"csrf","error_code":"E_CSRF","reason":"%s"}\n' "$(web_csrf_fail_reason)"
}

# JSON error + exit if CSRF invalid. Call after session check on mutating POSTs.
web_csrf_require() {
    if web_csrf_validate; then
        return 0
    fi
    printf 'Content-type: application/json; charset=UTF-8\r\n'
    printf 'Cache-Control: no-store\r\n\r\n'
    web_csrf_error_body
    exit 0
}

# Validate the cookie's token against the store, pruning it if expired.
# Returns 0 (valid) / 1 (missing, unknown, or expired) — fail closed. Expiry
# lives in the file content (first field), matching the daemon's read-only check.
web_session_check_cookie() {
    local tok hash f line exp now user
    tok=$(web_session__cookie_token) || return 1
    hash=$(web_session__hash "$tok") || return 1
    f="$SA02M_SESSION_DIR/$hash"
    [ -f "$f" ] || return 1
    IFS= read -r line < "$f" 2>/dev/null || return 1
    exp="${line%% *}"
    case "$exp" in ''|*[!0-9]*) return 1 ;; esac
    now=$(date +%s 2>/dev/null) || return 1
    if [ "$now" -ge "$exp" ]; then
        rm -f "$f" 2>/dev/null
        return 1
    fi
    # Sliding renewal — throttled + atomic. Skip the rewrite unless the session
    # is meaningfully old (>1h since its last write): a page refresh fires a burst
    # of concurrent authed requests, and rewriting the file on every one of them
    # races (a reader can catch a half-written file → parses as expired → a
    # spurious 401, e.g. nginx auth_request on /api/flasher/*). When we do renew,
    # write a temp file and rename() it in so a concurrent reader only ever sees a
    # complete file.
    if [ "$(( SA02M_SESSION_TTL - (exp - now) ))" -gt 3600 ]; then
        user="${line#* }"
        [ "$user" = "$line" ] && user="${SA02M_WEB_USER:-admin}"
        (
            web_session_lock -s || exit 1
            # A password change or logout could have run since our first read.
            [ -f "$f" ] || exit 1
            tmp="$f.$$.$RANDOM"
            if ( umask 027; printf '%s %s\n' "$(( now + SA02M_SESSION_TTL ))" "$user" > "$tmp" ) 2>/dev/null; then
                mv -f "$tmp" "$f" 2>/dev/null || rm -f "$tmp" 2>/dev/null
            fi
        ) || return 1
    fi
    return 0
}

# Revoke the session named by the current cookie (logout).
web_session_destroy_cookie() {
    local tok hash
    tok=$(web_session__cookie_token) || return 0
    hash=$(web_session__hash "$tok") || return 0
    web_session_lock -x || return 1
    rm -f "$SA02M_SESSION_DIR/$hash" "$(web_csrf__path_for_hash "$hash")" 2>/dev/null
    exec 9<&-
    return 0
}

# Revoke ALL sessions (called on password/username change).
web_session_destroy_all() {
    [ -d "$SA02M_SESSION_DIR" ] || return 0
    rm -f "$SA02M_SESSION_DIR"/* 2>/dev/null
    return 0
}

# ── Login brute-force throttle (M4) ─────────────────────────────────────────
# A single shared password over plain HTTP with no attempt limit is an
# unthrottled password oracle for A1/A2 (threat model §5). A per-client windowed
# counter under /run rate-limits failed logins: MAXFAIL failures inside a LOCKOUT
# window lock that client for the rest of the window, then the counter resets.
#
# FAIL OPEN on the throttle, never closed: the password is ALWAYS still required,
# and a broken /run (unwritable, full) must never permanently lock out a
# legitimate operator — so every state error returns "allowed". The window is
# bounded and auto-clears, so a lockout can never be permanent (a reboot clears
# /run entirely, and the window expires without one). State survives a service
# restart (tmpfs persists across fcgiwrap/nginx restarts) but not a reboot.
SA02M_LOGIN_DIR="${SA02M_LOGIN_DIR:-/run/sa02m-web-login}"
SA02M_LOGIN_MAXFAIL="${SA02M_LOGIN_MAXFAIL:-10}"   # failed attempts per window per client
SA02M_LOGIN_LOCKOUT="${SA02M_LOGIN_LOCKOUT:-300}"  # window / lockout seconds (5 min)

web_login__ensure_dir() {
    mkdir -p "$SA02M_LOGIN_DIR" 2>/dev/null || return 1
    chmod 0700 "$SA02M_LOGIN_DIR" 2>/dev/null || true
    return 0
}

# A stable, filesystem-safe key for the client. REMOTE_ADDR is set by nginx; an
# absent one (direct CGI, misconfig) collapses to a single shared bucket, which
# still throttles — it never fails to a per-request-unique key that can't be
# counted. $1 = an optional bucket prefix ([a-z-] only, default empty = the
# panel login): cmd_exec.cgi counts root-password failures as `root-` so they
# never lock — nor are cleared by — the panel login (A8-09).
web_login__client_key() {
    local prefix=${1:-} hash
    case "$prefix" in *[!a-z-]*) prefix=invalid- ;; esac
    hash=$(printf '%s' "${REMOTE_ADDR:-unknown}" | sha256sum 2>/dev/null | cut -d' ' -f1)
    [ -n "$hash" ] || return 0
    printf '%s%s' "$prefix" "$hash"
}

# 0 = the client may attempt a login now; 1 = locked out. Fail OPEN on any error.
# $1 = optional bucket prefix (web_login__client_key).
web_login_check() {
    web_login__ensure_dir || return 0
    local key f count start now
    key=$(web_login__client_key "${1:-}"); [ -n "$key" ] || return 0
    f="$SA02M_LOGIN_DIR/$key"
    [ -f "$f" ] || return 0
    IFS=' ' read -r count start < "$f" 2>/dev/null || return 0
    case "$count" in ''|*[!0-9]*) return 0 ;; esac
    case "$start" in ''|*[!0-9]*) return 0 ;; esac
    now=$(date +%s 2>/dev/null) || return 0
    # Window elapsed → stale counter, allow (a failure will start a fresh window).
    [ "$(( now - start ))" -ge "$SA02M_LOGIN_LOCKOUT" ] && return 0
    # Inside the window: locked once the failure count reaches the threshold.
    [ "$count" -ge "$SA02M_LOGIN_MAXFAIL" ] && return 1
    return 0
}

# Record one failed login for the current client. Read-modify-write serialised by
# flock so a login burst cannot under-count. Best-effort throughout.
# $1 = optional bucket prefix (web_login__client_key).
web_login_record_failure() {
    web_login__ensure_dir || return 0
    local key f now
    key=$(web_login__client_key "${1:-}"); [ -n "$key" ] || return 0
    f="$SA02M_LOGIN_DIR/$key"
    now=$(date +%s 2>/dev/null) || return 0
    (
        flock -w 2 9 2>/dev/null || true
        local c s count start
        count=0; start="$now"
        if IFS=' ' read -r c s < "$f" 2>/dev/null; then
            case "$c" in ''|*[!0-9]*) c=0 ;; esac
            case "$s" in ''|*[!0-9]*) s="$now" ;; esac
            # Same window → carry the count; expired window → start a new one.
            if [ "$(( now - s ))" -lt "$SA02M_LOGIN_LOCKOUT" ]; then
                count="$c"; start="$s"
            fi
        fi
        count=$(( count + 1 ))
        printf '%s %s\n' "$count" "$start" > "$f"
    ) 9>"$f.lock" 2>/dev/null || true
    return 0
}

# Clear the client's counter after a successful login.
web_login_record_success() {
    web_login__ensure_dir || return 0
    local key
    key=$(web_login__client_key); [ -n "$key" ] || return 0
    rm -f "$SA02M_LOGIN_DIR/$key" "$SA02M_LOGIN_DIR/$key.lock" 2>/dev/null
    return 0
}


web_auth__strip_quotes() {
    local v="$1"
    case "$v" in
        \"*\") v="${v#\"}"; v="${v%\"}" ;;
        \'*\') v="${v#\'}"; v="${v%\'}" ;;
    esac
    printf '%s' "$v"
}

web_auth__escape_sq() {
    printf '%s' "$1" | sed "s/'/'\\\\''/g"
}

# ── Password hashing (S5) ───────────────────────────────────────────────────
# Store a SHA-512 crypt hash ($6$…) instead of the plaintext password. Legacy
# plaintext files stay readable and comparable (migration: a device keeps
# working; the password is hashed on its next change). Hashing is BEST-EFFORT —
# if no hasher is available, callers fall back to plaintext so a login can never
# be locked out by a missing tool.

# Print a $6$ crypt hash of $1, or nothing on failure.
web_auth_hash() {
    local plain="$1" salt
    salt=$(head -c 12 /dev/urandom 2>/dev/null | od -An -tx1 | tr -d ' \n' | cut -c1-16)
    [ -n "$salt" ] || salt="sa02m$$"
    # The password travels on stdin, never in argv: argv is world-readable in
    # /proc/<pid>/cmdline while the hasher runs (A8-08). -stdin reads one line,
    # so a value holding a newline is refused rather than half-hashed.
    case "$plain" in *$'\n'*) return 1 ;; esac
    if command -v openssl >/dev/null 2>&1; then
        printf '%s\n' "$plain" | openssl passwd -6 -salt "$salt" -stdin 2>/dev/null && return 0
    fi
    if command -v python3 >/dev/null 2>&1; then
        printf '%s' "$plain" | python3 -c 'import crypt,sys; print(crypt.crypt(sys.stdin.read(), "$6$"+sys.argv[1]))' "$salt" 2>/dev/null && return 0
    fi
    return 1
}

# Is $1 a stored SHA-512 crypt hash?
web_auth_is_hash() {
    case "$1" in
        '$6$'*) return 0 ;;
        *) return 1 ;;
    esac
}

# Verify plaintext $1 against stored credential $2 (hash or legacy plaintext).
web_auth_verify() {
    local plain="$1" stored="$2" salt rest recomputed
    if web_auth_is_hash "$stored"; then
        # $6$<salt>$<hash> — recompute with the same salt and compare.
        rest="${stored#\$6\$}"
        salt="${rest%%\$*}"
        # On stdin, not argv (see web_auth_hash). A newline cannot be part of
        # a stored password (web_creds.cgi refuses it), so it never verifies.
        case "$plain" in *$'\n'*) return 1 ;; esac
        if command -v openssl >/dev/null 2>&1; then
            recomputed=$(printf '%s\n' "$plain" | openssl passwd -6 -salt "$salt" -stdin 2>/dev/null)
        elif command -v python3 >/dev/null 2>&1; then
            recomputed=$(printf '%s' "$plain" | python3 -c 'import crypt,sys; print(crypt.crypt(sys.stdin.read(), sys.argv[1]))' "$stored" 2>/dev/null)
        else
            return 1
        fi
        [ -n "$recomputed" ] && [ "$recomputed" = "$stored" ]
        return
    fi
    # Legacy plaintext — constant-time-ish compare via salted hashes.
    local s h1 h2
    s=$(head -c 16 /dev/urandom 2>/dev/null | od -An -tx1 | tr -d ' \n')
    h1=$(printf '%s' "${s}:$plain"  | sha256sum | cut -d' ' -f1)
    h2=$(printf '%s' "${s}:$stored" | sha256sum | cut -d' ' -f1)
    [ "$h1" = "$h2" ]
}

# Write SA02M_WEB_USER + credential. The credential ($2) is stored as
# SA02M_WEB_PASS_HASH when it is already a $6$ hash, else as legacy plaintext
# SA02M_WEB_PASS. Callers pass a hash (from web_auth_hash) where they can and
# fall back to plaintext where hashing is unavailable.
web_auth_write() {
    local user="$1" secret="$2" qu qp
    qu=$(web_auth__escape_sq "$user")
    qp=$(web_auth__escape_sq "$secret")
    if web_auth_is_hash "$secret"; then
        printf "SA02M_WEB_USER='%s'\nSA02M_WEB_PASS_HASH='%s'\n" "$qu" "$qp"
    else
        printf "SA02M_WEB_USER='%s'\nSA02M_WEB_PASS='%s'\n" "$qu" "$qp"
    fi
}

web_auth_read_safe() {
    local f="$1" line val
    SA02M_WEB_USER=""
    SA02M_WEB_PASS=""
    SA02M_WEB_PASS_HASH=""
    [ -f "$f" ] || return 1
    while IFS= read -r line || [ -n "$line" ]; do
        line="${line%%$'\r'}"
        case "$line" in
            SA02M_WEB_USER=*) val="${line#SA02M_WEB_USER=}"; SA02M_WEB_USER=$(web_auth__strip_quotes "$val") ;;
            SA02M_WEB_PASS_HASH=*) val="${line#SA02M_WEB_PASS_HASH=}"; SA02M_WEB_PASS_HASH=$(web_auth__strip_quotes "$val") ;;
            SA02M_WEB_PASS=*) val="${line#SA02M_WEB_PASS=}"; SA02M_WEB_PASS=$(web_auth__strip_quotes "$val") ;;
        esac
    done < "$f"
    [ -n "$SA02M_WEB_USER" ] && { [ -n "$SA02M_WEB_PASS" ] || [ -n "$SA02M_WEB_PASS_HASH" ]; }
}

# The stored credential to compare against: hash if present, else legacy plaintext.
web_auth_stored_secret() {
    if [ -n "${SA02M_WEB_PASS_HASH:-}" ]; then printf '%s' "$SA02M_WEB_PASS_HASH";
    else printf '%s' "${SA02M_WEB_PASS:-}"; fi
}

# Read credentials WITHOUT sourcing the file (S9). The former legacy path
# `. "$f"` evaluated a config file containing $(...)/`/;/| — a code-exec-on-
# config surface. The safe parser reads every value literally, which is also
# the CORRECT interpretation for the repair flow: a password written by
# web_auth_write is always single-quoted, so a metachar-bearing value is a
# literal string to re-quote, never a command to run.
web_auth_read() {
    web_auth_read_safe "$1"
}

web_auth_needs_repair() {
    local f="$1"
    [ -f "$f" ] || return 1
    grep -qE '\$\(|`|;|\|' "$f" 2>/dev/null
}

web_auth_repair_file() {
    local f="$1" tmp
    [ -f "$f" ] || return 0
    web_auth_needs_repair "$f" || return 0
    web_auth_read "$f" || return 1
    tmp="${f}.repair.$$"
    web_auth_write "$SA02M_WEB_USER" "$(web_auth_stored_secret)" > "$tmp"
    install -m 640 -o root -g www-data "$tmp" "$f"
    rm -f "$tmp"
}

web_auth_validate_staging() {
    local f="$1" u p
    [ -f "$f" ] || return 1
    web_auth_read_safe "$f" || return 1
    u="$SA02M_WEB_USER"
    [[ "$u" =~ ^[a-zA-Z0-9_.-]{1,32}$ ]] || return 1
    # A hashed credential: accept a well-formed $6$ crypt string, nothing else.
    if [ -n "${SA02M_WEB_PASS_HASH:-}" ]; then
        [[ "$SA02M_WEB_PASS_HASH" =~ ^\$6\$[./A-Za-z0-9]{1,16}\$[./A-Za-z0-9]{86}$ ]] || return 1
        return 0
    fi
    # Legacy plaintext: bounded length, no newline or shell metacharacters.
    p="$SA02M_WEB_PASS"
    [ "${#p}" -ge 4 ] && [ "${#p}" -le 128 ] || return 1
    [[ "$p" != *$'\n'* ]] || return 1
    case "$p" in
        *'$'*|*'`'*|*';'*|*'|'*|*'&'*|*'<'*|*'>'*|*'('*|*')'*) return 1 ;;
    esac
    return 0
}
