"""Passive USB discovery. Only match documented descriptor combinations."""
from collections import Counter
import hashlib
import os
from pathlib import Path
import re
import stat

USB = Path("/sys/bus/usb/devices")
# Avoid a generic CP210x match: this bridge is also used for RS-485.
PROFILES = {
    ("10c4", "ea60", "sonoff", "sonoff dongle plus mg24"): ("ember", "cp210x"),
    ("10c4", "ea60", "sonoff", "sonoff dongle lite mg21"): ("ember", "cp210x"),
    ("10c4", "ea60", "itead", "sonoff zigbee 3.0 usb dongle plus v2"): ("ember", "cp210x"),
    ("1a86", "55d4", "itead", "sonoff zigbee 3.0 usb dongle plus v2"): ("ember", "cdc_acm"),
    ("10c4", "ea60", "itead", "sonoff zigbee 3.0 usb dongle plus"): ("zstack", "cp210x"),
}


def read(path):
    try:
        return path.read_text(encoding="ascii").strip()
    except (OSError, UnicodeError):
        return ""


def ports(node):
    real = node.resolve(strict=True)
    result = set()
    for iface in real.glob(real.name + ":*"):
        for entry in iface.glob("**/tty*/dev"):
            name = entry.parent.name
            if not re.fullmatch(r"tty(USB|ACM)[0-9]{1,4}", name):
                continue
            dev = Path("/dev") / name
            try:
                info = dev.lstat()
                if (stat.S_ISCHR(info.st_mode) and
                        read(entry) == f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}" and
                        Path("/sys/class/tty", name).resolve(strict=True) == entry.parent):
                    result.add(name)
            except OSError:
                continue
    return sorted(result)


def scan(root=USB):
    found = []
    for node in sorted(root.glob("[0-9]*-*")):
        if ":" in node.name:
            continue
        model = read(node / "product")
        key = (read(node / "idVendor"), read(node / "idProduct"),
               read(node / "manufacturer").lower(), model.lower())
        if key not in PROFILES:
            continue
        stack, driver = PROFILES[key]
        serial = read(node / "serial")
        uid = hashlib.sha256(("/".join(key) + "/" + serial).encode()).hexdigest()[:16]
        try:
            matches = ports(node)
        except (OSError, RuntimeError):
            continue
        issue = ""
        if not re.fullmatch(r"[a-zA-Z0-9_.-]{3,128}", serial) or not serial.strip("0"):
            issue = "identity"
        elif len(matches) != 1:
            issue = "ambiguous" if matches else "driver"
        found.append(dict(id=uid, name=model, stack=stack, driver=driver,
                          port=matches[0] if len(matches) == 1 else "", issue=issue))
    counts = Counter(item["id"] for item in found)
    for item in found:
        if counts[item["id"]] != 1:
            item["issue"] = "ambiguous"
    return found
