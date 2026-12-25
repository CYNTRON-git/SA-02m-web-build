#!/usr/bin/env python3
"""Prepare the 1.0.8.14 1ETH FEL kit from the original 1.0.8.13 FULL image.

Only regular local files are used. The source archive and all device state stay
untouched. Keep manifest.json on the build host; copy the contents of usb/ only.
"""
import argparse
import hashlib
import json
import lzma
import os
from pathlib import Path
import runpy
import shutil
import struct
import subprocess as sp
import sys
import tempfile

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FEL = runpy.run_path(str(HERE / "assemble-sealed-fel.py"))
VERSION = "1.0.8.13"
SOURCE_XZ = "9c3517626efe6505f19c78f2eae925b434d082de9ef7454f57f25c9e5a9b8b94"
SOURCE_RAW = "71f631033912a8a29d956c098426e9ba93df059fd07adf8a511d00c383b4f36d"
BOOT_SHA = "0136cdbdd01b6b0d2e4879f6e53e5bef2fe6e1e10f3e4bf9b8372d590e2d1fda"
EPOCH_SHA = "b92ed2836a9e3391c6fccb69385fdcbfadcdf49872488dd07b44548a079bbb46"
SELECTOR_SHA = "ca0e8b1ff3a87d184e7cd710d649bea113b05a821238514056b86b639c35df3e"
SECTOR = 512
SIZE = 7818182656
P2 = 133120
OFFSET = P2 * SECTOR
# Match the measured, already expanded 1ETH disk. The 2047-sector
# reservation and one sub-block remainder are part of the written RAW.
P2_LENGTH = 15134721
BLOCKS = P2_LENGTH * SECTOR // 4096
CHUNK = 4 * 1024 * 1024
UNITS = "/etc/systemd/system/"
WANTS = UNITS + "multi-user.target.wants/"
PINNED = {
    "/usr/local/sbin/sa02m-pre-start.sh": "a85c76631815ff30c626060904c7a29b839e73044c04d6e9f8c8644dbf1043f1",
    UNITS + "sa02m-iface-canonical.service": "e76e408698861a8167948914256fab16a525ea00ea6366bb075016289bfc4f92",
    "/usr/local/libexec/sa02m-update-runner": "790b119482e3850e8e88cf27ceacde0e28191cac3bb9310263fe10a884be128f",
}
DEPLOY = {
    "/usr/local/sbin/sa02m-pre-start.sh": "etc/sa02m-pre-start.sh",
    "/usr/local/sbin/sa02m-eth-early.sh": "usr/local/sbin/sa02m-eth-early.sh",
    UNITS + "sa02m-iface-canonical.service": "etc/systemd/sa02m-iface-canonical.service",
    UNITS + "sa02m-eth-early.service": "etc/systemd/sa02m-eth-early.service",
    "/usr/local/libexec/sa02m-update-runner": "etc/sa02m-update-runner.sh",
}
DISABLE = "/root/.no_rootfs_resize"
GROW = "sa02m-rootfs-expand.service"


def require(ok, why):
    if not ok:
        raise ValueError(why)


def sha(data):
    return hashlib.sha256(data).hexdigest()


def digest(path):
    return FEL["digest"](path)


def readfs(fs, command):
    # Missing debugfs entries do not reliably cause a nonzero exit code.
    return sp.check_output(["debugfs", "-R", command, str(fs)], stderr=sp.DEVNULL)


def listing(fs, folder):
    entries = {line.split(b"/")[5].decode(errors="replace")
               for line in readfs(fs, "ls -p " + folder).splitlines()
               if line.startswith(b"/") and line.count(b"/") >= 7}
    require({".", ".."} <= entries, "cannot inspect " + folder)
    return entries


def full_prefix(prefix):
    require(len(prefix) == OFFSET and prefix[510:512] == b"\x55\xaa"
            and prefix[8196:8204] == b"eGON.BT0", "not an A40i disk")
    require(prefix[446] == 128 and prefix[450] == 12
            and struct.unpack_from("<II", prefix, 454) == (2048, 131072)
            and prefix[462] == 0 and prefix[466] == 131
            and struct.unpack_from("<II", prefix, 470) == (P2, 7482841)
            and not any(prefix[478:510]), "unexpected original partition table")
    result = bytearray(prefix)
    struct.pack_into("<I", result, 474, P2_LENGTH)
    return result


def extract(legacy, fs):
    require(legacy.is_file() and not legacy.is_symlink() and digest(legacy) == SOURCE_XZ,
            "wrong source archive")
    h = hashlib.sha256()
    with lzma.open(legacy) as source, fs.open("xb") as part:
        prefix = source.read(OFFSET)
        h.update(prefix)
        left = 7482841 * SECTOR
        while left:
            data = source.read(min(left, CHUNK))
            require(data, "short input")
            part.write(data)
            h.update(data)
            left -= len(data)
        require(not source.read(1) and h.hexdigest() == SOURCE_RAW, "wrong Golden payload")
    return full_prefix(prefix)


def check_boot(prefix, scratch):
    p = scratch / "fat.img"
    p.write_bytes(prefix[2048 * SECTOR:])
    sp.run(["fsck_msdos" if sys.platform == "darwin" else "fsck.fat", "-n", p], check=True)
    boot = sp.check_output(["mtype", "-i", p, "::boot.scr"])
    require(sha(boot) == BOOT_SHA, "unexpected boot.scr")
    checks = json.loads((HERE / "sa02m-1eth-1.0.8.13-boot.json").read_bytes())
    for name, expected in checks.items():
        require(sha(sp.check_output(["mtype", "-i", p, "::" + name])) == expected,
                "boot file mismatch: " + name)
    return boot


def update(fs, tmp):
    # The original installer and unit may be delivered again by an update.
    # Leave the stock code intact; remove its enable link and set the opt-out
    # checked by both Armbian and SA-02m. Never synthesize a successful resize.
    require(b"ConditionPathExists=!/root/.no_rootfs_resize" in readfs(fs, "cat " + UNITS + GROW),
            "unexpected expansion policy")
    require(b'Type: symlink' in readfs(fs, "stat " + WANTS + GROW), "missing original grow link")
    require(not readfs(fs, "stat " + DISABLE), "unexpected opt-out marker")
    cmds = ["rm " + WANTS + GROW]
    for name in ("/var/lib/sa02m-rootfs-expand.result", "/var/log/sa02m-rootfs-expand.log",
                 "/var/log.hdd/sa02m-rootfs-expand.log"):
        require(b"Type: regular" in readfs(fs, "stat " + name), "not a regular file: " + name)
        cmds.append("rm " + name)
    expected = {}
    for i, (dst, src) in enumerate({**DEPLOY, DISABLE: None}.items()):
        if dst in PINNED:
            require(sha(readfs(fs, "cat " + dst)) == PINNED[dst], "base mismatch: " + dst)
            cmds.append("rm " + dst)
        else:
            require(not readfs(fs, "stat " + dst), "occupied destination: " + dst)
        mode = 0o644 if dst.startswith(UNITS) else 0o755
        if src is None:
            mode = 0o600
        data = b"" if src is None else (ROOT / src).read_bytes()
        local = "file-%d" % i
        (tmp / local).write_bytes(data)
        expected[dst] = (sha(data), mode)
        cmds.extend([f"write {local} {dst}", f"set_inode_field {dst} mode 0100{mode:o}",
                     f"set_inode_field {dst} uid 0", f"set_inode_field {dst} gid 0"])
    sp.run(["debugfs", "-w", "-f", "-", fs], input=("\n".join(cmds)+"\n").encode(),
           cwd=tmp, check=True, stdout=sp.DEVNULL)
    for dst, (h, mode) in expected.items():
        folder, base = dst.rsplit("/", 1)
        rows = readfs(fs, "ls -p " + folder).splitlines()
        require(any(f"/100{mode:o}/0/0/{base}/".encode() in line for line in rows)
                and sha(readfs(fs, "cat " + dst)) == h, "write verification failed: " + dst)
    return {dst: h for dst, (h, _) in expected.items()}


def check_system(fs):
    wants = listing(fs, WANTS)
    require({name + ".service" for name in ("net-watchdog", "sa02m-userspace-watchdog",
            "sa02m-failure-monitor", "regen-ssh-host-keys", "sa02m-iface-canonical")} <= wants,
            "watchdog, SSH or network boot link missing")
    for name in listing(fs, UNITS):
        if name.endswith((".wants", ".requires")):
            require(not any("rootfs-expand" in item or "resize-filesystem" in item or
                            "growfs" in item for item in listing(fs, UNITS + name)), "resize still scheduled")
    require(b'Fast link dest: "/dev/null"' in readfs(fs, "stat " + UNITS + "armbian-resize-filesystem.service"),
            "Armbian resize not masked")
    require(b"Type: regular" in readfs(fs, "stat " + DISABLE), "missing no-resize marker")
    require(not any(x.startswith("sa02m-rootfs-expand.") for x in listing(fs, "/var/lib")),
            "unexpected old resize state")
    require("machine-id" in listing(fs, "/etc") and not readfs(fs, "cat /etc/machine-id")
            and not any(n.startswith("ssh_host_") for n in listing(fs, "/etc/ssh")),
            "machine or SSH identity present")
    for path in ("/root/.ssh/authorized_keys", "/root/.ssh/authorized_keys2"):
        require(not readfs(fs, "cat " + path), "unexpected key")
    require(sha(readfs(fs,"cat /var/lib/sa02m-runtime-transition/image-epoch.json")) == EPOCH_SHA
            and sha(readfs(fs,"cat /var/lib/sa02m-python-activation/current.json")) == SELECTOR_SHA,
            "runtime seal changed")
    require(not {"capture.json", "epoch.json", "status.json", "image-epoch-consuming.json",
                 "transaction.json", "delivery-pending"} & listing(fs, "/var/lib/sa02m-runtime-transition"),
            "unexpected runtime state")
    sb = readfs(fs, "stats")
    values = dict(line.split(b":", 1) for line in sb.splitlines() if b":" in line)
    require(int(values[b"Block count"]) == BLOCKS and int(values[b"Block size"]) == 4096
            and values[b"Filesystem state"].strip() == b"clean", "wrong filesystem geometry or state")


def build(source, out):
    require(not out.exists() and not out.is_symlink(), "output path must be new")
    require(shutil.disk_usage(out.parent).free >= SIZE * 2, "insufficient build space")
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".1eth-") as name:
        tmp = Path(name).resolve()
        fs = tmp / "p2"
        prefix = extract(source, fs)
        boot = check_boot(prefix, tmp)
        print("Legacy image, MBR and boot verified", flush=True)
        sp.run(["e2fsck", "-fp", fs], check=True)
        with fs.open("r+b") as root:
            root.truncate(P2_LENGTH * SECTOR)
        sp.run(["resize2fs", fs, str(BLOCKS)], check=True)
        with fs.open("r+b") as root:
            root.truncate(P2_LENGTH * SECTOR)
        installed = update(fs, tmp)
        sp.run(["e2fsck", "-fn", fs], check=True)
        check_system(fs)
        dest = tmp / "full"
        usb = dest / "usb"
        usb.mkdir(parents=True)
        img = usb / "sdcard.img"
        with img.open("xb") as f, fs.open("rb") as root:
            f.write(prefix)
            shutil.copyfileobj(root, f, CHUNK)
            require(f.tell() == (P2 + P2_LENGTH)*SECTOR, "wrong partition end")
            f.write(bytes(SIZE - f.tell()))
            f.flush()
            os.fsync(f.fileno())
        require(img.stat().st_size == SIZE, "wrong RAW size")
        FEL["verify_profile"](img, OFFSET)
        FEL["verify_payload_version"](img, OFFSET, VERSION)
        raw = digest(img)
        receipt = (" ".join(("SA02M-SEALED-FEL-1", str(SIZE), raw, BOOT_SHA,
                             EPOCH_SHA, SELECTOR_SHA)) + "\n").encode()
        receiver = FEL["render_single_pass_receiver"]((HERE/"autorun-sealed.sh").read_bytes(), sha(receipt), SIZE)
        (usb/"boot.scr").write_bytes(boot)
        (usb/"SEALED-FEL").write_bytes(receipt)
        (usb/"autorun.sh").write_bytes(receiver)
        (usb/"autorun.sh").chmod(0o700)
        sp.run(["sh", "-n", usb/"autorun.sh"], check=True)
        hashes = {"sdcard.img":raw, "boot.scr":BOOT_SHA, "autorun.sh":sha(receiver), "SEALED-FEL":sha(receipt)}
        (usb/"SHA256SUMS").write_text("".join(f"{v}  {k}\n" for k,v in hashes.items()))
        hashes["SHA256SUMS"] = digest(usb/"SHA256SUMS")
        manifest = dict(profile="sa02m-1eth", version=VERSION, status="TEST", bytes=SIZE,
                        parent_xz_sha256=SOURCE_XZ, parent_raw_sha256=SOURCE_RAW, files=hashes,
                        p2_lba=P2, p2_sectors=P2_LENGTH, ext4_bytes=BLOCKS*4096, sector_size=SECTOR,
                        unallocated_tail_bytes=SIZE-(P2+P2_LENGTH)*SECTOR, installed=installed,
                        automatic_expansion=False, compression="none", physical_install=False,
                        fel_mode="single-pass", fel_source_hash=False, fel_readback=False)
        (dest/"manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n")
        require(not out.exists() and not out.is_symlink(), "output appeared during assembly")
        dest.rename(out)
        print(f"Verified {img.name}: {SIZE} bytes {raw}")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("source_full", type=Path)
    parser.add_argument("destination", type=Path)
    args = parser.parse_args()
    os.umask(0o077)
    runpy.run_path(str(HERE / "full-identity.py"))["build"](globals(), args.source_full, args.destination)
