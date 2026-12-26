#!/usr/bin/env python3
"""Prepare a private, unit-specific FEL directory on a trusted service host."""
import argparse
import gzip
import hashlib
import json
import os
from pathlib import Path
import re
import runpy
import stat
import struct
import tempfile
import zlib

HERE = Path(__file__).resolve().parent
IDENTITY = runpy.run_path(str(HERE.parents[1]/"usr/local/sbin/sa02m-mplc-identity.py"))
FEL = {
    "rootfs.cpio.uboot": "3cf5195bf1a1c8972a30a50862e3ad410f9e9637dbd3e36446469201ba5a9366",
    "boot.bat": "b728a5ce638d8ca3c668639b217674ad9c7b56864ca1d11be8b64e57511d674a",
    "boot.scr": "8df91fb674dc6b36279879c7dc9176d810b813ced8d4523a4919adbd413f8e60",
    "sunxi-fel.exe": "c467090c5fee0767d7bc26f0f9a47888e22ff4414d9e000ba42af357ded33d1d",
    "u-boot-sunxi-with-spl.bin": "6fa34645e4519994a99aafb07806010e3cf422265e76615279a858465b0d461a",
    "sun8i-a40i-sk.dtb": "c13fe8fa001e2635c873ad9e21d0b3589cf5cee5e523cab32b4e8516e84ef543",
    "zImage": "262cab18bd2f0925afd5e788454cdb8867c49e05dbb2670ba09837e50034194e",
}
INIT = "rootfs.cpio.uboot"
AUTOMOUNT = b"""#!/bin/sh
set -eu
mount /dev/$MDEV /mnt
cmp /etc/sa02m-session/receiver /mnt/autorun.sh >/dev/null || {
    echo 'FEL STOP: wrong public installation kit' >/dev/console
    exit 1
}
exec /bin/sh /etc/sa02m-session/receiver
"""


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sha(content):
    return hashlib.sha256(content).hexdigest()


def align(body):
    return body + bytes(-len(body) % 4)


def entry(name, body, ino, mode):
    nm = name.encode("ascii") + b"\0"
    attrs = (ino, mode, 0, 0, 1, 0, len(body), 0, 0, 0, 0, len(nm), 0)
    head = b"070701" + b"".join(b"%08x" % n for n in attrs)
    return align(head + nm) + align(body)


def inject(cpio, items):
    pos = 0
    output = bytearray()
    seen = 0
    while True:
        require(cpio[pos:pos+6] == b"070701", "unknown initramfs format")
        fields = [int(cpio[pos+6+j*8:pos+14+j*8], 16) for j in range(13)]
        name = cpio[pos+110:pos+109+fields[11]].decode("ascii")
        data = (pos + 110 + fields[11] + 3) & ~3
        end = (data + fields[6] + 3) & ~3
        if name == "TRAILER!!!":
            require(seen == 1 and not any(cpio[end:]), "unexpected recovery layout")
            break
        if name == "bin/auto_mount":
            output.extend(entry(name, AUTOMOUNT, fields[0], 0o100755))
            seen += 1
        else:
            output.extend(cpio[pos:end])
        pos = end
    output.extend(entry("etc/sa02m-session", b"", 0x71000000, 0o40700))
    for i, (name, body) in enumerate(items.items(), 1):
        output.extend(entry("etc/sa02m-session/" + name, body, 0x71000000+i, 0o100600))
    output.extend(entry("TRAILER!!!", b"", 0, 0))
    return bytes(output) + bytes(-len(output) % 512)


def session_items(receiver: bytes, record: dict, key: bytes) -> dict:
    pin = re.findall(rb"^receipt_pin=([0-9a-f]{64})$", receiver, re.M)
    require(len(pin) == 1 and b"\nboard_admit\n" in receiver, "unbound receiver")
    require(record["profile"] == "sa02m-1eth", "wrong hardware profile")
    sid, cid, mode = (record[k] for k in ("sid", "cid", "mode"))
    for h in (sid, cid):
        require(re.fullmatch("[0-9a-f]{32}", h) and h not in ("0"*32, "f"*32), "bad ID")
    require(mode in ("active", "pending", "new", "blank"), "invalid installation mode")
    require((mode != "active" or key) and (not key or mode in ("active", "pending")),
            "incompatible key for mode")
    require(len(key) == record["key_size"] and (sha(key) if key else None) == record["key_sha256"],
            "wrong license file")
    mac = b""
    if mode in ("active", "pending"):
        require(re.fullmatch("([a-f0-9]{2}:){5}[a-f0-9]{2}", record["eth0"]), "invalid address")
        mac = ("SA02M_MAC_ETH0=" + record["eth0"] + "\n").encode("ascii")
    # Bind even an absent key's configured location to the private session.
    key_path = IDENTITY["key_path"](record.get("key_path"))
    row = (" ".join(("SA02M-BOARD-2", pin[0].decode(), record["profile"], sid, cid, mode,
                    str(len(mac)), sha(mac), str(len(key)), sha(key), key_path.as_posix())) + "\n").encode("ascii")
    items = {"record": row, "record.sha256": sha(row).encode()+b"\n", "receiver": receiver}
    if mac:
        items["mac"] = mac
    if key:
        items["mplc.key"] = key
    return items


def make_ramdisk(stock: bytes, receiver: bytes, record: dict, key: bytes) -> bytes:
    require(sha(stock) == FEL[INIT], "unrecognized FEL image")
    items = session_items(receiver, record, key)
    payload = gzip.compress(inject(gzip.decompress(stock[64:]), items), mtime=0)
    header = bytearray(stock[:64])
    struct.pack_into(">I", header, 4, 0)
    struct.pack_into(">I", header, 12, len(payload))
    struct.pack_into(">I", header, 24, zlib.crc32(payload))
    struct.pack_into(">I", header, 4, zlib.crc32(header))
    return bytes(header) + payload


def durable(path, data):
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    require(path.read_bytes() == data and stat.S_IMODE(path.stat().st_mode) == 0o600,
            "private file readback failed")


def prepare(args):
    identity = IDENTITY
    private = args.output.absolute()
    parent = private.parent
    require(not os.path.lexists(private) and parent.resolve() == parent
            and parent.stat().st_uid == os.geteuid() and stat.S_IMODE(parent.stat().st_mode) == 0o700,
            "use a new path inside an owner-only private directory")
    kit = args.kit.resolve(strict=True)
    require(not private.is_relative_to(kit) and not private.is_relative_to(args.stock.resolve()),
            "private output must be separate from stock FEL and shared media")
    stamp = json.loads((kit.parent/"manifest.json").read_bytes())
    require(stamp["version"] == "1.0.8.14" and stamp["profile"] == "sa02m-1eth"
            and stamp["bytes"] == 7818182656 and stamp["private_fel_required"] is True,
            "use the local .14 1ETH kit, not the shared flash drive")
    for item in ("SEALED-FEL", "autorun.sh", "SHA256SUMS", "boot.scr"):
        require(sha((kit/item).read_bytes()) == stamp["files"][item], "mixed installer kit")
    require((kit/"sdcard.img").stat().st_size == stamp["bytes"], "truncated local image")
    receipt = (kit/"SEALED-FEL").read_bytes()
    require(receipt.split()[2].decode() == stamp["files"]["sdcard.img"], "mismatched image receipt")
    receiver = (kit/"autorun.sh").read_bytes()
    render = runpy.run_path(str(HERE/"assemble-sealed-fel.py"))["render_identity_receiver"]
    template = (HERE/"autorun-sealed.sh").read_bytes()
    require(receiver == render(template, sha(receipt), 7818182656), "wrong .14 USB receiver")
    if args.snapshot:
        require(not (args.sid or args.cid or args.profile), "cannot override snapshot identity")
        record = identity["load_snapshot"](args.snapshot)
        key = (args.snapshot/"mplc.key").read_bytes() if record["key_size"] else b""
        require(identity["load_snapshot"](args.snapshot) == record, "snapshot changed")
    else:
        require(args.blank and args.sid and args.cid and args.profile == "sa02m-1eth",
                "factory mode requires verified SID, CID and hardware profile")
        record = dict(sid=args.sid, cid=args.cid, profile=args.profile,
                      mode="blank", key_path=identity["DEFAULT"], key_size=0, key_sha256=None)
        identity["sid_mac"](args.sid)
        key = b""
    checked = {}
    for name, expected in FEL.items():
        path = args.stock/name
        require(path.is_file() and not path.is_symlink(), "missing FEL input")
        checked[name] = path.read_bytes()
        require(sha(checked[name]) == expected, "wrong stock FEL file")
    checked[INIT] = make_ramdisk(checked[INIT], receiver, record, key)
    with tempfile.TemporaryDirectory(dir=parent) as temp:
        tmp = Path(temp)/"private"
        tmp.mkdir(mode=0o700)
        for name, data in checked.items():
            durable(tmp/name, data)
        durable(tmp/"SHA256SUMS", "".join(f"{sha(d)}  {n}\n" for n,d in checked.items()).encode())
        for name, data in checked.items():
            require(sha((tmp/name).read_bytes()) == sha(data), "cannot verify private launch kit")
        identity["sync_dir"](tmp)
        if args.snapshot:
            require(identity["load_snapshot"](args.snapshot) == record, "snapshot changed during preparation")
        require(not os.path.lexists(private), "output path changed")
        tmp.rename(private)
        identity["sync_dir"](parent)
    print("Private FEL prepared. Keep it off the installation USB and out of shared folders.")


if __name__ == "__main__":
    os.umask(0o077)
    cli = argparse.ArgumentParser(description=__doc__)
    for opt in ("kit", "stock", "output"):
        cli.add_argument("--" + opt, required=True, type=Path)
    group = cli.add_mutually_exclusive_group(required=True)
    group.add_argument("--snapshot", type=Path)
    group.add_argument("--blank", action="store_true")
    cli.add_argument("--profile", choices=("sa02m-1eth",))
    cli.add_argument("--sid")
    cli.add_argument("--cid")
    try:
        prepare(cli.parse_args())
    except (ValueError, KeyError, OSError) as e:
        cli.exit(1, "FEL preparation refused: " + (str(e) if isinstance(e, ValueError) else type(e).__name__) + "\n")
