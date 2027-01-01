#!/usr/bin/env python3
"""Verify a trusted Wi-Fi module kit and optionally add it without replacing boot files."""
import argparse
import gzip
import hashlib
import os
from pathlib import Path
import platform
import re
import stat
import subprocess
import tempfile

HERE = Path(__file__).resolve().parent
RELEASES = {"rt": "6.1.193-rt72-sa02m-radio2", "smp": "6.1.193-sa02m-radio2-smp"}
NAMES = ("mt76", "mt76-usb", "mt76x02-lib", "mt76x02-usb", "mt76x0-common", "mt76x0u",
         "mt76x2-common", "mt76x2u", "ath", "ath9k_hw", "ath9k_common", "ath9k_htc")
IDS = {"mt76x2u": ("0e8d:7612", "0846:9053", "2357:0137"),
       "mt76x0u": ("148f:7610", "0e8d:7610", "2357:010b"),
       "ath9k_htc": ("0cf3:7010", "0846:9018", "083a:a704", "0411:017f",
                      "0411:0197", "04da:3904", "0930:0a08")}
DOC = Path("usr/share/doc/sa02m-wifi5")


def require(ok, description):
    if not ok:
        raise ValueError(description)


def sha(path):
    require(path.is_file() and not path.is_symlink(), f"expected ordinary file: {path}")
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def manifest(file):
    pins = {}
    for line in file.read_text().splitlines():
        h, name = line.split()
        require(re.fullmatch("[0-9a-f]{64}", h) and not Path(name).is_absolute() and
                ".." not in Path(name).parts and name not in pins, "invalid checksum row")
        pins[name] = h
    require(pins, "empty checksum list")
    return pins


def verify_module(path, release, name):
    data = path.read_bytes()
    require(data[:6] == b"\x7fELF\x01\x01" and data[18:20] == b"\x28\x00", "not ARM ELF32")
    require(b"vermagic=" + release.encode() + b" " in data, "wrong vermagic")
    require(b"name=" + name.replace("-", "_").encode() + b"\x00" in data, "wrong module")
    for pair in IDS.get(name, ()):
        vid, pid = pair.upper().split(":")
        require(("alias=usb:v" + vid + "p" + pid + "d").encode() in data, pair)


def check_profile(folder, profile, pins):
    release = RELEASES[profile]
    sums = manifest(pins / f"{profile}.sha256")
    require(set(sums) == {"modules/" + n + ".ko" for n in NAMES} |
            {"metadata.txt", "release", "build-id.txt", "wifi.symvers"}, "unexpected package")
    for name, check in sums.items():
        require(sha(folder / name) == check, name + " mismatch")
    require((folder / "release").read_text().strip() == release, "wrong profile")
    identity = (folder / "build-id.txt").read_text().strip().removeprefix("Build ID: ")
    require(re.fullmatch("[a-f0-9]{40}", identity), "invalid GNU ID")
    for name in NAMES:
        verify_module(folder / "modules" / (name + ".ko"), release, name)
    return identity


def check_running(profile, identity, pins):
    require(os.uname().release == RELEASES[profile] and platform.machine() == "armv7l",
            "only the exact ARMv7 radio2 kernel is supported")
    notes = Path("/sys/kernel/notes").read_bytes()
    require(b"GNU\0" + bytes.fromhex(identity) in notes, "running GNU build ID")
    with gzip.open("/proc/config.gz") as config:
        h = hashlib.file_digest(config, "sha256").hexdigest()
    require(h == pins["kernel.config"], "running kernel configuration")


def check_firmware_source(cmdline, parameter):
    # This kernel gives the custom path and updates directories precedence
    # over the version-specific tree. Do not change a system-wide policy.
    require(not parameter.strip() and not any(token.startswith("firmware_class.path=")
            and token.partition("=")[2] for token in cmdline.split()), "custom firmware path in use")


def no_overrides(fw, release, leaf):
    for folder in (fw / "updates" / release, fw / "updates"):
        file = folder / leaf
        for parent in file.parents:
            if parent == fw:
                break
            require(not parent.is_symlink(), f"untrusted firmware search path {parent}")
        for suffix in ("", ".xz", ".zst", ".gz"):
            conflict = Path(str(file) + suffix)
            require(not conflict.exists() and not conflict.is_symlink(),
                    f"higher priority firmware already exists: {conflict}")


def layout(kit, profiles, root=Path("/")):
    # Keep usrmerge top-level links intact and resolve only the system roots.
    fw = (root / "lib/firmware").resolve()
    modules = (root / "lib/modules").resolve()
    docs = (root / DOC).resolve()
    for name, h in manifest(kit / "firmware.sha256").items():
        item = kit / "blobs" / name
        require(sha(item) == h, name)
        if name.startswith("LICENSES/") or name == "WHENCE":
            yield item, docs / Path(name).name, h
            continue
        # Linux 6.1.193's mt76x2u requests historical names at the firmware
        # root. Existing Ubuntu files, links and permissions remain untouched.
        leaf = Path(name).name if name in {"mediatek/mt7662.bin",
                "mediatek/mt7662_rom_patch.bin"} else name
        for key in profiles:
            release = RELEASES[key]
            no_overrides(fw, release, leaf)
            yield item, fw / release / leaf, h
    for key in profiles:
        folder = kit / key
        check_profile(folder, key, kit)
        dest_root = modules / RELEASES[key] / "extra/sa02m-wifi5"
        for name in NAMES:
            item = folder / "modules" / (name + ".ko")
            yield item, dest_root / item.name, sha(item)


def secure_target(dest):
    for part in dest.parents:
        if not part.exists() and not part.is_symlink():
            continue
        info = part.lstat()
        require(stat.S_ISDIR(info.st_mode) and info.st_uid == 0 and not info.st_mode & 0o022,
                f"untrusted destination {part}")


def select_changes(entries):
    changes = []
    for source, dest, h in entries:
        secure_target(dest)
        if dest.exists() or dest.is_symlink():
            require(not dest.is_symlink() and dest.stat().st_uid == 0
                    and not dest.stat().st_mode & 0o022
                    and sha(dest) == h, f"conflict {dest}")
        else:
            require(all(not p.exists() and not p.is_symlink()
                        for p in (Path(str(dest)+".xz"), Path(str(dest)+".zst"),
                                  Path(str(dest)+".gz"))), f"compressed duplicate {dest}")
            changes.append((source, dest, h))
    return changes


def indexes(profiles):
    for key in profiles:
        subprocess.run(["/usr/sbin/depmod", "-a", RELEASES[key]], check=True, timeout=45)


def apply(entries, profiles):
    created = []
    try:
        for source, dest, h in entries:
            dest.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            secure_target(dest)
            with tempfile.NamedTemporaryFile(dir=dest.parent) as tmp:
                tmp.write(source.read_bytes())
                tmp.flush()
                os.fchmod(tmp.fileno(), 0o644)
                os.fsync(tmp.fileno())
                require(sha(Path(tmp.name)) == h, "copy mismatch")
                os.link(tmp.name, dest)
                created.append((dest, h))
        indexes(profiles)
        for profile in profiles:
            rel = RELEASES[profile]
            for name in NAMES:
                selected = subprocess.check_output(
                    ["/usr/sbin/modinfo", "-k", rel, "-n", name], text=True, timeout=8).strip()
                require(Path(selected).resolve() ==
                        (Path("/lib/modules")/rel/"extra/sa02m-wifi5"/(name+".ko")).resolve(),
                        "unexpected modprobe resolution: " + name)
            for name in IDS:
                subprocess.run(["/usr/sbin/modprobe", "-S", rel, "--show-depends", name],
                               check=True, timeout=8)
        for dest, h in created:
            require(sha(dest) == h, str(dest))
    except BaseException:
        for dest, h in reversed(created):
            if dest.is_file() and not dest.is_symlink() and sha(dest) == h:
                dest.unlink()
        if created:
            indexes(profiles)
        raise


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--install", action="store_true")
    parser.add_argument("--both", action="store_true", help="add the other verified local radio2 profile")
    args = parser.parse_args()
    require(os.geteuid() == 0, "use a trusted root-owned staging directory")
    os.umask(0o022)
    require(HERE.stat().st_uid == 0 and not HERE.stat().st_mode & 0o022, "untrusted kit folder")
    active = next((k for k,v in RELEASES.items() if os.uname().release == v), None)
    require(active, "kernel is not radio2")
    for name, h in manifest(HERE / "SHA256SUMS").items():
        require(sha(HERE/name) == h, name)
    profiles = list(RELEASES) if args.both else [active]
    for key in profiles:
        ident = check_profile(HERE/key, key, HERE)
        pins = manifest(HERE/(key+".kernel.sha256"))
        if active == key:
            check_running(key, ident, pins)
        else:
            stored = Path("/usr/local/share/sa02m/radio2")/key
            for name in ("zImage","build-id.txt","kernel.config"):
                require(sha(stored/name) == pins[name], f"unconfirmed inactive kernel {name}")
        require((Path("/lib/modules")/RELEASES[key]/"modules.builtin").is_file(), "kernel module tree")
        print("VERIFIED",RELEASES[key],ident)
    parameter = Path("/sys/module/firmware_class/parameters/path")
    check_firmware_source(Path("/proc/cmdline").read_text(),
                          parameter.read_text() if parameter.exists() else "")
    changes = select_changes(layout(HERE, profiles))
    if args.install:
        apply(changes, profiles)
    print("ADDED" if args.install else "WOULD_ADD", len(changes), "files. No boot change or forced loading.")


if __name__ == "__main__":
    main()
