#!/usr/bin/python3.12 -IB
"""WB-DALI3 local card service. Start as root after provisioning the runtime directory."""

import fcntl
import grp
import json
import os
from pathlib import Path
import pwd
import queue
import re
import socket
import stat
import struct
import sys
import threading
import time


CONFIG = Path("/etc/sa02m-modbus-mqtt.yaml")
RUNTIME = Path("/run/sa02m-wb-ui")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
ROOT_UID = 0
PORT = "/dev/COM1"
SERIAL = 486846
GEARS = ((1, 0), (1, 1), (3, None))
NONCE = re.compile(r"[0-9a-f]{32}")
DEVICE = re.compile(r"[a-zA-Z0-9._-]{1,64}")
BOOT = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")
LOGS = ("replay.log", "replay.witness")
HEADER = b"WB1\n"
MAX_JOBS = 4096
LOCK = threading.RLock()
WORK = queue.Queue(maxsize=1)
_worker = None
_active = None
_jobs = {}


class Refusal(Exception):
    pass


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate")
        result[key] = value
    return result


def read_regular(path, limit, private=False):
    descriptor = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(descriptor, "rb") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_size > limit:
            raise ValueError("file")
        if private and (info.st_uid != ROOT_UID or stat.S_IMODE(info.st_mode) != 0o600
                        or info.st_nlink != 1):
            raise ValueError("private")
        data = stream.read(limit + 1)
        if len(data) > limit:
            raise ValueError("size")
        return data


def config_devices():
    data = read_regular(CONFIG, 1024 * 1024)
    if data.lstrip().startswith(b"{"):
        return json.loads(data, object_pairs_hook=unique)["devices"]
    import yaml

    class Loader(yaml.SafeLoader):
        def construct_mapping(self, node, deep=False):
            return unique(self.construct_pairs(node, deep=deep))

        def compose_node(self, parent, index):
            if self.check_event(yaml.AliasEvent):
                raise ValueError("alias")
            return super().compose_node(parent, index)

    return yaml.load(data, Loader=Loader)["devices"]


def same_number(value, number):
    if type(value) not in (str, int, float):
        return False
    try:
        if isinstance(value, str):
            value = re.sub(r"\.0+\Z", "", value.strip())
        return int(value) == number
    except (ValueError, OverflowError):
        return False


def check_binding(device):
    try:
        rows = config_devices()
        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
            raise ValueError("devices")
        matches = [row for row in rows if str(row.get("id", "")).strip() == device
                   or same_number(row.get("wb_serial"), SERIAL)
                   or (row.get("transport") in (None, "rtu")
                       and str(Path(str(row.get("port", PORT)))) not in (
                           "/dev/COM2", "/dev/COM3", "/dev/COM4", "/dev/COM5")
                       and same_number(row.get("address", 1), 146))]
        if len(matches) != 1:
            raise ValueError("ambiguous")
        row = matches[0]
        fields = {"type": "template", "template": "wb-dali", "port": PORT, "address": 146,
                  "baudrate": 9600, "stopbits": 2, "wb_serial": SERIAL}
        if (row.get("wb_dali_gears") is True or type(row.get("id")) is not str or row["id"] != device
                or row.get("transport", "rtu") != "rtu" or row.get("enabled", True) is not True
                or any(type(row.get(key)) is not type(value) or row[key] != value
                       for key, value in fields.items())):
            raise ValueError("binding")
    except Exception:
        raise Refusal("not_bound") from None


def check_arm(bus=None):
    try:
        arm = json.loads(read_regular(RUNTIME / "armed.json", 1024, True),
                         object_pairs_hook=unique)
        boot = BOOT_ID.read_text(encoding="ascii").rstrip("\n")
        if (set(arm) != {"boot_id", "serial", "port", "wb_disconnected", "da3_single", "expires"}
                or not BOOT.fullmatch(boot) or arm["boot_id"] != boot or arm["port"] != PORT
                or type(arm["serial"]) is not int or arm["serial"] != SERIAL
                or arm["wb_disconnected"] is not True or type(arm["da3_single"]) is not bool
                or (bus == 3 and not arm["da3_single"]) or type(arm["expires"]) is not int):
            raise ValueError("arm")
        remaining = arm["expires"] - time.time()
        if remaining <= 0:
            raise Refusal("expired")
        if remaining > 12 * 3600:
            raise ValueError("duration")
        return arm["da3_single"]
    except Refusal:
        raise
    except Exception:
        raise Refusal("disabled") from None


def append_record(record, create=False):
    flags = os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_APPEND
    if create:
        flags |= os.O_CREAT | os.O_EXCL
    try:
        for name in LOGS:
            descriptor = os.open(RUNTIME / name, flags, 0o600)
            try:
                if os.write(descriptor, record) != len(record):
                    raise OSError("short write")
                os.fsync(descriptor)
            finally:
                os.close(descriptor)
        if create:
            directory = os.open(RUNTIME, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
    except OSError:
        raise Refusal("uncertain") from None


def initialize_journal():
    with LOCK:
        if not any(os.path.lexists(RUNTIME / name) for name in (*LOGS, "armed.json")):
            append_record(HEADER, create=True)


def journal():
    try:
        limit = len(HEADER) + 68 * MAX_JOBS
        data, witness = [read_regular(RUNTIME / name, limit, True) for name in LOGS]
        if data != witness or not data.startswith(HEADER):
            raise ValueError("journal")
        records = data[len(HEADER):]
        if len(records) % 34:
            raise ValueError("partial")
        used = set()
        pending = None
        for offset in range(0, len(records), 34):
            record = records[offset:offset + 34].decode("ascii")
            token = record[1:-1]
            if not NONCE.fullmatch(token) or record[-1] != "\n":
                raise ValueError("record")
            if record[0] == "+" and pending is None and token not in used:
                used.add(token)
                pending = token
            elif record[0] == "-" and pending == token:
                pending = None
            else:
                raise ValueError("sequence")
        if not _jobs.keys() <= used:
            raise ValueError("lost records")
        return used, pending
    except Exception:
        raise Refusal("uncertain") from None


def inputs(payload):
    if not isinstance(payload, dict) or not all(type(value) is str for value in payload.values()):
        raise Refusal("bad_request")
    if not DEVICE.fullmatch(payload.get("device", "")):
        raise Refusal("bad_request")
    keys = set(payload)
    if payload.get("method") == "GET":
        if keys == {"method", "device"} or (keys == {"method", "device", "job"}
                                            and NONCE.fullmatch(payload["job"])):
            return
    elif payload.get("method") == "POST" and payload.get("op") in ("read", "set"):
        expected = {"method", "device", "op", "bus", "short", "request"}
        if payload["op"] == "set":
            expected.add("level")
        if (keys == expected and NONCE.fullmatch(payload["request"])
                and (payload["bus"], payload["short"]) in (("1", "0"), ("1", "1"), ("3", "none"))
                and ("level" not in expected or (re.fullmatch(r"0|[1-9][0-9]{0,2}", payload["level"])
                                                  and int(payload["level"]) <= 254))):
            return
    raise Refusal("bad_request")


def authorized(job):
    try:
        with LOCK:
            if journal()[1] != job["job"] or _active != job["job"]:
                return False
            check_binding(job["device"])
            check_arm(job["bus"])
            return True
    except Refusal:
        return False


def extract_result(raw, target):
    fields = ("level", "minimum", "maximum")
    if target is not None:
        fields += ("observed",)
    if (not isinstance(raw, dict) or raw.get("ok") is not True
            or any(type(raw.get(key)) is not int or not 0 <= raw[key] <= 254 for key in fields)):
        raise Refusal("uncertain")
    result = {key: raw[key] for key in fields}
    if result["minimum"] > result["maximum"]:
        raise Refusal("uncertain")
    if target is not None:
        if result["observed"] != target:
            raise Refusal("uncertain")
        result["target"] = target
    return result


def execute(job, target):
    global _active
    risk = False
    update = {"state": "failed", "error": "unavailable"}
    try:
        import com1
        import dali

        check_binding(job["device"])
        check_arm(job["bus"])
        if not authorized(job):
            raise Refusal("uncertain")
        bus, short = job["bus"], job["short"]
        with com1.port_session(mode="web-" + job["op"], bus=bus, short=short,
                               target=target, budget=300.0, receipt={}) as io:
            io.authorize = lambda: authorized(job)
            if not io.authorize():
                raise Refusal("disabled")
            risk = True
            if target is None:
                raw = dali.read_gear(io, bus, short, single_unaddressed=short is None)
            else:
                raw = dali.set_gear(io, bus, short, target, single_unaddressed=short is None)
        result = extract_result(raw, target)
        update = {"state": "done", "result": result}
        risk = False
    except Exception as exc:
        update["error"] = "uncertain" if risk else "busy" if isinstance(exc, BlockingIOError) else (
            str(exc) if isinstance(exc, Refusal) else "unavailable")
    finally:
        with LOCK:
            if not risk:
                try:
                    if journal()[1] != job["job"]:
                        raise Refusal("uncertain")
                    append_record(("-" + job["job"] + "\n").encode("ascii"))
                except Refusal:
                    update = {"state": "failed", "error": "uncertain"}
            job.update(update)
            _active = None


def worker_loop():
    while True:
        execute(*WORK.get())


def dispatch(payload):
    global _active, _worker
    inputs(payload)
    device = payload["device"]
    check_binding(device)
    if payload["method"] == "GET":
        if "job" in payload:
            job = _jobs.get(payload["job"])
            if job and job["device"] == device:
                return dict(job)
            if journal()[1] == payload["job"]:
                raise Refusal("uncertain")
            raise Refusal("expired")
        reason = ""
        single = False
        try:
            single = check_arm()
            used, pending = journal()
            if pending != _active:
                raise Refusal("uncertain")
            if len(used) >= MAX_JOBS:
                raise Refusal("unavailable")
        except Refusal as exc:
            reason = str(exc)
        return {"ok": True, "device": device, "enabled": not reason, "reason": reason,
                "gears": [{"bus": bus, "short": short} for bus, short in GEARS
                          if bus == 1 or single],
                "busy": _active is not None}
    bus = int(payload["bus"])
    check_arm(bus)
    token = payload["request"]
    used, pending = journal()
    if pending != _active:
        raise Refusal("uncertain")
    if token in used:
        raise Refusal("uncertain" if token == pending else "expired")
    if _active is not None:
        raise Refusal("busy")
    if len(used) >= MAX_JOBS:
        raise Refusal("unavailable")
    if _worker is None:
        worker = threading.Thread(target=worker_loop, name="wb-dali", daemon=True)
        worker.start()
        _worker = worker
    short = None if payload["short"] == "none" else int(payload["short"])
    target = int(payload["level"]) if "level" in payload else None
    job = dict(ok=True, device=device, job=token, op=payload["op"], bus=bus,
               short=short, state="running")
    append_record(("+" + token + "\n").encode("ascii"))
    if len(_jobs) >= 128:
        del _jobs[next(iter(_jobs))]
    _jobs[token] = job
    _active = token
    WORK.put_nowait((job, target))
    return dict(job)


def handle(payload: dict) -> dict:
    with LOCK:
        try:
            return dispatch(payload)
        except Refusal as exc:
            return {"ok": False, "error": str(exc)}
        except Exception:
            return {"ok": False, "error": "unavailable"}


def receive(client):
    deadline = time.monotonic() + 2.0
    frame = bytearray()
    while len(frame) < 1024:
        client.settimeout(max(0.001, deadline - time.monotonic()))
        part = client.recv(1025 - len(frame))
        if not part or time.monotonic() >= deadline:
            break
        frame.extend(part)
        if b"\n" in part:
            if len(frame) <= 1024 and frame.count(b"\n") == 1 and frame.endswith(b"\n"):
                return json.loads(frame.decode("ascii"), object_pairs_hook=unique)
            break
    raise ValueError("frame")


def serve_client(client, web_uid):
    credentials = struct.unpack("3i", client.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if credentials[1] not in (ROOT_UID, web_uid):
        reply = {"ok": False, "error": "unauthorized"}
    else:
        try:
            reply = handle(receive(client))
        except (ValueError, OSError, RecursionError):
            reply = {"ok": False, "error": "bad_request"}
    frame = json.dumps(reply, separators=(",", ":")).encode("ascii") + b"\n"
    client.settimeout(1.0)
    client.sendall(frame if len(frame) <= 4096 else b'{"ok":false,"error":"unavailable"}\n')


def main():
    if os.geteuid() != ROOT_UID:
        raise SystemExit("root required")
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    web_uid = pwd.getpwnam("www-data").pw_uid
    web_gid = grp.getgrnam("www-data").gr_gid
    directory = os.open(RUNTIME, os.O_RDONLY | os.O_NOFOLLOW | os.O_DIRECTORY)
    try:
        info = os.fstat(directory)
        if (info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode)) != (ROOT_UID, web_gid, 0o750):
            raise SystemExit("invalid runtime directory")
        fcntl.flock(directory, fcntl.LOCK_EX | fcntl.LOCK_NB)
        os.umask(0o077)
        try:
            initialize_journal()
        except Refusal:
            pass
        path = RUNTIME / "control.sock"
        if os.path.lexists(path):
            info = path.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid != ROOT_UID:
                raise SystemExit("invalid socket path")
            path.unlink()
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as server:
            server.bind(str(path))
            os.chown(path, ROOT_UID, web_gid)
            os.chmod(path, 0o660)
            server.listen(8)
            while True:
                client, _ = server.accept()
                with client:
                    try:
                        serve_client(client, web_uid)
                    except OSError:
                        pass
    finally:
        os.close(directory)


if __name__ == "__main__":
    main()
