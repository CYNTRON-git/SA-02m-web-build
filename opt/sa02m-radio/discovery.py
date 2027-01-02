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


def interfaces(node):
    """Resolve USB interface numbers and descriptors, independent of tty enumeration."""
    real = node.resolve(strict=True)
    result = {}
    for iface in real.glob(real.name + ":*"):
        number = read(iface / "bInterfaceNumber")
        if not re.fullmatch("[0-9A-Fa-f]{2}", number):
            continue
        title = read(iface / "interface")
        for entry in iface.glob("**/tty*/dev"):
            name = entry.parent.name
            if not re.fullmatch(r"tty(USB|ACM)[0-9]{1,4}", name):
                continue
            try:
                info = (Path("/dev") / name).lstat()
                if (stat.S_ISCHR(info.st_mode) and
                        read(entry) == f"{os.major(info.st_rdev)}:{os.minor(info.st_rdev)}" and
                        Path("/sys/class/tty", name).resolve(strict=True) == entry.parent):
                    key = int(number, 16)
                    if key in result and result[key][0] != name:
                        raise RuntimeError("ambiguous interface")
                    result[key] = (name, title)
            except OSError:
                continue
    return result


def hci_ports(node, interface=None):
    """Never select the first system adapter as a fallback."""
    root = node.resolve(strict=True)
    result = []
    for item in Path("/sys/class/bluetooth").glob("hci*"):
        if not re.fullmatch("hci[0-9]{1,4}", item.name):
            continue
        try:
            parent = item.resolve(strict=True)
            if root not in parent.parents:
                continue
            usb_iface = next(d for d in parent.parents if d.parent == root)
            if interface is not None and read(usb_iface / "bInterfaceNumber") != f"{interface:02x}":
                continue
            result.append(item.name)
        except (OSError, StopIteration):
            continue
    return result


def digest(text):
    return hashlib.sha256(text.encode()).hexdigest()[:16]


def profiles(node):
    model = read(node / "product")
    key = (read(node / "idVendor"), read(node / "idProduct"),
           read(node / "manufacturer").lower(), model.lower())
    pair = key[:2]
    if pair not in {("10c4", "ea60"), ("1a86", "55d4"), ("0658", "0200"), ("0658", "0280"),
                    ("10c4", "ea70"), ("1915", "cafe"), ("1915", "521f"), ("1915", "520f"),
                    ("2fe3", "0001"), ("2fe3", "000b"), ("0b05", "190e")}:
        return []
    serial = read(node / "serial")
    unique = bool(re.fullmatch(r"[a-zA-Z0-9_.-]{3,128}", serial) and serial.strip("0")
                  and serial.upper() != "0123456789ABCDEF")
    source = "/".join(key) + "/" + (serial if unique else node.name)
    ports = interfaces(node)
    single = next(iter(ports.values()))[0] if len(ports) == 1 else ""
    result = []

    def add(variant, protocol, stack, driver, name, port, iface=0, issue="", confirm=False):
        resource = digest(f"{source}/{iface}")
        uid = digest(f"{resource}/{stack}")
        # Preserve installed SONOFF network DB names.
        if variant == "sonoff" and protocol == "zigbee":
            uid = digest("/".join(key) + "/" + serial)
        if not port and not issue:
            issue = "ambiguous" if len(ports) > 1 and variant != "station" else "driver"
        result.append(dict(id=uid, variant=variant, protocol=protocol, stack=stack,
                           driver=driver, name=name, port=port, issue=issue, interface=iface,
                           resource=resource, unit=digest(source), confirm=confirm,
                           persistent=unique, generation=read(node / "devnum")[:5]))

    if key in PROFILES:
        stack, driver = PROFILES[key]
        add("sonoff", "zigbee", stack, driver, model, single, issue="" if unique else "identity")
        if single and unique and key[3] == "sonoff dongle plus mg24":
            # The bridge cannot distinguish Ember from Spinel. Never probe the
            # shared UART. Thread requires an explicitly bound local daemon.
            add("sonoff", "thread", "otrcp", driver, model, single, confirm=True)
    elif pair in (("0658", "0200"), ("0658", "0280")):
        add("uzb", "zwave", "zwave", "cdc_acm", "Z-Wave.Me UZB", single, confirm=True)
    elif pair == ("10c4", "ea70") and ("cp2105" in key[3] or "z-station" in key[3]):
        # A CP2105 is not proof of a Z-Station. Require a verified Serial API peer on
        # interface 0 before activating any role on interface 1.
        zw = ports.get(0, ("", ""))[0]
        second = ports.get(1, ("", ""))[0]
        name = "Z-Wave.Me Z-Station"
        add("station", "zwave", "zwave", "cp210x", name, zw, confirm=True)
        hci = hci_ports(node, 1)
        if hci:
            add("station", "ble", "bluez", "hci_uart", name, hci[0], 1,
                issue="" if len(hci) == 1 else "ambiguous")
        else:
            add("station", "zigbee", "ember", "cp210x", name, second, 1, issue="" if unique else "identity", confirm=True)
            add("station", "thread", "otrcp", "cp210x", name, second, 1, confirm=True)
            add("station", "ble", "bluez", "hci_uart", name, "", 1, issue="hci_uart")
    elif pair == ("1915", "521f"):
        add("nordic", "usb", "dfu", "cdc_acm", "Nordic nRF52840 · DFU", single, issue="dfu")
    elif pair == ("1915", "520f"):
        add("nordic", "usb", "unknown", "cdc_acm", "Nordic CDC ACM", single, issue="firmware")
    elif pair == ("1915", "cafe") and key[2:] == ("nordic semiconductor", "nrf528xx openthread device"):
        title = next(iter(ports.values()))[1] if single else ""
        stack = {"OpenThread:CLI": "otcli", "ThreadGroup:Spinel:RCP": "otrcp"}.get(title)
        add("nordic", "thread", stack or "unknown", "cdc_acm", "Nordic nRF528xx · OpenThread",
            single, issue="firmware" if single and not stack else "")
    elif pair == ("2fe3", "0001") and key[2:] == ("zephyr", "zigbee ncp"):
        add("nordic", "zigbee", "zboss", "cdc_acm", "Nordic · ZBOSS NCP", single,
            issue="" if unique else "identity", confirm=True)
    elif pair == ("0b05", "190e") or (pair == ("2fe3", "000b") and "hci" in key[3]):
        asus = pair == ("0b05", "190e")
        adapters = hci_ports(node)
        add("bt500" if asus else "nordic", "ble", "bluez", "btusb",
            "ASUS USB-BT500" if asus else "Zephyr · Bluetooth HCI",
            adapters[0] if len(adapters) == 1 else "", issue="ambiguous" if len(adapters) > 1 else "")
    # BlueZ Mesh requires a dedicated controller and a separate, explicitly
    # started daemon. Share its reservation key with LE on the same endpoint.
    for item in result[:]:
        if item["protocol"] == "ble" and item["port"] and not item["issue"]:
            result.append(dict(item, protocol="mesh", stack="mesh",
                               id=digest(item["resource"] + "/mesh")))
    return result


def scan(root=USB):
    found = []
    for node in sorted(root.glob("[0-9]*-*")):
        if ":" in node.name:
            continue
        try:
            found.extend(profiles(node))
        except (OSError, RuntimeError):
            continue
    counts = Counter(item["id"] for item in found)
    for item in found:
        if counts[item["id"]] != 1:
            item["issue"] = "ambiguous"
    from multipan import project
    return project(found)
