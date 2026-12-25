#!/usr/bin/python3
"""Synchronise the Ethernet identity after canonical naming, before ifupdown."""
import fcntl
import os
from pathlib import Path
import re
import stat
import subprocess
import sys
import tempfile

CONFIG = Path("/etc/network")
OVERRIDE = Path("/etc/sa02m-mac.conf")
READY = Path("/run/sa02m-eth0-mac-ready")
LOCK = Path("/run/sa02m-net-identity.lock")
EARLY = Path("/usr/local/sbin/sa02m-pre-start.sh")
NET = Path("/sys/class/net")
STATUS = Path("/run/sa02m-mplc-license.json")
PIN = Path("/usr/local/sbin/sa02m-mplc-identity.py")
PORT = re.compile(rb"(?:eth|end)[01]")


def check_regular(path, size):
    st = path.lstat()
    if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_size > size
            or path.resolve() != path or st.st_uid != 0 or st.st_mode & 0o022):
        raise ValueError("untrusted network configuration")
    return st


def stripped(data):
    """Only remove active ownership of the Ethernet MAC. Preserve all other stanzas."""
    lan = False
    result = []
    for line in data.splitlines(keepends=True):
        words = line.split()
        if words:
            if words[0] == b"iface":
                lan = len(words) >= 2 and bool(PORT.fullmatch(words[1]))
            elif words[0] in (b"auto", b"allow-auto", b"allow-hotplug", b"mapping",
                              b"source", b"source-directory"):
                lan = False
            elif lan and words[0] == b"hwaddress":
                continue
        result.append(line)
    return b"".join(result)


def clean_stanzas(directory):
    paths = [directory / "interfaces", *sorted((directory / "interfaces.d").glob("*.conf"))]
    for path in paths:
        if not path.exists() and not path.is_symlink():
            continue
        # The canonical installer uses ordinary files. Leave unrelated virtual
        # interfaces to their own manager.
        if path.is_symlink() and path.name != "interfaces" and not PORT.fullmatch(path.stem.encode()):
            continue
        st = check_regular(path, 65536)
        data = path.read_bytes()
        out = stripped(data)
        if out == data:
            continue
        fd, name = tempfile.mkstemp(prefix=".sa02m-net-", dir=path.parent)
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchown(f.fileno(), st.st_uid, st.st_gid)
                os.fchmod(f.fileno(), stat.S_IMODE(st.st_mode))
                f.write(out)
                f.flush()
                os.fsync(f.fileno())
            now = path.lstat()
            if not os.path.samestat(st, now) or st.st_ctime_ns != now.st_ctime_ns:
                raise ValueError("network configuration changed")
            os.replace(name, path)
            dfd = os.open(path.parent, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(dfd)
            finally:
                os.close(dfd)
        finally:
            Path(name).unlink(missing_ok=True)


def protect_live_identity(retrying=False):
    # /run starts empty. A service restart with a status file is not an
    # ordinary cold boot. Verify and persist the *current* binding first.
    live = os.path.lexists(STATUS) or bool(int((NET / "eth0/flags").read_text().strip(), 16) & 1)
    if retrying and not live:
        # Retry can precede MPLC on a freshly restored controller. Do not
        # require a runtime verdict until the service has actually started.
        state = subprocess.check_output(
            ["/usr/bin/systemctl", "show", "--value", "--property=ActiveState", "mplc4.service"],
            text=True, timeout=8, stdin=subprocess.DEVNULL).strip()
        live = state != "inactive"
    if live:
        check_regular(PIN, 1024 * 1024)
        subprocess.run(["/usr/bin/python3", "-I", "-B", str(PIN), "pin-active"],
                       check=True, timeout=15, stdin=subprocess.DEVNULL)


def apply(mode):
    # No persistent worker. The boot and hotplug paths use the same lock.
    with open(LOCK, "a", encoding="ascii") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        # A timeout in ExecStart can prevent the first ExecStartPost entirely.
        # A retry must then establish both addresses, including on 1ETH.
        retrying = mode == "retry"
        if retrying:
            if not (NET / "eth0").exists():
                return
            mode = "late" if os.path.lexists(READY) else "boot"
        if mode == "boot":
            protect_live_identity(retrying)
            READY.unlink(missing_ok=True)
            clean_stanzas(CONFIG)
        elif mode == "late":
            if not (NET / "eth1").exists() or not READY.is_file():
                return
        else:
            raise ValueError("unknown mode")
        if OVERRIDE.exists() or OVERRIDE.is_symlink():
            check_regular(OVERRIDE, 4096)
        if not (NET / "eth0").exists():
            raise ValueError("canonical eth0 is unavailable")
        # Do not run an old pre-start (GPIO/RTC) as a MAC-only operation during
        # a partial update. Only launch the installed trusted implementation.
        if b"SA02M_MAC_MODE=$1" not in EARLY.read_bytes():
            raise ValueError("incompatible pre-start version")
        subprocess.run([str(EARLY), "--mac-only" if mode == "boot" else "--late-mac"],
                       check=True, timeout=45 if mode == "boot" else 8, env={"LC_ALL": "C", "PATH": "/usr/sbin:/usr/bin:/sbin:/bin"})


if __name__ == "__main__":
    if os.geteuid() or len(sys.argv) != 2:
        sys.exit(64)
    try:
        apply(sys.argv[1])
    except (ValueError, OSError, subprocess.SubprocessError) as exc:
        print("Ethernet identity not confirmed:", type(exc).__name__, file=sys.stderr)
        sys.exit(1)
