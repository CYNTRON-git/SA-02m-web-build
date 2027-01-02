#!/usr/bin/env python3
"""Start one explicitly commissioned USB RCP. Arguments come from a root-owned file."""
import json
import os
from pathlib import Path
import re
import socket
import stat
import sys

PROFILE = Path("/etc/sa02m-thread.json")
CLAIM = Path("/run/sa02m-thread/claim")
DAEMON = "/opt/sa02m-thread/ot-daemon"
SOCKET = "/run/sa02m-radio-api.sock"


def require(ok):
    if not ok:
        raise ValueError("Thread owner, interface, selection or configuration mismatch")


def fields(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


def read_profile(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and st.st_uid == 0 and st.st_nlink == 1
                and not st.st_mode & 0o022 and 0 < st.st_size <= 1024)
        return json.loads(f.read(1025), object_pairs_hook=fields)


def panel():
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(3)
        peer.connect(SOCKET)
        peer.sendall(b"GET\n")
        with peer.makefile("rb") as stream:
            payload = stream.readline(2**20)
            require(payload.endswith(b"\n"))
            return json.loads(payload, object_pairs_hook=fields)


def arguments(profile, items, status, lookup):
    require(type(profile) is dict and profile.keys() == {"id", "serial", "baud", "flow", "lan"})
    uid, lan = profile["id"], profile["lan"]
    require(re.fullmatch("[0-9a-f]{16}", uid) and lan in ("eth0","eth1","br-sa"))
    require(type(profile["baud"]) is int and profile["baud"] in (115200, 230400, 460800, 921600)
            and type(profile["flow"]) is bool)
    candidates = [r for r in items if r["id"] == uid]
    require(len(candidates) == 1)
    radio = candidates[0]
    require(radio["variant"] in ("nordic", "station", "sonoff") and radio["persistent"]
            and radio["protocol"] == "thread" and radio["stack"] == "otrcp" and not radio["issue"])
    # A positive panel selection is required. Its inventory also verifies
    # interface 0 on a Z-Station and excludes a conflicting Zigbee owner.
    require(status["ok"] is True and status["protocols"]["thread"]["selected"] == uid)
    require(any(all(r.get(k) == v for k, v in radio.items()) for r in status["radios"]))
    require(not any(r["resource"] == radio["resource"] and r["id"] == status["selected"]
                    for r in items))
    path = profile["serial"]
    require(re.fullmatch(r"/dev/serial/by-id/[A-Za-z0-9._:+-]{3,200}", path)
            and path == lookup(radio))
    url = "spinel+hdlc+uart://" + path + "?uart-baudrate=" + str(profile["baud"]) + "&uart-exclusive"
    if profile["flow"]:
        url += "&uart-flow-control"
    return [DAEMON, "-I", "wpan0", "-B", lan, "--data-path", "/var/lib/sa02m-thread/" + uid, url]


def publish_claim(uid, target=CLAIM):
    part = target.with_suffix(".new")
    with part.open("x", encoding="ascii") as claim:
        os.fchmod(claim.fileno(), 0o640)
        claim.write(uid)
    part.replace(target)


def start():
    sys.path.insert(0, "/opt/sa02m-radio")
    from discovery import scan
    from network import stable_port
    require(os.geteuid() == 0)
    from multipan import guard, physical, validate, validate_lan
    from multipan_host import supervise
    with guard():
        cfg = validate(read_profile(PROFILE))
        items = scan()
        args = arguments({k:v for k,v in cfg.items() if k != "mode"}, items, panel(), stable_port)
        radio = next(r for r in items if r["id"] == cfg["id"])
        if cfg.get("mode") == "multipan":
            physical(items, cfg["id"])
        if radio["variant"] == "sonoff":
            require(cfg["flow"] is False)
        validate_lan(cfg["lan"])
        socket.if_nametoindex(cfg["lan"])
        os.umask(0o077)
        state = Path(args[-2])
        state.mkdir(mode=0o700, exist_ok=True)
        st = state.lstat()
        require(stat.S_ISDIR(st.st_mode) and st.st_uid == 0 and stat.S_IMODE(st.st_mode) == 0o700)
        # Keep the claim until systemd has reaped the entire process group.
        publish_claim(cfg["id"])
    supervise(cfg, radio, args, scan)


if __name__ == "__main__":
    if sys.argv[1:] == ["--cleanup"]:
        require(os.geteuid() == 0)
        sys.path.insert(0, "/opt/sa02m-radio")
        from multipan_host import cleanup_after_kill
        cleanup_after_kill()
    else:
        require(len(sys.argv) == 1)
        start()
