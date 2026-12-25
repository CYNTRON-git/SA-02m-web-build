#!/usr/bin/python3
"""SA-02m identity capture, same-board verification and pre-upgrade MAC pinning.

No network, request-code lookup or inventory mutation. A snapshot must travel
over an authenticated channel to a private store. Its hashes check integrity,
not the identity of the operator supplying it.
"""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile
import time

DEFAULT = "/opt/mplc4/server/mplc.key"
ALTERNATES = ("/opt/mplc4/license.key", "/opt/mplc4/mplc.key")
MAX_KEY = 1024 * 1024
MAC_CONF = Path("/etc/sa02m-mac.conf")
STATUS = Path("/run/sa02m-mplc-license.json")
READY = Path("/run/sa02m-eth0-mac-ready")
FIELDS = ("lic_number", "points", "clients")
HARDWARE = ("sid", "cid", "device_id", "serial_number", "profile")
MAC = r"(?:[0-9a-f]{2}:){5}[0-9a-f]{2}"
TOKEN = r"[a-zA-Z0-9_.-]{1,64}"


class Refusal(ValueError):
    """Message is safe for an operator. Never include arbitrary file contents."""


def require(condition, reason):
    if not condition:
        raise Refusal(reason)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def parse(raw):
    def pairs(entries):
        data = dict(entries)
        require(len(data) == len(entries), "duplicate JSON field")
        return data
    try:
        result = json.loads(raw.decode("utf-8"), object_pairs_hook=pairs)
    except (ValueError, RecursionError):
        raise Refusal("invalid JSON record") from None
    require(type(result) is dict, "not a JSON record")
    return result


def regular(path, limit, private=False):
    """Reject special files and links before reading, bind to an open inode."""
    require(path.resolve() == path.absolute(), "unexpected link in path")
    before = path.lstat()
    require(stat.S_ISREG(before.st_mode) and before.st_nlink == 1
            and 0 < before.st_size <= limit and not before.st_mode & 0o022,
            "unsafe or empty file")
    if private:
        require(before.st_uid == os.geteuid() and stat.S_IMODE(before.st_mode) == 0o600,
                "private file must be owned by the caller and mode 0600")
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as stream:
        data = stream.read(limit + 1)
        now = os.fstat(fd)
        require(os.path.samestat(before, now) and before.st_ctime_ns == now.st_ctime_ns
                and len(data) == before.st_size and os.path.samestat(now, path.lstat()),
                "file changed during inspection")
    return data, now


def key_path(name):
    require(type(name) is str and len(name) <= 256
            and re.fullmatch(r"/(?:opt|var/lib|etc)/(?:[A-Za-z0-9_-][A-Za-z0-9._-]*/)+[A-Za-z0-9_-][A-Za-z0-9._-]*\.key", name),
            "expected absolute MPLC key path under /opt, /etc or /var/lib")
    return Path(name)


def read_key(name):
    target = key_path(name)
    present = []
    for candidate in sorted({target, Path(DEFAULT), *(Path(s) for s in ALTERNATES)}):
        require(candidate.resolve() == candidate, "linked MPLC key path")
        try:
            candidate.lstat()
        except FileNotFoundError:
            continue
        present.append(candidate)
    if not present:
        return b""
    require(present == [target], "conflicting MPLC key paths or wrong configured path")
    data = regular(target, MAX_KEY)[0]
    require(data.strip() and data.strip(b"\x00") and data.strip(b"\xff"), "invalid MPLC key file")
    return data


def valid_mac(value):
    require(type(value) is str and re.fullmatch(MAC, value), "invalid Ethernet address")
    number = int(value.replace(":", ""), 16)
    require(number and not number & (1 << 40), "zero or multicast Ethernet address")
    return number


def successor(mac):
    number = valid_mac(mac) + 1
    require(number < 1 << 48, "Ethernet address overflow")
    value = number.to_bytes(6, "big").hex(":")
    valid_mac(value)
    return value


def check_id(board):
    for name in ("sid", "cid"):
        value = board[name]
        require(type(value) is str and re.fullmatch("[0-9a-f]{32}", value)
                and value not in ("0"*32, "f"*32), "invalid " + name)
    for name in ("serial_number", "device_id"):
        value = board[name]
        require(type(value) is str and re.fullmatch(TOKEN, value)
                and value.strip("0") and value.lower().strip("f"), "invalid " + name)
    require(board["profile"] in ("sa02m-1eth", "sa02m-2eth"), "invalid board profile")
    require(type(board["ifindex"]) is int and board["ifindex"] > 0, "invalid eth0 index")
    successor(board["eth0"])
    if board["eth1"] is not None:
        valid_mac(board["eth1"])
        require(board["eth1"] != board["eth0"], "duplicate Ethernet addresses")


def board_profile():
    # Factory reset clears the serial profile only. Match scripts/lib.sh for
    # that case, but never guess a profile from the number of current links.
    def read(file):
        data, st = regular(Path(file), 4096)
        require(st.st_uid == os.geteuid(), "untrusted hardware profile")
        return data.decode("ascii").strip()

    hw = read("/etc/sa02m_hw_variant.conf")
    m = re.fullmatch("SA02M_HW_VARIANT=(sa02m-[12]eth)", hw)
    require(m, "invalid hardware profile")
    serial = "/etc/sa02m_serial_profile.conf"
    if os.path.lexists(Path(serial)):
        require(read(serial) == "SA02M_SERIAL_PROFILE=" + m[1], "conflicting board profiles")
    return m[1]


def hardware():
    with Path("/sys/bus/nvmem/devices/sunxi-sid0/nvmem").open("rb", buffering=0) as f:
        sid = f.read(16).hex()
    cid = Path("/sys/block/mmcblk2/device/cid").read_text().strip().lower()
    device = Path("/proc/device-tree/serial-number").read_bytes().rstrip(b"\0").decode("ascii").strip()
    cpus = re.findall(r"^Serial\s*:\s*(\w+)\s*$", Path("/proc/cpuinfo").read_text(), re.M)
    require(len(cpus) <= 1, "ambiguous CPU serial")
    serial = cpus[0] if cpus else device
    cloud = Path("/run/sa02m-cloud-status.json")
    if cloud.exists():
        current = parse(regular(cloud, 65536)[0]).get("serial")
        require(current in (None, "") or str(current) == serial, "cloud serial and hardware serial disagree")
    profile = board_profile()
    net = Path("/sys/class/net")
    board = dict(sid=sid, cid=cid, device_id=device, serial_number=serial, profile=profile,
                 eth0=(net/"eth0/address").read_text().strip(),
                 ifindex=int((net/"eth0/ifindex").read_text()),
                 eth1=(net/"eth1/address").read_text().strip() if (net/"eth1").exists() else None)
    check_id(board)
    return board


def runtime():
    props = subprocess.check_output(
        ["/usr/bin/systemctl", "show", "mplc4.service", "--property=ActiveState,Type,MainPID,"
         "ExecMainStartTimestampMonotonic,ControlGroup"], text=True, timeout=5, stderr=subprocess.DEVNULL)
    values = dict(s.split("=", 1) for s in props.splitlines() if "=" in s)
    main = int(values.get("MainPID", "0"))
    start = int(values.get("ExecMainStartTimestampMonotonic", "0"))*1000
    require(values.get("ActiveState") == "active" and start > 0, "MPLC service is not running")
    if main > 1:
        require(Path(f"/proc/{main}").is_dir(), "MPLC process is missing")
        return (start, main)
    # The stock oneshot wrapper may have exited. Require a live MPLC child
    # in its own cgroup and use the child's actual start, not just the unit.
    require(values.get("Type") == "oneshot" and values.get("ControlGroup") == "/system.slice/mplc4.service",
            "MPLC runtime PID unavailable")
    members = Path("/sys/fs/cgroup/system.slice/mplc4.service/cgroup.procs")
    pids = []
    for text in members.read_text().split():
        proc = Path("/proc") / str(int(text))
        if (proc/"comm").read_text().strip() not in {"mplc", "mplc4", "mplc_monitor", "mplc.bin", "mplc4.bin"}:
            continue
        ticks = int((proc/"stat").read_text().rsplit(")", 1)[1].split()[19])
        start = max(start, ticks * 10**9 // os.sysconf("SC_CLK_TCK"))
        pids.append(int(text))
    require(pids, "no live MPLC process in wrapper cgroup")
    return (start, *sorted(pids))


def positive(n):
    return type(n) is int and 0 < n <= 4294967295


def license_data(record):
    verdict = record.get("activated")
    require(type(verdict) is bool, "missing MPLC verdict")
    if not verdict:
        require(record.get("lic_number") is None or (type(record.get("lic_number")) is int and record["lic_number"] == 0), "MPLC reported an inactive numbered license")
        return {"activated": False}
    require(all(positive(record.get(k)) for k in FIELDS), "incomplete MPLC license")
    return {"activated": True, **{k:record[k] for k in FIELDS}}


def fresh_status():
    before = runtime()
    data, st = regular(STATUS, 4096)
    age = time.time_ns() - st.st_mtime_ns
    require(st.st_uid == os.geteuid() and 0 <= age <= time.monotonic_ns() - before[0]
            and runtime() == before, "MPLC status is stale or its process changed")
    return license_data(parse(data)), before, st.st_mtime_ns


def prior_mac():
    if not os.path.lexists(MAC_CONF):
        return None
    st = MAC_CONF.lstat()
    require(st.st_uid == os.geteuid() and stat.S_ISREG(st.st_mode) and not st.st_mode & 0o022 and st.st_nlink == 1,
            "unsafe MAC configuration")
    if not st.st_size:
        return None
    data = {}
    text = regular(MAC_CONF, 4096)[0].decode("utf-8")
    require("\x00" not in text, "binary MAC configuration")
    for raw in text.splitlines():
        s = re.sub(r"(?:^|\s+)#.*", "", raw).strip()
        if not s:
            continue
        m = re.fullmatch(r"""SA02M_MAC_(ETH[01])\s*=\s*(["']?)([0-9a-fA-F:]*)\2""", s)
        require(m and m[1] not in data, "bad or duplicate MAC override")
        data[m[1]] = m[3].lower()
    primary = data.get("ETH0") or None
    if primary:
        valid_mac(primary)
    if data.get("ETH1"):
        require(primary and data["ETH1"] == successor(primary), "conflicting eth1 override")
    return primary


def consistent_mac(observed, expected):
    if expected:
        valid_mac(expected)
        require(observed == expected, f"eth0 {observed} differs from registered MAC {expected}")


def observe(name):
    start = hardware()
    previous = prior_mac()
    consistent_mac(start["eth0"], previous)
    status, instance, stamp = fresh_status()
    key = read_key(name)
    if key:
        require(key_path(name).stat().st_mtime_ns <= stamp, "MPLC file changed after the license verdict")
    if status["activated"]:
        require(key, "active MPLC license without its configured file")
    require(start == hardware() and previous == prior_mac() and key == read_key(name)
            and fresh_status() == (status, instance, stamp), "identity changed during observation")
    return start, status, key, previous


def pin_active(name):
    # An appliance without MPLC should remain updatable. No FEL admission
    # follows from this shortcut. A key or evidence of activation fails closed.
    prior_mac()
    if not read_key(name):
        if not os.path.lexists(STATUS) or parse(regular(STATUS, 4096)[0]).get("activated") is False:
            return False
    board, status, _, previous = observe(name)
    require(status["activated"], "unconfirmed license file, refusing automatic pin")
    if previous is None:
        with tempfile.NamedTemporaryFile(dir=MAC_CONF.parent, delete=False) as tmp:
            path = Path(tmp.name)
            try:
                tmp.write(("SA02M_MAC_ETH0=" + board["eth0"] + "\n").encode())
                tmp.flush()
                os.fchmod(tmp.fileno(), 0o600)
                os.fsync(tmp.fileno())
                require(prior_mac() is None and hardware() == board, "MAC changed before pinning")
                os.replace(path, MAC_CONF)
                sync_dir(MAC_CONF.parent)
            finally:
                path.unlink(missing_ok=True)
    require(prior_mac() == board["eth0"], "MAC readback failed")
    return True


def sync_dir(path):
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def sid_mac(sid):
    suffix = bytes.fromhex(sid[-8:])
    require(suffix not in (bytes(4), b"\xff"*4), "invalid SID suffix")
    return (b"\x02\x53" + suffix[:3] + bytes([suffix[3] & 254])).hex(":")


def check_file(size, digest):
    require(type(size) is int and 0 <= size <= MAX_KEY, "invalid key size")
    require((size == 0 and digest is None) or
            (size and type(digest) is str and re.fullmatch("[0-9a-f]{64}", digest)),
            "invalid key digest")


def align_card(board, card, lic):
    # A redacted HardPy projection, never a database row or a key value.
    required = {"device_id", "serial_number", "mac", "service_license_number",
                "license_number", "points", "clients", "db_type", "key_size", "key_sha256"}
    require(type(card) is dict and set(card) == required, "expect a redacted issuance card")
    valid_mac(card["mac"])
    consistent_mac(board["eth0"], card["mac"])
    require(all(card[k] == board[k] for k in ("device_id", "serial_number")),
            "issuance card does not belong to this device")
    for field in ("license_number", "service_license_number"):
        number = card[field]
        require(type(number) in (int, str) and re.fullmatch("[0-9]{1,12}", str(number))
                and positive(int(number)), "invalid " + field)
    require(positive(card["points"]) and positive(card["clients"])
            and card["db_type"] in ("embedded", "external"), "invalid issuance card license type")
    check_file(card["key_size"], card["key_sha256"])
    require(all(card[k] == board[k] for k in ("key_size", "key_sha256")),
            "issuance card file digest or length disagrees")
    if lic["activated"]:
        expected = {"lic_number": int(card["service_license_number"]),
                    "points": card["points"], "clients": card["clients"]}
        compare_license(lic, expected)


def compare_license(actual, expected):
    require(actual["activated"], "MPLC license not activated")
    for field in FIELDS:
        require(actual[field] == expected[field], "MPLC mismatch in " + field)


def validate(data):
    fields = {"schema", *HARDWARE, "eth0", "eth1", "ifindex", "key_path",
              "key_size", "key_sha256", "license", "mode", "card"}
    require(type(data) is dict and set(data) == fields
            and type(data["schema"]) is int and data["schema"] == 1, "unexpected identity format")
    check_id(data)
    key_path(data["key_path"])
    check_file(data["key_size"], data["key_sha256"])
    lic = data["license"]
    require(type(lic) is dict and license_data(lic) == lic, "invalid license record")
    if data["card"] is not None:
        align_card(data, data["card"], lic)
    if lic["activated"]:
        require(data["mode"] == "active" and data["key_size"], "active license requires a file")
    elif data["card"] is not None:
        require(data["mode"] == "pending", "unconfirmed license requires pending mode")
    else:
        require(data["mode"] == "new" and data["key_size"] == 0, "unexpected unconfirmed key")
        consistent_mac(data["eth0"], sid_mac(data["sid"]))
    return data


def build_record(name, card):
    board, license_state, key, pinned = observe(name)
    mode = "active" if license_state["activated"] else ("pending" if card is not None else "new")
    require(mode != "new" or not pinned, "existing MAC pin without a confirmed license or card")
    obj = dict(board, schema=1, mode=mode, card=card, license=license_state,
               key_path=name, key_size=len(key), key_sha256=sha(key) if key else None)
    return validate(obj), key


def encode(data):
    return (json.dumps(data, sort_keys=True, separators=(",", ":")) + "\n").encode()


def manifest(meta, key):
    text = sha(meta) + "  identity.json\n"
    if key:
        text += sha(key) + "  mplc.key\n"
    return text.encode()


def load_snapshot(directory: Path) -> dict:
    """Validate all files, including board binding and the MPLC summary."""
    directory = Path(directory).absolute()
    st = directory.lstat()
    require(directory.resolve() == directory and stat.S_ISDIR(st.st_mode)
            and st.st_uid == os.geteuid() and stat.S_IMODE(st.st_mode) == 0o700,
            "private directory must be owned by the caller and mode 0700")
    meta = regular(directory/"identity.json", 8192, True)[0]
    hashes = regular(directory/"SHA256SUMS", 256, True)[0]
    record = validate(parse(meta))
    names = {"identity.json", "SHA256SUMS"}
    key = b""
    if record["key_size"]:
        names.add("mplc.key")
        key = regular(directory/"mplc.key", MAX_KEY, True)[0]
        require(len(key) == record["key_size"] and sha(key) == record["key_sha256"],
                "snapshot key changed")
    require({p.name for p in directory.iterdir()} == names and manifest(meta, key) == hashes,
            "snapshot file list or checksum mismatch")
    return record


def capture(directory, name, card):
    record, key = build_record(name, card)
    meta = encode(record)
    require(directory.parent.resolve() == directory.parent
            and not os.path.lexists(directory), "need a new non-linked private path")
    directory.mkdir(mode=0o700)
    for fname, raw in (("identity.json", meta), ("mplc.key", key), ("SHA256SUMS", manifest(meta, key))):
        if raw:
            with os.fdopen(os.open(directory/fname, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW,
                                   0o600), "wb") as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
    sync_dir(directory)
    sync_dir(directory.parent)
    require(load_snapshot(directory) == record, "snapshot readback failed")
    return record


def verify(directory, name):
    before = load_snapshot(directory)
    now, lic, key, _ = observe(name)
    for field in HARDWARE:
        require(before[field] == now[field], "wrong board or profile, mismatch in " + field)
    consistent_mac(now["eth0"], before["eth0"])
    if now["eth1"] is not None or before["eth1"] is not None:
        require(now["eth1"] == successor(now["eth0"]), "eth1 missing or inconsistent")
    ready = regular(READY, 128, private=True)[0]
    require(ready == f'{now["ifindex"]} {now["eth0"]}\n'.encode(), "eth0 readiness marker mismatch")
    if before["key_size"]:
        require(before["key_sha256"] == sha(key) and before["key_size"] == len(key),
                "restored license file mismatch")
    mode = before["mode"]
    if mode == "active":
        compare_license(lic, before["license"])
    elif mode == "pending":
        if lic["activated"]:
            require(key, "pending file missing")
            card = before["card"]
            compare_license(lic, dict(lic_number=int(card["service_license_number"]),
                                      points=card["points"], clients=card["clients"]))
            mode = "active"
        elif not before["key_size"]:
            require(not key, "unexpected file while waiting for activation")
    else:
        require(not key and not lic["activated"], "unexpected license on a new device")
    return dict(before, mode=mode, license=lic, eth1=now["eth1"], ifindex=now["ifindex"])


def public(record):
    """Only allowlisted card fields appear on the operator's terminal."""
    card = record["card"] or {}
    return dict(mode=record["mode"], serial_number=record["serial_number"],
                eth0=record["eth0"], eth1=record["eth1"], profile=record["profile"],
                license=record["license"], db_type=card.get("db_type"),
                stock_number=card.get("license_number"))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    sub = parser.add_subparsers(dest="operation", required=True)
    cap = sub.add_parser("capture")
    cap.add_argument("--output", required=True, type=Path)
    cap.add_argument("--card", type=Path)
    inspect = sub.add_parser("status")
    inspect.add_argument("--card", type=Path)
    ver = sub.add_parser("verify")
    ver.add_argument("--snapshot", type=Path, required=True)
    pin = sub.add_parser("pin-active")
    check = sub.add_parser("check")
    check.add_argument("--snapshot", type=Path, required=True)
    for cmd in (cap, ver, pin, inspect):
        cmd.add_argument("--key-path", default=DEFAULT)
    args = parser.parse_args()
    os.umask(0o077)
    try:
        if args.operation == "check":
            record = load_snapshot(args.snapshot)
        else:
            require(os.geteuid() == 0, "run as root on the controller")
            if args.operation == "pin-active":
                pin_active(args.key_path)
                return 0
            if args.operation in ("capture", "status"):
                card = parse(regular(args.card, 4096)[0]) if args.card else None
                if args.operation == "status":
                    record = build_record(args.key_path, card)[0]
                else:
                    record = capture(args.output.absolute(), args.key_path, card)
            else:
                record = verify(args.snapshot, args.key_path)
        print(json.dumps(public(record), sort_keys=True))
        if args.operation in ("verify", "status") and record["mode"] == "pending":
            return 2
        return 0
    except Refusal as exc:
        print("MPLC check refused:", exc, file=sys.stderr)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError):
        print("Cannot verify MPLC data or hardware, preserve the backup", file=sys.stderr)
    return 1


if __name__ == "__main__":
    sys.exit(main())
