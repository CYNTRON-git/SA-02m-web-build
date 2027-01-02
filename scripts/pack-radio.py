#!/usr/bin/env python3
"""Build an offline Python 3.12 ARMv7 package on a connected build machine."""
import argparse
import concurrent.futures
import hashlib
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile
import re
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]



def obtain(row, cache):
    digest, url = row.split()
    if not url.startswith(("https://files.pythonhosted.org/packages/",
                           "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/",
                           "https://ports.ubuntu.com/ubuntu-ports/pool/")):
        raise ValueError("unexpected origin")
    name = url.rsplit("/", 1)[-1]
    if not re.fullmatch("[a-zA-Z0-9_.+-]+", name):
        raise ValueError("invalid binary name")
    cached = cache / name if cache else None
    if cached and cached.is_file():
        payload = cached.read_bytes()
    else:
        with urllib.request.urlopen(url, timeout=90) as stream:
            payload = stream.read(32 * 1024 * 1024)
    if hashlib.sha256(payload).hexdigest() != digest:
        raise ValueError(f"checksum mismatch: {name}")
    return name, payload


def install(task, cache):
    row, destination = task
    name, payload = obtain(row, cache)
    if name.endswith(".whl"):
        with tempfile.TemporaryFile() as wheel:
            wheel.write(payload)
            wheel.seek(0)
            with zipfile.ZipFile(wheel) as archive:
                # The optional coloredlogs site hook is never installed or executed.
                members = [path for path in archive.namelist()
                           if not (name.startswith("coloredlogs-") and path == "coloredlogs.pth")
                           and not (name == "segno-1.6.6-py3-none-any.whl"
                                    and path == "segno-1.6.6.data/data/share/man/man1/segno.1")]
                if any(".data/" in path or path.endswith(".pth") for path in members):
                    raise ValueError("requires installation scheme review")
                archive.extractall(destination, members)
    else:
        (destination / name).write_bytes(payload)


def prepare(target, cache=None):
    tasks = []
    for lock, path in (("wheels-armhf.lock", "vendor"), ("wheels-zboss.lock", "vendor/zboss"),
                       ("linux-armhf.lock", "linux")):
        rows = (target / lock).read_text().splitlines()
        if len(rows) < {"vendor": 27, "vendor/zboss": 5, "linux": 6}[path]:
            raise ValueError(f"incomplete {lock}")
        folder = target / path
        folder.mkdir(parents=True, exist_ok=False)
        tasks.extend((row, folder) for row in rows)
    with concurrent.futures.ThreadPoolExecutor(5) as executor:
        list(executor.map(lambda task: install(task, cache), tasks))
    return len(tasks)


def build(output, cache=None):
    output.mkdir(parents=True, exist_ok=False)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with tempfile.TemporaryFile() as source:
        subprocess.run(["git", "archive", "--format=tar", revision], stdout=source, cwd=ROOT, check=True)
        source.seek(0)
        with tarfile.open(fileobj=source) as archive:
            archive.extractall(output, filter="data")
    target = output / "opt/sa02m-radio"
    count = prepare(target, cache)
    extra = [sys.executable, "-IB", str(output/"tools/radio-pmg24/pack.py"), str(target)]
    if cache:
        extra.extend(["--cache", str(cache)])
    subprocess.run(extra, check=True)
    qr = output / "opt/sa02m-export"
    (qr / "vendor").mkdir()
    install(((qr / "qr.lock").read_text().strip(), qr / "vendor"), cache)
    for name in ("opt/sa02m-export/control.py", "scripts/19-radio-tools.sh", "opt/sa02m-export/pair.py", "opt/sa02m-export/identity.py",
                 "opt/sa02m-export/vendor/segno/__init__.py", "opt/sa02m-alice/sa02m_alice/home/matter_export.py",
                 "opt/sa02m-radio/setup_rpc.py", "opt/sa02m-radio/matter_lan.py", "opt/sa02m-radio/multipan.py",
                 "opt/sa02m-radio/multipan_host.py", "opt/sa02m-radio/multipan_bundle.py",
                 "opt/sa02m-radio/pmg24_worker.py", "opt/sa02m-radio/pmg24.py", "opt/sa02m-radio/pmg24.lock",
                 "opt/sa02m-radio/pmg24-vendor/pmg24-ready", "opt/sa02m-radio/maintenance.py",
                 "etc/tmpfiles.d/sa02m-pmg24.conf", "etc/systemd/system/sa02m-export.service",
                 "etc/systemd/system/sa02m-export.socket", "etc/systemd/system/sa02m-matter-lan.service",
                 "etc/systemd/system/sa02m-radio-setup.socket", "etc/systemd/system/sa02m-radio-setup@.service",
                 "tools/buildroot/radio-lts/thread/host.py", "tools/buildroot/radio-lts/thread/sa02m-thread.service",
                 "www/network_config/static/js/radio-setup.js", "www/network_config/static/css/radio-setup.css",
                 "www/network_config/cgi-bin/radio_setup.cgi", "opt/sa02m-radio/multipanctl.py",
                 "install.sh", "scripts/16-radio.sh", "scripts/17-wifi5.sh", "scripts/18-usb-ssh.sh",
                 "opt/sa02m-wifi5/etherlink.py", "opt/sa02m-usb/sa02m_usb.py",
                 "etc/systemd/system/sa02m-usb-ssh.service", "usr/local/sbin/sa02m-recovery",
                 "www/network_config/cgi-bin/ethernet_bridge.cgi", "www/network_config/cgi-bin/zigbee.cgi",
                 "etc/udev/rules.d/78-sa02m-radio.rules", "etc/systemd/system/sa02m-radio.socket",
                 "etc/systemd/system/sa02m-radio.service", "opt/sa02m-radio/service.py",
                 "opt/sa02m-radio/zwave_js.py", "opt/sa02m-radio/zwave_js_link.py",
                 "opt/sa02m-radio/zwave_js_values.py", "opt/sa02m-radio/matter.py",
                 "opt/sa02m-radio/matter_link.py", "opt/sa02m-radio/thread_radio.py",
                 "opt/sa02m-radio/mesh.py", "opt/sa02m-radio/demand.py", "opt/sa02m-radio/manager.py",
                 "etc/systemd/system/sa02m-radio-manager.path", "etc/systemd/system/sa02m-radio-manager.service"):
        if not (output / name).is_file():
            raise ValueError(f"missing {name}")
    (output / "RADIO_COMMIT").write_text(revision + "\n")
    with (output / "RADIO_SHA256SUMS").open("w") as manifest:
        for item in sorted(output.rglob("*")):
            if not item.is_file() or item.name == "RADIO_SHA256SUMS":
                continue
            digest = hashlib.sha256(item.read_bytes()).hexdigest()
            print(digest, item.relative_to(output).as_posix(), sep="  ", file=manifest)
    print(f"{revision}: {count} verified dependencies in {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    parser.add_argument("--cache", type=Path, help="optional directory of original release files")
    args = parser.parse_args()
    build(args.output, args.cache)
