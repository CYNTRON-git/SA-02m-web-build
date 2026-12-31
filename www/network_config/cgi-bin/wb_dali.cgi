#!/bin/bash
export PATH=/usr/bin:/bin
printf 'Content-Type: application/json; charset=UTF-8\r\nCache-Control: no-store\r\n\r\n'

fail() {
    printf '{"ok":false,"error":"%s"}\n' "$1"
    exit 0
}

. "$(dirname "$0")/lib_web_auth.sh" || fail unavailable
web_session_check_cookie || fail unauthorized
case "${REQUEST_METHOD:-}" in
    GET) ;;
    POST) web_csrf_validate || fail csrf ;;
    *) fail bad_request ;;
esac

python3 -IB - 3<&0 <<'PYTHON' || fail unavailable
import json
import os
import re
import signal
import socket
from urllib.parse import parse_qsl


ERRORS = ("disabled", "not_bound", "busy", "uncertain", "expired",
          "unauthorized", "bad_request", "csrf", "unavailable")
GEARS = ((1, 0), (1, 1), (3, None))


def form_gear(bus, short):
    return str(bus), "none" if short is None else str(short)


def request_fields(method):
    query = os.environ.get("QUERY_STRING", "")
    length = os.environ.get("CONTENT_LENGTH", "")
    if method == "GET":
        if length not in ("", "0"):
            raise ValueError
        form = query
    else:
        media = os.environ.get("CONTENT_TYPE", "")
        if query or not re.fullmatch(
            r'application/x-www-form-urlencoded(?:[ \t]*;[ \t]*charset=(?:utf-8|"utf-8"))?',
            media, re.ASCII | re.IGNORECASE
        ):
            raise ValueError
        if not re.fullmatch(r"[1-9][0-9]{0,3}", length) or int(length) > 1024:
            raise ValueError
        size = int(length)
        data = bytearray()
        with os.fdopen(3, "rb", buffering=0) as body:
            while len(data) < size:
                chunk = body.read(size - len(data))
                if not chunk:
                    raise ValueError
                data.extend(chunk)
            descriptor = body.fileno()
            was_blocking = os.get_blocking(descriptor)
            os.set_blocking(descriptor, False)
            try:
                if body.read(1):
                    raise ValueError
            finally:
                os.set_blocking(descriptor, was_blocking)
        form = data.decode("ascii")

    if len(form) > 1024 or not form.isascii() or re.search(r"%(?![0-9A-Fa-f]{2})", form):
        raise ValueError
    pairs = parse_qsl(form, keep_blank_values=True, strict_parsing=True,
                      encoding="ascii", errors="strict", max_num_fields=6)
    fields = dict(pairs)
    if len(pairs) != len(fields) or not re.fullmatch(r"[a-zA-Z0-9._-]{1,64}", fields.get("device", "")):
        raise ValueError
    identifier = r"[0-9a-f]{32}"
    if method == "GET":
        if fields.keys() != {"device"}:
            if fields.keys() != {"device", "job"} or not re.fullmatch(identifier, fields["job"]):
                raise ValueError
    else:
        expected = {"device", "op", "bus", "short", "request"}
        if fields.get("op") == "set":
            expected.add("level")
            level = fields.get("level", "")
            if not re.fullmatch(r"0|[1-9][0-9]{0,2}", level) or int(level) > 254:
                raise ValueError
        elif fields.get("op") != "read":
            raise ValueError
        if fields.keys() != expected or not re.fullmatch(identifier, fields["request"]):
            raise ValueError
        if (fields["bus"], fields["short"]) not in {form_gear(*gear) for gear in GEARS}:
            raise ValueError
    return {"method": method, **fields}


def unique_object(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError
    return fields


def require_keys(value, keys):
    if not isinstance(value, dict) or value.keys() != keys:
        raise ValueError


def gear_pair(fields):
    bus, short = fields["bus"], fields["short"]
    if type(bus) is not int or (short is not None and type(short) is not int):
        raise ValueError
    if (bus, short) not in GEARS:
        raise ValueError
    return bus, short


def validate_status(reply):
    require_keys(reply, {"ok", "device", "enabled", "reason", "gears", "busy"})
    if (type(reply["enabled"]) is not bool or type(reply["busy"]) is not bool
            or not isinstance(reply["reason"], str) or not isinstance(reply["gears"], list)):
        raise ValueError
    pairs = []
    for gear in reply["gears"]:
        require_keys(gear, {"bus", "short"})
        pairs.append(gear_pair(gear))
    if len(set(pairs)) != len(pairs) or set(pairs) not in (set(GEARS[:2]), set(GEARS)):
        raise ValueError


def validate_job(reply, request, token):
    keys = {"ok", "device", "job", "op", "bus", "short", "state"}
    state = reply.get("state")
    if state == "done":
        keys.add("result")
    elif state == "failed":
        keys.add("error")
    elif state != "running":
        raise ValueError
    require_keys(reply, keys)
    op = reply["op"]
    bus, short = gear_pair(reply)
    if reply["job"] != token or op not in ("read", "set"):
        raise ValueError
    if request["method"] == "POST":
        if op != request["op"] or form_gear(bus, short) != (request["bus"], request["short"]):
            raise ValueError
    if state == "failed" and reply["error"] not in ERRORS:
        raise ValueError
    if state == "done":
        result = reply["result"]
        keys = {"level", "minimum", "maximum"}
        if op == "set":
            keys.update(("observed", "target"))
        require_keys(result, keys)
        if any(type(value) is not int or not 0 <= value <= 254 for value in result.values()):
            raise ValueError
        if result["minimum"] > result["maximum"]:
            raise ValueError
        if op == "set" and (result["observed"] != result["target"] or
                            ("level" in request and result["target"] != int(request["level"]))):
            raise ValueError


def validate_reply(reply, request):
    if not isinstance(reply, dict) or type(reply.get("ok")) is not bool:
        raise ValueError
    if not reply["ok"]:
        require_keys(reply, {"ok", "error"})
        if reply["error"] not in ERRORS:
            raise ValueError
        return
    if reply.get("device") != request["device"]:
        raise ValueError
    token = request.get("request", request.get("job"))
    if token is None:
        validate_status(reply)
    else:
        validate_job(reply, request, token)


def receive_reply(peer, request):
    frame = bytearray()
    while len(frame) < 4096:
        block = peer.recv(4096 - len(frame))
        if not block:
            break
        frame.extend(block)
        if b"\n" in block:
            if not frame.endswith(b"\n") or frame.count(b"\n") != 1:
                break
            reply = json.loads(frame.decode("utf-8"), object_pairs_hook=unique_object)
            validate_reply(reply, request)
            return json.dumps(reply, separators=(",", ":"), allow_nan=False)
    raise ValueError


def timeout(signum, stack):
    raise TimeoutError


def exchange():
    method = os.environ["REQUEST_METHOD"]
    try:
        request = request_fields(method)
        wire = (json.dumps(request, separators=(",", ":")) + "\n").encode("ascii")
        if len(wire) > 1024:
            raise ValueError
    except (ValueError, OSError):
        return '{"ok":false,"error":"bad_request"}'

    submitted = False
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as peer:
            peer.settimeout(2)
            peer.connect("/run/sa02m-wb-ui/control.sock")
            submitted = method == "POST"
            peer.sendall(wire)
            peer.shutdown(socket.SHUT_WR)
            return receive_reply(peer, request)
    except (OSError, ValueError, RecursionError):
        error = "uncertain" if submitted else "unavailable"
        return json.dumps({"ok": False, "error": error}, separators=(",", ":"))


signal.signal(signal.SIGALRM, timeout)
signal.alarm(5)
response = exchange()
signal.alarm(0)
print(response)
PYTHON
