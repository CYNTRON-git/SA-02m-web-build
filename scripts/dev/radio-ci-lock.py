#!/usr/bin/env python3
"""Render host wheel pins for two isolated CI dependency sets from the armhf locks."""
import argparse
from pathlib import Path
import re

HERE = Path(__file__).resolve().parent
SOURCE = HERE.parents[1] / "opt" / "sa02m-radio"


def parse(line):
    digest, source = line.split()
    name = source.rsplit("/", 1)[-1]
    if not re.fullmatch(r"[0-9a-f]{64}", digest) or not re.fullmatch(r"[a-zA-Z0-9_.+-]+\.whl", name):
        raise ValueError("invalid wheel pin")
    package, version, py, abi, platform = name[:-4].split("-")
    return package, version, platform, digest


def requirements(profile):
    extra = {}
    if profile == "armhf":
        for line in (HERE / "radio-ci-native.sha256").read_text().splitlines():
            package, version, platform, digest = parse(line)
            extra.setdefault((package, version), []).append(digest)
    pins = {}
    for line in (SOURCE / f"wheels-{profile}.lock").read_text().splitlines():
        package, version, platform, digest = parse(line)
        hosts = extra.pop((package, version), [])
        if package in pins or len(hosts) not in (0, 2) or (platform != "any" and not hosts):
            raise ValueError(f"missing or duplicate host pins for {package}")
        hashes = hosts + ([digest] if platform == "any" else [])
        pins[package] = f"{package}=={version}" + "".join(" --hash=sha256:" + h for h in hashes)
    if extra or not pins:
        raise ValueError("unexpected host wheel set")
    return "\n".join(pins.values())


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=("armhf", "zboss"))
    print(requirements(parser.parse_args().profile))
