"""Exclusive ownership of one USB RCP, plus a separate virtual EZSP endpoint."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat

PROFILE = Path("/etc/sa02m-thread.json")
RUNTIME = Path("/run/sa02m-thread")
READY = RUNTIME / "multipan.json"
AGENT = "/opt/sa02m-multipan/otbr-agent"
INSTANCE = "cpcd_0"
OT_URL = f"spinel+cpc://{INSTANCE}?iid=2&iid-list=0"
ZB_URL = f"spinel+cpc://{INSTANCE}?iid=1&iid-list=0"
UID = re.compile("[0-9a-f]{16}")
SERIAL = re.compile(r"/dev/serial/by-id/[A-Za-z0-9._:+-]{3,200}")
PORT = re.compile(r"/dev/pts/[0-9]{1,7}")
LAN = ("eth0", "eth1", "br-sa")
BAUD = (115200, 230400, 460800, 921600)
BUS_ERRORS = (OSError, ValueError, TypeError, KeyError, RecursionError)


def require(ok, code="invalid"):
    if not ok:
        raise ValueError(code)


def unique(pairs):
    obj = dict(pairs)
    require(len(pairs) == len(obj))
    return obj


def document(path):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        require(stat.S_ISREG(st.st_mode) and not st.st_uid and st.st_nlink == 1 and
                not st.st_mode & 0o022 and 0 < st.st_size <= 1024)
        data = f.read(1025)
        require(len(data) == st.st_size)
        value = json.loads(data.decode(), object_pairs_hook=unique)
        require(type(value) is dict)
        return value


def validate(profile):
    require(type(profile) is dict)
    combined = profile.get("mode") == "multipan"
    expected = {"id", "serial", "baud", "flow", "lan"}
    require(set(profile) == (expected | {"mode"} if combined else expected))
    require(type(profile["id"]) is str and UID.fullmatch(profile["id"]))
    require(type(profile["serial"]) is str and SERIAL.fullmatch(profile["serial"]))
    require(type(profile["baud"]) is int and profile["baud"] in BAUD)
    require(type(profile["flow"]) is bool and profile["lan"] in LAN)
    if combined:
        require(not profile["flow"] and profile["baud"] != 230400)
    return profile


def validate_lan(lan, sys_net=Path("/sys/class/net"), ip6=Path("/proc/net/if_inet6")):
    """Only bind an unenslaved LAN or the bridge built by our Ethernet manager."""
    require(lan in LAN)
    dev = sys_net / lan
    require(dev.is_dir() and not (dev / "master").is_symlink(), "conflict")
    if lan == "br-sa":
        require((dev / "bridge").is_dir() and
                (dev / "ifalias").read_text().strip() == "sa02m-bridge-v1" and
                {p.name for p in (dev / "brif").iterdir()} == {"eth0", "eth1"} and
                all((sys_net / name / "master").resolve(strict=True) == dev.resolve(strict=True)
                    for name in ("eth0", "eth1")), "conflict")
    else:
        require((dev / "device").exists(), "conflict")
    # Kernel interface flags IFA_F_DADFAILED and IFA_F_TENTATIVE.
    for line in ip6.read_text().splitlines():
        row = line.split()
        if len(row) == 6 and row[5] == lan and not int(row[4], 16) & 0x48:
            if ipaddress.IPv6Address(int(row[0], 16)).is_link_local:
                return
    raise ValueError("conflict")


def physical(rows, uid):
    selected = [r for r in rows if r["id"] == uid]
    require(len(selected) == 1, "identity")
    radio = selected[0]
    require(radio["variant"] == "sonoff" and radio["protocol"] == "thread" and
            radio["stack"] == "otrcp" and radio["name"].lower() == "sonoff dongle plus mg24" and
            radio["persistent"] and not radio["issue"] and radio["port"] and
            re.fullmatch("[0-9]{1,5}", radio["generation"]), "identity")
    return radio


def virtual_id(uid):
    return hashlib.sha256(("multipan/ezsp/" + uid).encode()).hexdigest()[:16]


def proof(profile):
    marker = document(READY)
    require(marker["id"] == profile["id"] and marker["serial"] == profile["serial"]
            and type(marker["pid"]) is int and marker["pid"] > 1 and PORT.fullmatch(marker["pty"]))
    require(stat.S_ISCHR(Path(marker["pty"]).lstat().st_mode))
    return marker


def project(rows):
    """Hide raw Ember on a configured CPC link even before its daemons start."""
    try:
        profile = document(PROFILE)
    except BUS_ERRORS:
        return rows
    if profile.get("mode") != "multipan":
        return rows
    try:
        validate(profile)
        radio = physical(rows, profile["id"])
    except BUS_ERRORS:
        return rows
    ready = False
    try:
        ready = proof(profile)["generation"] == radio["generation"]
    except BUS_ERRORS:
        pass
    uid = virtual_id(radio["id"])
    return [dict(r, id=uid, resource=uid, multipan=True, confirm=True,
                 name="SONOFF MG24 · MultiPAN", issue=r["issue"] or ("" if ready else "busy"))
            if r["protocol"] == "zigbee" and r["resource"] == radio["resource"]
            else r for r in rows]


def virtual_port(adapter, inventory):
    from network import Refusal
    try:
        profile = validate(document(PROFILE))
        require(profile.get("mode") == "multipan" and adapter in inventory and not adapter["issue"])
        radio = physical(inventory, profile["id"])
        require(adapter.get("multipan") and adapter["id"] == virtual_id(radio["id"])
                and adapter["generation"] == radio["generation"] and radio["port"] == adapter["port"])
        marker = proof(profile)
        require(marker["generation"] == radio["generation"])
        return marker["pty"]
    except BUS_ERRORS:
        raise Refusal("identity") from None


def verify_peer(pid, args, path):
    """After SO_PEERCRED, match a root-published PID, radio URL, profile and USB generation."""
    try:
        from discovery import scan
        from network import stable_port
        profile = validate(document(PROFILE))
        require(profile.get("mode") == "multipan" and profile["serial"] == path)
        marker = proof(profile)
        radio = physical(scan(), profile["id"])
        return (args[0] == AGENT and marker["pid"] == pid and
                marker["generation"] == radio["generation"] and stable_port(radio) == path and
                [a for a in args if a.startswith("spinel+")] == [OT_URL])
    except BUS_ERRORS + (IndexError,):
        return False


def guard(path=Path("/run/sa02m-pmg24.lock")):
    import fcntl
    lock = os.fdopen(os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW), "rb")
    try:
        st = os.fstat(lock.fileno())
        require(stat.S_ISREG(st.st_mode) and not st.st_uid and st.st_nlink == 1 and
                not st.st_mode & 0o022, "permission")
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return lock
    except BaseException:
        lock.close()
        raise


def panel():
    import socket
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(3)
        peer.connect("/run/sa02m-radio-api.sock")
        peer.sendall(b"GET\n")
        with peer.makefile("rb") as stream:
            payload = stream.readline(2**20)
            require(payload.endswith(b"\n"), "unavailable")
            result = json.loads(payload, object_pairs_hook=unique)
            require(result["ok"] is True, "unavailable")
            return result
