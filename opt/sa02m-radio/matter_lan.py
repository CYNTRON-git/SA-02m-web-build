#!/usr/bin/python3.12 -IB
"""Reversible IPv6 link-local on one explicitly selected Matter LAN."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from multipan import BUS_ERRORS, LAN, RUNTIME, document, guard, require, unique

SYS = Path("/sys/class/net")
CONF = Path("/proc/sys/net/ipv6/conf")
ADDR = Path("/proc/net/if_inet6")
PROFILE = Path("/var/lib/sa02m-matter-lan/profile.json")
JOURNAL = Path("/run/sa02m-matter-lan/state.json")
EXPORT = Path("/var/lib/sa02m-export/config.json")
ACTIVE = Path("/run/sa02m-export/active")
NFT = "/usr/sbin/nft"
TABLE = "sa02m_matter_lan"
SETTINGS = ("accept_ra", "accept_redirects", "autoconf", "router_solicitations")
ERRORS = ("invalid", "permission", "busy", "conflict", "unavailable", "dependencies")


def private(path, obj):
    directory = path.parent
    if path in (PROFILE, JOURNAL) and not directory.exists():
        directory.mkdir(mode=0o700)
    st = directory.lstat()
    require(stat.S_ISDIR(st.st_mode) and not st.st_uid and not st.st_mode & 0o022, "permission")
    with tempfile.NamedTemporaryFile(dir=directory, delete=False) as f:
        stage = Path(f.name)
        try:
            f.write(json.dumps(obj, separators=(",", ":")).encode("ascii"))
            f.flush()
            os.fsync(f.fileno())
            stage.replace(path)
        finally:
            stage.unlink(missing_ok=True)
    sync_dir(directory)


def sync_dir(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def load(path):
    try:
        obj = document(path)
        require(obj["lan"] in LAN and type(obj["v"]) is int and obj["v"] == 1, "conflict")
        if path == PROFILE:
            require(set(obj) == {"v","lan"}, "conflict")
        else:
            require(set(obj) == {"v","lan","index","tag","prior","filter"} and
                    type(obj["index"]) is int and obj["index"] > 0 and
                    re.fullmatch("m[0-9a-f]{16}", obj["tag"]) and
                    type(obj["prior"]) is dict and obj["prior"].keys() == set(SETTINGS) and
                    all(type(value) is int and -1 <= value <= 2147483647 for value in obj["prior"].values())
                    and re.fullmatch("([0-9a-f]{64})?", obj["filter"]), "conflict")
        return obj
    except FileNotFoundError:
        return None
    except BUS_ERRORS:
        raise ValueError("conflict") from None


def number(path):
    raw = path.read_text().strip()
    return int(raw, 16 if raw.startswith("0x") else 10)


def index(lan):
    return number(SYS / lan / "ifindex")


def topology(lan):
    require(lan in LAN)
    nic = SYS / lan
    if not nic.exists():
        return "missing"
    if (nic / "master").is_symlink():
        return "conflict"
    if lan == "br-sa":
        if (not (nic / "bridge").is_dir() or
                (nic / "ifalias").read_text().strip() != "sa02m-bridge-v1" or
                {d.name for d in (nic / "brif").iterdir()} != {"eth0", "eth1"} or
                not all((SYS / name / "master").resolve(strict=True) == nic.resolve(strict=True)
                        for name in ("eth0", "eth1"))):
            return "conflict"
    elif not (nic / "device").exists():
        return "conflict"
    return "available"


def ip6(lan):
    records = []
    for line in ADDR.read_text().splitlines():
        fields = line.split()
        if len(fields) == 6 and fields[-1] == lan:
            records.append((ipaddress.IPv6Address(int(fields[0], 16)), int(fields[4], 16)))
    return records


def port(lan, owned):
    kind = topology(lan)
    if kind != "available":
        return kind, ""
    cfg = CONF / lan
    disabled = number(cfg / "disable_ipv6")
    data = ip6(lan)
    if not owned or owned["lan"] != lan or owned["index"] != index(lan):
        return ("off" if disabled == 1 and not data else "foreign"), ""
    if disabled or any(number(cfg / key) != 0 for key in SETTINGS):
        return "conflict", ""
    if any(not ip.is_link_local or flags & 8 for ip, flags in data):
        return "conflict", ""
    # A link-local address may outlive carrier. Leave the profile and the
    # filter armed so cable loss never causes a radio restart or a stale IP.
    carrier = SYS / lan / "carrier"
    try:
        if carrier.exists() and number(carrier) != 1:
            return "waiting", ""
    except OSError:  # carrier reports EINVAL on an administratively down port
        return "waiting", ""
    stable = [ip for ip, flags in data if not flags & 0x40]
    return ("ready", str(stable[0])) if len(stable) == 1 else ("waiting", "")


def nft(*args, script=None, missing=False):
    result = subprocess.run([NFT,*args], input=script, capture_output=True, timeout=3,
                            text=True, env={"PATH":"/usr/sbin:/usr/bin:/sbin:/bin","LC_ALL":"C"})
    if missing and result.returncode and "No such file or directory" in result.stderr:
        return None
    require(result.returncode == 0, "dependencies")
    return result.stdout


def firewall(lan, tag):
    require(lan in LAN and re.fullmatch(r"m[0-9a-f]{16}",tag))
    return (f'create table ip6 {TABLE}\n'
            f'add chain ip6 {TABLE} {tag} {{ type filter hook input priority -27; policy accept; }}\n'
            f'add rule ip6 {TABLE} {tag} iifname "{lan}" ct state established,related accept\n'
            f'add rule ip6 {TABLE} {tag} iifname "{lan}" meta l4proto 58 accept\n'
            f'add rule ip6 {TABLE} {tag} iifname "{lan}" ip6 saddr fe80::/10 udp dport {{ 5353, 5540 }} accept\n'
            f'add rule ip6 {TABLE} {tag} iifname "{lan}" drop\n')


def inspect(journal):
    raw = nft("-j", "-a", "list", "table", "ip6", TABLE, missing=True)
    if raw is None:
        return None
    require(journal is not None, "conflict")
    entries = json.loads(raw,object_pairs_hook=unique)["nftables"]
    require(type(entries) is list and all(type(e) is dict and len(e)==1 for e in entries), "conflict")
    items = [entry for entry in entries if "metainfo" not in entry]
    require(len(items) == 6 and [next(iter(it)) for it in items] ==
            ["table", "chain", "rule", "rule", "rule", "rule"], "conflict")
    handle = items[0]["table"]["handle"]
    require(type(handle) is int and handle > 0 and items[1]["chain"]["name"] == journal["tag"] and
            all(it["rule"]["chain"] == journal["tag"] for it in items[2:]), "conflict")
    digest = hashlib.sha256(json.dumps(items, sort_keys=True).encode("ascii")).hexdigest()
    require(not journal["filter"] or journal["filter"] == digest, "conflict")
    return digest, handle


def write(journal, key, value):
    lan = journal["lan"]
    require(index(lan) == journal["index"], "conflict")
    file = CONF / lan / key
    file.write_text(str(value)+"\n")
    require(number(file) == value, "conflict")


def revert(journal):
    lan = journal["lan"]
    cfg = CONF / lan
    same = (SYS / lan).exists() and index(lan) == journal["index"]
    if same:
        rows = ip6(lan)
        require(len(rows) <= 1 and all(ip.is_link_local for ip, _ in rows), "conflict")
        for key, original in journal["prior"].items():
            require(number(cfg / key) in (0, original), "conflict")
        if number(cfg / "disable_ipv6") == 0:
            write(journal, "disable_ipv6", 1)
        for key, original in journal["prior"].items():
            if number(cfg / key) != original:
                write(journal, key, original)
    current = inspect(journal)
    if current:
        nft("delete", "table", "ip6", "handle", str(current[1]))
    JOURNAL.unlink(missing_ok=True)


def activate(lan):
    require(topology(lan) == "available" and port(lan, None)[0] == "off", "conflict")
    require(inspect(None) is None, "conflict")
    cfg = CONF / lan
    require(number(cfg / "addr_gen_mode") in (0,2,3), "conflict")
    journal = dict(v=1, lan=lan, index=index(lan), tag="m"+secrets.token_hex(8),
                   prior={key:number(cfg / key) for key in SETTINGS}, filter="")
    private(JOURNAL, journal)
    try:
        nft("-f", "-", script=firewall(lan,journal["tag"]))
        snapshot = inspect(journal)
        require(snapshot, "dependencies")
        journal["filter"] = snapshot[0]
        private(JOURNAL, journal)
        require(port(lan,None)[0] == "off", "conflict")
        for key in SETTINGS:
            write(journal,key,0)
        write(journal,"disable_ipv6",0)
    except BaseException:
        revert(journal)
        raise


def quiescent():
    require(not (ACTIVE.exists() or (RUNTIME / "claim").exists() or
                 Path("/run/openthread-wpan0.sock").exists()), "busy")
    try:
        with os.fdopen(os.open(EXPORT, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK),"rb") as f:
            st = os.fstat(f.fileno())
            require(stat.S_ISREG(st.st_mode) and st.st_size < 1024*1024, "conflict")
            cfg = json.loads(f.read(1024*1024), object_pairs_hook=unique)
            require(type(cfg) is dict and cfg.get("enabled") is False, "busy")
    except FileNotFoundError:
        pass


def status():
    desired, owner = load(PROFILE), load(JOURNAL)
    lan = (desired or owner or {}).get("lan", "")
    state = "off" if not lan else "waiting"
    address = ""
    ports = []
    for name in LAN:
        try:
            value, addr = port(name, owner)
        except BUS_ERRORS:
            value, addr = "conflict", ""
        ports.append(dict(lan=name, state=value))
        if name == lan and value not in ("missing","off"):
            state, address = ("conflict" if value == "foreign" else value), addr
    if owner:
        try:
            if not desired or owner["lan"] != lan or not owner["filter"] or not inspect(owner):
                state,address = "conflict",""
        except BUS_ERRORS:
            state,address = "conflict",""
    return dict(ok=True,lan=lan,state=state,address=address,ports=ports)


def monitor():
    # A hot installation needs its observer now, without waiting for reboot.
    # Do not wait for the child while holding the same commissioning lock.
    subprocess.run(["/usr/bin/systemctl", "--no-block", "start", "sa02m-matter-lan.service"],
                   env={"PATH":"/usr/bin:/bin", "LC_ALL":"C"}, check=True,
                   timeout=4, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                   stderr=subprocess.DEVNULL)


def command(req):
    require(type(req) is dict)
    if req == {"action":"status"}:
        return status()
    require(set(req) == {"action","lan"} and req["action"] in ("enable","disable") and req["lan"] in LAN)
    lan = req["lan"]
    with guard():
        desired, owner = load(PROFILE), load(JOURNAL)
        if req["action"] == "enable":
            require(not desired and not owner, "conflict")
            quiescent()
            activate(lan)
            try:
                private(PROFILE, dict(lan=lan,v=1))
                monitor()
            except BaseException:
                PROFILE.unlink(missing_ok=True)
                revert(load(JOURNAL))
                raise
        else:
            require((desired or owner) and all(d is None or d["lan"] == lan for d in (desired,owner)), "conflict")
            quiescent()
            if desired:
                PROFILE.unlink()
                sync_dir(PROFILE.parent)
            if owner:
                revert(owner)
    return status()


def reconcile():
    with guard():
        desired, owner = load(PROFILE), load(JOURNAL)
        if not desired:
            if owner:
                revert(owner)
            return False
        lan = desired["lan"]
        if owner:
            require(owner["lan"] == lan, "conflict")
            if topology(lan) == "available" and index(lan) == owner["index"] and owner["filter"]:
                try:
                    fingerprint = inspect(owner)
                except BUS_ERRORS + (subprocess.SubprocessError,):
                    # Configuration drift is not authority to delete a foreign
                    # firewall. Withdraw only the address that this unit owns.
                    data = ip6(lan)
                    if (len(data) <= 1 and all(ip.is_link_local for ip, _ in data)
                            and number(CONF / lan / "disable_ipv6") == 0
                            and not any(number(CONF / lan / key) for key in SETTINGS)):
                        write(owner,"disable_ipv6",1)
                    raise
                if fingerprint:
                    require(not any(number(CONF / lan / key) for key in SETTINGS), "conflict")
                    if number(CONF / lan / "disable_ipv6"):
                        require(not ip6(lan), "conflict")
                        write(owner,"disable_ipv6",0)
                    return True
            revert(owner)
        if topology(lan) == "available":
            activate(lan)
        return True


def invoke(raw):
    try:
        require(0 < len(raw) <= 1024)
        return command(json.loads(raw.decode(),object_pairs_hook=unique))
    except BlockingIOError:
        error = "busy"
    except PermissionError:
        error = "permission"
    except (ValueError,TypeError,KeyError,RecursionError) as exc:
        error = str(exc) if str(exc) in ERRORS else "invalid"
    except Exception:
        error = "unavailable"
    return dict(ok=False,error=error)


if __name__ == "__main__":
    os.umask(0o077)
    if sys.argv[1:] == ["--restore"] and os.geteuid() == 0:
        while True:
            try:
                if not reconcile():
                    break
            except BUS_ERRORS + (subprocess.SubprocessError,):
                pass
            time.sleep(8)
    elif len(sys.argv) == 1 and os.geteuid() == 0:
        print(json.dumps(invoke(sys.stdin.buffer.read(1025)),separators=(",", ":")))
    else:
        print('{"ok":false,"error":"permission"}')
