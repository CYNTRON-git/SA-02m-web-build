#!/usr/bin/python3.12 -IB
"""Launch the official server under its own account. No key parsing or serial probes."""
import os
from pathlib import Path
import re
import stat
import sys
import time

ROOT = Path("/opt/sa02m-zjs")
RADIO = Path("/opt/sa02m-radio")
SECRETS = Path("/etc/sa02m-zjs-secrets")


def only_selected(key, devices):
    selected = [item for item in devices if item["id"] == key and item["protocol"] == "zwave"]
    if len(selected) != 1 or selected[0]["issue"] or not selected[0]["persistent"]:
        raise RuntimeError("no unique persistent Z-Wave adapter")
    return selected[0]


def options(key):
    folder = SECRETS.lstat()
    if not stat.S_ISDIR(folder.st_mode) or folder.st_uid or folder.st_mode & 0o027:
        raise PermissionError("unsafe options directory")
    settings = SECRETS / (key+".json")
    info = settings.lstat()
    if (not stat.S_ISREG(info.st_mode) or info.st_uid or info.st_gid != os.getegid()
            or info.st_nlink != 1 or stat.S_IMODE(info.st_mode) != 0o640):
        raise PermissionError("unsafe options file")
    return str(settings)


def main(key):
    if not re.fullmatch("[0-9a-f]{16}", key) or os.geteuid() == 0:
        raise ValueError("expected an adapter ID and a dedicated user")
    sys.path.insert(0, str(RADIO))
    from discovery import scan
    from network import stable_port
    from zwave_js import profile

    config = options(key)
    # Boot may precede udev enumeration. Never fall back to a different UART.
    for _ in range(15):
        try:
            adapter = only_selected(key, scan())
            settings = profile(adapter, server=True)
            if not os.access(settings["serial"], os.R_OK | os.W_OK):
                raise RuntimeError("serial owner unavailable")
            break
        except RuntimeError:
            time.sleep(2)
    else:
        raise SystemExit(1)
    if stable_port(adapter) != settings["serial"]:
        raise RuntimeError("adapter identity mismatch")
    server = ROOT / "node_modules/@zwave-js/server/dist-esm/bin/server.js"
    node = ROOT / "bin/node"
    os.execv(str(node), [str(node), "--max-old-space-size=144", str(server), settings["serial"],
                         "--host", "127.0.0.1", "--port", str(settings["port"]),
                         "--disable-dns-sd", "--config", config])


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(2)
    main(sys.argv[1])
