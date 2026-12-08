#!/bin/bash
# Fixed-function panel view: no query, request body, subprocess arguments, or serial commands.
# shellcheck disable=SC1091
. "$(dirname "$0")/lib_web_auth.sh"

printf '%s\r\n' 'Cache-Control: no-store, private, max-age=0' 'Vary: Cookie' \
   'X-Content-Type-Options: nosniff' 'Referrer-Policy: no-referrer' \
   "Content-Security-Policy: default-src 'none'; script-src 'self'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'"
if ! web_session_check_cookie; then
    printf '%s\r\n\r\n%s\n' $'Status: 401 Unauthorized\r\nContent-Type: text/plain; charset=UTF-8' 'Войдите в панель СА-02м.'
    exit 0
fi
if [ "${REQUEST_METHOD:-}" != GET ]; then
    printf '%s\r\n\r\n%s\n' $'Status: 405 Method Not Allowed\r\nAllow: GET\r\nContent-Type: text/plain; charset=UTF-8' 'Доступен только GET.'
    exit 0
fi
if [ -n "${QUERY_STRING:-}" ] || [ -n "${PATH_INFO:-}" ] || [ -n "${HTTP_TRANSFER_ENCODING:-}" ] ||
   { [ -n "${CONTENT_LENGTH:-}" ] && [ "${CONTENT_LENGTH}" != 0 ]; }; then
    printf '%s\r\n\r\n%s\n' $'Status: 400 Bad Request\r\nContent-Type: text/plain; charset=UTF-8' 'Запрос не должен содержать параметров или данных.'
    exit 0
fi
printf '%s\r\n\r\n' 'Content-Type: text/html; charset=UTF-8'
exec /usr/bin/python3 -I -B /opt/sa02m-modbus-mqtt/bridge_dtv_web_view.py
