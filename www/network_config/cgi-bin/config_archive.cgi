#!/bin/bash
# Never put binary content in a shell variable.
# shellcheck disable=SC1091
. "$(dirname "$0")/lib_web_auth.sh"

refuse() {
    printf 'Content-Type: application/json\r\nCache-Control: no-store\r\n\r\n'
    printf '{"ok":false,"error_code":"%s"}\n' "$1"
    exit 0
}

web_session_check_cookie || {
    printf 'Content-Type: application/json\r\nCache-Control: no-store\r\n\r\n{"ok":false,"error":"unauthorized"}\n'
    exit 0
}
if [ "$REQUEST_METHOD" != POST ]; then
    refuse E_REQUEST
fi
web_csrf_require
case "$QUERY_STRING" in
    op=export)  op=export ;;
    op=preview) op=preview; [ "$CONTENT_TYPE" = application/octet-stream ] || refuse E_REQUEST ;;
    op=restore) op=restore; [ "$CONTENT_TYPE" = application/json ] || refuse E_REQUEST ;;
    *) refuse E_REQUEST ;;
esac
token=$(web_session__cookie_token) || refuse E_REQUEST
owner=$(web_session__hash "$token") || refuse E_REQUEST
length=$CONTENT_LENGTH
[ -n "$length" ] || length=0
[[ "$length" =~ ^[0-9]{1,9}$ ]] || refuse E_REQUEST
sudo -n /usr/local/libexec/sa02m-update-control config-archive "$op" "$owner" "$length" || refuse E_CMD
