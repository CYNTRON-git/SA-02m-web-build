#!/usr/bin/env python3
"""Create a private, self-contained, non-installable ARM radio/LAN test tree."""
import argparse
import hashlib
from pathlib import Path
import shutil
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[3]


def verified(folder, pins, name):
    expected, = [line.split()[0] for line in pins.read_text().splitlines() if line.split()[1] == name]
    path = folder / name
    if path.is_symlink() or hashlib.sha256(path.read_bytes()).hexdigest() != expected:
        raise ValueError(f"Unverified test input: {name}")
    return path


def stage(out, thread, rcp):
    if out.exists() or out.is_symlink() or bool(thread) != bool(rcp):
        raise ValueError("New destination and paired host/RCP folders required")
    with tempfile.TemporaryDirectory(dir=out.parent) as tmp:
        base = Path(tmp)/"kit"
        base.mkdir()
        sources = [HERE/name for name in ("run-board.sh","private.sh","lan_lab.py","check-tun-policy.sh")]
        sources += [ROOT/"opt/sa02m-radio"/name for name in
                    ("matter_lan.py","multipan.py","multipan_host.py","multipan_bundle.py",
                     "network.py","discovery.py","zcl.py")]
        sources += [ROOT/"opt/sa02m-wifi5"/name for name in ("linux.py","etherlink.py","model.py")]
        if thread:
            for name in ("ot-daemon","ot-ctl","LICENSE.openthread","LICENSE.mbedtls"):
                sources.append(verified(thread,HERE.parent/"thread/output.sha256",name))
            sources.append(verified(rcp,HERE.parents[1]/"radio-qa/rcp.sha256","ot-rcp"))
        lines = []
        for source in sources:
            dest=base/source.name
            if not source.is_file() or source.is_symlink() or dest.exists():
                raise ValueError(source.name)
            shutil.copyfile(source,dest)
            dest.chmod(0o755 if dest.name.startswith("ot-") else 0o644)
            lines.append(f"{hashlib.sha256(dest.read_bytes()).hexdigest()}  {dest.name}\n")
        (base/"LAB.sha256").write_text("".join(lines))
        base.rename(out)


if __name__=="__main__":
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("output",type=Path)
    parser.add_argument("--thread",type=Path)
    parser.add_argument("--rcp",type=Path)
    opts=parser.parse_args()
    stage(opts.output,opts.thread,opts.rcp)
