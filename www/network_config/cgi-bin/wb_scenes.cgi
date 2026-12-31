#!/bin/bash
export PATH=/usr/bin:/bin
printf 'Content-Type: application/json; charset=UTF-8\r\nCache-Control: no-store\r\n\r\n'
fail() { printf '{"ok":false,"error":"%s"}\n' "$1"; exit 0; }
. "$(dirname "$0")/lib_web_auth.sh" || fail unavailable
web_session_check_cookie || fail unauthorized
[ "${REQUEST_METHOD:-}" = POST ] || fail post_required
web_csrf_validate || fail csrf
[[ "${CONTENT_TYPE:-}" == application/json* ]] || fail invalid
[[ "${CONTENT_LENGTH:-}" =~ ^[1-9][0-9]{0,3}$ ]] && (( CONTENT_LENGTH <= 1024 )) || fail invalid
python3 -IB - 3<&0 <<'PY' || fail unavailable
import json, os, secrets, socket, struct, time

def unique(pairs):
    if len(dict(pairs)) != len(pairs):
        raise ValueError()
    return dict(pairs)

with os.fdopen(3, "rb") as stream:
    data = stream.read(int(os.environ["CONTENT_LENGTH"]))
request = json.loads(data, object_pairs_hook=unique)
if not isinstance(request, dict) or "issued" in request or "nonce" in request:
    raise ValueError()
request.update(issued=time.monotonic(), nonce=secrets.token_hex(16))
with socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET) as peer:
    peer.settimeout(12)
    peer.connect("/run/sa02m-rules-ui/lighting.sock")
    if struct.unpack("3i",peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED,12))[1] != 0:
        raise ValueError()
    peer.sendall(json.dumps(request, ensure_ascii=False,allow_nan=False).encode())
    result = json.loads(peer.recv(65536))
    print(json.dumps(result, ensure_ascii=False, allow_nan=False))
PY
