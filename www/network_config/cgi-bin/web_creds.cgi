#!/bin/bash
# shellcheck disable=SC1091
. "$(dirname "$0")/lib_web_auth.sh"
echo "Content-type: application/json; charset=UTF-8"
echo "Cache-Control: no-store"
echo ""

web_session_check_cookie || {
  echo '{"error":"unauthorized"}'
  exit 0
}

# POST-only + CSRF BEFORE any mutation (changes the web user/password).
# policy: docs/decisions/selective-csrf-policy.md. Headers already emitted.
if [ "${REQUEST_METHOD:-GET}" != "POST" ]; then
  echo '{"error":"method_not_allowed"}'
  exit 0
fi
if ! web_csrf_validate; then
  web_csrf_error_body
  exit 0
fi

read -r -n "${CONTENT_LENGTH:-0}" POST_DATA

decode() { printf '%b' "$(echo "$1" | sed 's/+/ /g; s/%/\\x/g')"; }
get_f() { decode "$(echo "$POST_DATA" | tr '&' '\n' | grep "^${1}=" | cut -d= -f2-)"; }

CUR=$(get_f "current_password")
NEWU=$(get_f "new_username" | tr -d '\r\n' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
NEWP=$(get_f "new_password")
NEWP2=$(get_f "new_password_confirm")

json_err() { echo "{\"error\":\"$1\"}"; exit 0; }

[ -n "$CUR" ] || json_err "no_current"
[ -n "$NEWU" ] || json_err "no_user"
[ -n "$NEWP" ] || json_err "no_password"
[ "$NEWP" = "$NEWP2" ] || json_err "mismatch"
[[ "$NEWU" =~ ^[a-zA-Z0-9_.-]{1,32}$ ]] || json_err "bad_username"
[[ ${#NEWP} -ge 4 && ${#NEWP} -le 128 ]] || json_err "bad_password_len"
[[ "$NEWP" != *$'\n'* ]] || json_err "bad_password"
case "$NEWP" in
  *"'"*|*'$'*|*'`'*|*';'*|*'|'*|*'&'*|*'<'*|*'>'*|*'('*|*')'*) json_err "bad_password_char" ;;
esac

# Do not wait for a request body while holding the writer lock. Recheck
# CSRF after acquiring it in case another change has revoked this session.
web_session_lock -x || json_err "save_failed"
web_csrf_validate || json_err "unauthorized"
AUTH=/etc/sa02m_web.env
if [ ! -f "$AUTH" ]; then
  json_err "no_auth_file"
fi
# Fail closed — never default to admin/cyntron. A missing/empty credential file
# means "no valid password to check against", so reject rather than accept a
# built-in default.
SA02M_WEB_USER=""
SA02M_WEB_PASS=""
SA02M_WEB_PASS_HASH=""
web_auth_read "$AUTH" || json_err "no_auth_file"
CUR_STORED=$(web_auth_stored_secret)
[ -n "$CUR_STORED" ] || json_err "no_auth_file"

web_auth_verify "$CUR" "$CUR_STORED" || json_err "wrong_password"

# Store the NEW password hashed (S5); fall back to plaintext only if no hasher
# is available on the device (best-effort, never a lockout).
NEW_HASH=$(web_auth_hash "$NEWP")
# The new file goes to the root helper on STDIN, never through a file in the
# shared temp dir another local account could pre-create (audit 2026-10-30 F1).
web_auth_write "$NEWU" "${NEW_HASH:-$NEWP}" | timeout 10 sudo -n /usr/local/sbin/sa02m-commit-web-env 2>/dev/null
COMMIT_RC=("${PIPESTATUS[@]}")
# Saved only when BOTH halves succeeded; anything else (a timeout's 124, a
# missing pipeline) is save_failed.
if [ "${#COMMIT_RC[@]}" -ne 2 ] || [ "${COMMIT_RC[0]}" -ne 0 ] || [ "${COMMIT_RC[1]}" -ne 0 ]; then
  json_err "save_failed"
fi

# Credentials changed → revoke every existing session so an old cookie cannot
# outlive the password it was issued under.
web_session_destroy_all

echo '{"ok":true}'
