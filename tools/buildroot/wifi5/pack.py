#!/usr/bin/env python3
"""Create a verifiable field kit from pinned module outputs and linux-firmware."""
import argparse
import sys
import gzip
import shutil
import tarfile
import tempfile
import urllib.request
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from install import HERE, RELEASES, check_profile, manifest, require, sha

FIRMWARE = "https://gitlab.com/kernel-firmware/linux-firmware/-/raw/9a2a3333228a853a6e1f0fbb4ce0176335c337df/"


def prepare(kit, args):
    kit.mkdir(mode=0o755)
    for name in ["install.py", "firmware.sha256"] + [p+".sha256" for p in RELEASES]:
        shutil.copyfile(HERE/name, kit/name)
    for profile in RELEASES:
        folder = getattr(args, profile)
        check_profile(folder, profile, HERE)
        src = HERE.parent/"radio-lts"/(profile+".output.sha256")
        shutil.copyfile(src, kit/(profile+".kernel.sha256"))
        for name in manifest(HERE/(profile+".sha256")):
            out = kit/profile/name
            out.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(folder/name, out)
        check_profile(kit/profile, profile, kit)
    for name, expected in manifest(kit/"firmware.sha256").items():
        path = kit/"blobs"/name
        path.parent.mkdir(parents=True, exist_ok=True)
        if args.cache:
            require(sha(args.cache/name) == expected, name)
            shutil.copyfile(args.cache/name, path)
        else:
            with urllib.request.urlopen(FIRMWARE+name, timeout=60) as src:
                path.write_bytes(src.read(4*1024**2))
        require(sha(path) == expected, name)
    checks = [f"{sha(p)}  {p.relative_to(kit)}\n" for p in sorted(kit.rglob("*")) if p.is_file()]
    (kit/"SHA256SUMS").write_text("".join(checks))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for key in ("rt","smp","output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--cache", type=Path, help="verified linux-firmware tree for offline packing")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=args.output.parent) as stage:
        tree = Path(stage)/"wifi5"
        prepare(tree, args)
        packed = Path(stage)/"bundle"
        with packed.open("wb") as f, gzip.GzipFile(filename="",mode="wb",fileobj=f,mtime=0) as gz, \
                tarfile.open(fileobj=gz,mode="w|",format=tarfile.USTAR_FORMAT) as tf:
            for file in sorted(tree.rglob("*")):
                if file.is_file():
                    entry = tarfile.TarInfo(str(file.relative_to(stage)))
                    entry.mode = 0o644
                    entry.size = file.stat().st_size
                    with file.open("rb") as src:
                        tf.addfile(entry,src)
        with packed.open("rb") as src, args.output.open("xb") as dst:
            shutil.copyfileobj(src,dst)
        print(sha(args.output),args.output.name,sep="  ")


if __name__ == "__main__":
    main()
