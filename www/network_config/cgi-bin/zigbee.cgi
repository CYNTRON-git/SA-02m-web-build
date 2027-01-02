#!/bin/bash
export PATH=/usr/bin:/bin
printf 'Content-Type: application/json; charset=UTF-8\r\nCache-Control: no-store\r\n\r\n'

reject() {
    printf '{"ok":false,"error":"%s"}\n' "$1"
    exit 0
}
# shellcheck disable=SC1091
. "$(dirname "$0")/lib_web_auth.sh" || reject unavailable
web_session_check_cookie || reject unauthorized
case "${REQUEST_METHOD:-}" in
    GET) ;;
    POST) web_csrf_validate || reject csrf ;;
    *) reject invalid ;;
esac

python3 -IB - 3<&0 <<'PY' || reject unavailable
import base64
import json
import os
import signal
import socket


def request():
    args = os.getenv("QUERY_STRING", "")
    size = os.getenv("CONTENT_LENGTH", "")
    if os.environ["REQUEST_METHOD"] == "GET":
        if args not in ("", "presence=1") or size not in ("", "0"):
            raise ValueError
        return b"PRESENCE" if args else b"GET"
    if args or not size.isdecimal() or not 1 <= int(size) <= 525000:
        raise ValueError
    if os.getenv("CONTENT_TYPE", "").partition(";")[0].strip().lower() != "application/json":
        raise ValueError
    with os.fdopen(3, "rb") as stream:
        body = stream.read(int(size))
    if len(body) != int(size) or not body.startswith(b"{") or b"\n" in body:
        raise ValueError
    if len(body) > 2047:
        def unique(pairs):
            if len(dict(pairs)) != len(pairs):
                raise ValueError
            return dict(pairs)
        req = json.loads(body, object_pairs_hook=unique)
        if (type(req) is not dict or set(req) != {"action","operation","adapter","generation","file"}
                or req["action"]!="pmg24" or req["operation"]!="stage" or type(req["file"]) is not str):
            raise ValueError
        binary = base64.b64decode(req.pop("file"),validate=True)
        if not 0 < len(binary) <= 393216:
            raise ValueError
        head = json.dumps(dict(req,size=len(binary)),separators=(",",":")).encode()
        if len(head)>2047:
            raise ValueError
        return head+b"\n"+binary
    if b'"stage"' in body:
        raise ValueError
    return body


signal.alarm(23)
data = None
try:
    data = request()
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(21)
        sock.connect("/run/sa02m-radio-api.sock")
        sock.sendall(data if b"\n" in data else data + b"\n")
        with sock.makefile("rb") as response:
            line = response.readline(2097152)
            if not line.endswith(b"\n"):
                raise OSError
            print(line.decode().rstrip())
except (ValueError,RecursionError,TypeError):
    print('{"ok":false,"error":"invalid"}')
except FileNotFoundError:
    if data == b"PRESENCE":
        print('{"ok":true,"present":false,"multi":false}')
    elif data == b"GET":
        print('{"ok":true,"present":false,"adapters":[],"radios":[],"protocols":{},'
              '"state":"idle","join":0,"devices":[],"interviews":[],"added":[],"selected":"","error":""}')
    else:
        print('{"ok":false,"error":"unavailable"}')
except OSError:
    print('{"ok":false,"error":"unavailable"}')
PY
