#!/usr/bin/env python3
"""Build an offline Python 3.12 ARMv7 package on a connected build machine."""
import argparse
import concurrent.futures
import hashlib
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request
import zipfile

ROOT = Path(__file__).resolve().parents[1]



def unpack(row, directory):
    digest, url = row.split()
    if not url.startswith("https://files.pythonhosted.org/packages/"):
        raise ValueError("unexpected origin")
    with urllib.request.urlopen(url, timeout=90) as stream, tempfile.TemporaryFile() as wheel:
        shutil.copyfileobj(stream, wheel)
        wheel.seek(0)
        if hashlib.sha256(wheel.read()).hexdigest() != digest:
            raise ValueError("wheel checksum mismatch")
        with zipfile.ZipFile(wheel) as archive:
            if any(".data/" in name or name.endswith(".pth") for name in archive.namelist()):
                raise ValueError("requires installation scheme review")
            archive.extractall(directory)


def build(output):
    output.mkdir(parents=True, exist_ok=False)
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
    with tempfile.TemporaryFile() as source:
        subprocess.run(["git", "archive", "--format=tar", revision], stdout=source, cwd=ROOT, check=True)
        source.seek(0)
        with tarfile.open(fileobj=source) as archive:
            archive.extractall(output, filter="data")
    target = output / "opt/sa02m-radio"
    rows = (target / "wheels-armhf.lock").read_text().splitlines()
    if len(rows) < 20:
        raise ValueError("incomplete lock")
    with concurrent.futures.ThreadPoolExecutor(5) as executor:
        list(executor.map(lambda row: unpack(row, target / "vendor"), rows))
    for name in ("install.sh", "scripts/16-radio.sh", "www/network_config/cgi-bin/zigbee.cgi",
                 "etc/udev/rules.d/78-sa02m-radio.rules", "etc/systemd/system/sa02m-radio.socket",
                 "etc/systemd/system/sa02m-radio.service", "opt/sa02m-radio/service.py"):
        if not (output / name).is_file():
            raise ValueError(f"missing {name}")
    (output / "RADIO_COMMIT").write_text(revision + "\n")
    with (output / "RADIO_SHA256SUMS").open("w") as manifest:
        for item in sorted(output.rglob("*")):
            if not item.is_file() or item.name == "RADIO_SHA256SUMS":
                continue
            digest = hashlib.sha256(item.read_bytes()).hexdigest()
            print(digest, item.relative_to(output).as_posix(), sep="  ", file=manifest)
    print(f"{revision}: {len(rows)} verified wheels in {target}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output", type=Path)
    build(parser.parse_args().output)
