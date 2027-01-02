"""Explicit maintenance of a selected SONOFF Dongle-PMG24. No probe on discovery."""
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import subprocess
import sys

BASE = Path(__file__).resolve().parent
CATALOG_SHA = "24a6315e34de65ce0b22fde1e2235ee1752a40b97828872611c9b4394f4769ba"
VENDOR_SHA = "9e9df986bdcf7aa55994a1c9099edecdc7c6c20a7c8bc29d1de0f97367f7810e"
MAX_IMAGE = 384 * 1024
RATES = (115200, 460800, 921600, 230400)
ROLES = ("ember", "thread", "multipan", "router", "bootloader")
ERRORS = frozenset(("unavailable", "invalid", "identity", "busy", "unsupported", "timeout",
                    "unrecognized", "image", "changed", "bootloader", "write", "verify", "connection"))


class Error(Exception):
    def __init__(self, code):
        self.code = code if code in ERRORS else "unavailable"
        super().__init__(self.code)


def catalog():
    """Return copies. Corruption must never authorize a new image."""
    try:
        data = (BASE / "pmg24.lock").read_bytes()
    except OSError:
        raise Error("unavailable") from None
    if hashlib.sha256(data).hexdigest() != CATALOG_SHA:
        raise Error("unavailable")
    return json.loads(data)


def available():
    try:
        vendor = BASE / "pmg24-vendor"
        return (bool(catalog()) and (BASE / "pmg24_worker.py").is_file()
                and (vendor / "pmg24-ready").read_text("ascii").strip() == VENDOR_SHA
                and all((vendor / file).is_file() for file in
                        ("universal_silabs_flasher/flasher.py", "crc/__init__.py",
                         "aiospinel/__init__.py", "pygbl/__init__.py", "elftools/__init__.py")))
    except (OSError, Error, UnicodeError):
        return False


def _payload(source):
    if isinstance(source, bytes):
        if not 0 < len(source) <= MAX_IMAGE:
            raise Error("image")
        return source
    if not isinstance(source, (str, Path)):
        raise Error("invalid")
    try:
        fd = os.open(source, os.O_RDONLY | os.O_CLOEXEC | os.O_NONBLOCK | os.O_NOFOLLOW)
        try:
            metadata = os.fstat(fd)
            if (not stat.S_ISREG(metadata.st_mode) or not 0 < metadata.st_size <= MAX_IMAGE
                    or metadata.st_nlink != 1):
                raise Error("image")
            with os.fdopen(fd, "rb", closefd=False) as file:
                data = file.read(MAX_IMAGE + 1)
            if len(data) != metadata.st_size:
                raise Error("image")
            return data
        finally:
            os.close(fd)
    except (ValueError, OSError):
        raise Error("image") from None


def identify(path_or_bytes):
    data = _payload(path_or_bytes)
    digest = hashlib.sha256(data).hexdigest()
    for item in catalog():
        if item["size"] == len(data) and item["sha256"] == digest:
            return item
    raise Error("image")


def _binding(port, identity=None):
    # The serial number is part of discovery.id. Also bind to this physical
    # attachment: removing and replacing a stick at the same tty is a new job.
    import discovery
    port = str(port)
    try:
        if re.fullmatch(r"ttyUSB[0-9]{1,4}", port):
            port = "/dev/" + port
        elif re.fullmatch(r"/dev/serial/by-(id|path)/[A-Za-z0-9_.:+-]{3,244}", port):
            port = str(Path(port).resolve(strict=True))
        if not re.fullmatch(r"/dev/ttyUSB[0-9]{1,4}", port):
            raise Error("identity")
        dev = os.lstat(port)
        if not stat.S_ISCHR(dev.st_mode):
            raise Error("identity")
        candidates = [x for x in discovery.scan() if
                      x["port"] == Path(port).name and x["variant"] == "sonoff"
                      and x["name"].lower() == "sonoff dongle plus mg24"
                      and x["protocol"] == "zigbee" and x["stack"] == "ember"
                      and x["driver"] == "cp210x" and x["persistent"] and not x["issue"]
                      and x["generation"].isdigit()]
        if len(candidates) != 1:
            raise Error("identity")
        row = candidates[0]
        if identity is not None and (not isinstance(identity, dict)
                                     or any(row[k] != identity.get(k)
                                            for k in ("id", "resource", "generation", "port"))):
            raise Error("changed")
        return dict(path=port, id=row["id"], generation=row["generation"], resource=row["resource"],
                    inode=dev.st_ino, rdev=dev.st_rdev)
    except (ValueError, KeyError, AttributeError, RuntimeError, OSError):
        raise Error("identity") from None


def _reading(row):
    if (not isinstance(row, dict) or row.get("role") not in ROLES
            or type(row.get("baud")) is not int or row["baud"] not in RATES
            or not isinstance(row.get("version"), str)
            or not re.fullmatch(r"[0-9]{1,6}(?:\.[0-9]{1,6}){1,3}", row["version"])):
        raise Error("unrecognized")
    return {k: row[k] for k in ("role", "version", "baud")}


def verified(reading, target):
    """Only a fresh readback with the catalog's complete version can commit."""
    try:
        result = _reading(reading)
    except Error:
        raise Error("verify") from None
    if (result["role"] != target["role"] or result["baud"] != target["baud"]
            or result["version"].split(".")[:3] != target["version"].split(".")):
        raise Error("verify")
    return result


def _invoke(ticket, expected=None, image=b"", before=None):
    if not available():
        raise Error("unavailable")
    request = json.dumps(dict(ticket=ticket, expected=expected, before=before),
                         separators=(",", ":")).encode("ascii") + b"\n" + image
    try:
        result = subprocess.run(
            [sys.executable, "-IB", str(BASE / "pmg24_worker.py")],
            input=request, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            timeout=300 if image else 90, check=False, close_fds=True,
            env={"PATH": "/usr/bin:/bin", "LANG": "C.UTF-8"})
        if result.returncode != 0 or len(result.stdout) > 512:
            raise Error("unavailable")
        reply = json.loads(result.stdout)
        if not isinstance(reply, dict):
            raise Error("unavailable")
        if reply.get("ok") is not True:
            raise Error(reply.get("error", "unavailable"))
        if _binding(ticket["path"]) != ticket:
            raise Error("changed")
        return _reading(reply)
    except subprocess.TimeoutExpired:
        raise Error("timeout") from None
    except (ValueError, TypeError, OSError):
        raise Error("unavailable") from None


def probe(port, *, identity=None):
    """Active protocol detection. Caller must hold exclusive maintenance ownership."""
    return _invoke(_binding(port, identity))


def flash(port, path_or_bytes, expected, *, before=None, identity=None):
    """Admit the exact bytes once. The worker independently rechecks immediately before writing."""
    image = _payload(path_or_bytes)
    target = identify(image)
    if type(expected) is not str or expected != target["sha256"]:
        raise Error("image")
    if before is None or identity is None:
        raise Error("identity")
    current = _reading(before)
    return verified(_invoke(_binding(port, identity), expected, image, current), target)
