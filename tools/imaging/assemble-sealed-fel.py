#!/usr/bin/env python3
"""Build and read back a separate, file-backed SA-02m FEL USB medium on macOS."""
import argparse
from contextlib import contextmanager
import hashlib
import json
import os
from pathlib import Path
import plistlib
import re
import shutil
import struct
import subprocess
import tempfile
import zlib

ROOT = Path(__file__).resolve().parent
MIB = 1024**2


def run(args):
    return subprocess.check_output([str(a) for a in args])


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def render_receiver(template, receipt_sha):
    """Bind the automatic writer to this build, including the selector and boot file."""
    slot = b"\nreceipt_pin=\n"
    if template.count(slot) != 1 or not re.fullmatch("[0-9a-f]{64}", receipt_sha):
        raise ValueError("Invalid receiver template or receipt hash")
    return template.replace(slot, b"\nreceipt_pin=" + receipt_sha.encode("ascii") + b"\n")


def render_full_receiver(template: bytes, receipt_sha: str, size: int) -> bytes:
    """Pin the whole eMMC geometry and use block counts on 32-bit FEL."""
    block = 4 * MIB
    if type(size) is not int or not 0 < size < 10**12 or size % block:
        raise ValueError("Full FEL size must fit the receipt and be a positive multiple of 4 MiB")
    script = render_receiver(template, receipt_sha).decode("ascii")
    # A changed template must never silently fall back to a partial disk write.
    geometry = f"""[ "$bytes" = {size} ] || die 'full image size mismatch'
chunks={size // block}
check_geometry() {{
    [ "$(cat "$sys/size")" = {size // 512} ] || die 'eMMC capacity mismatch'
    [ "$(cat "$sys/queue/logical_block_size")" = 512 ] || die 'eMMC logical sector mismatch'
}}
check_geometry"""
    changes = (
        ("""sectors=$(cat "$sys/size") || die 'eMMC capacity unavailable'
whole_number "$sectors" && [ "$((bytes % 512))" -eq 0 ] && [ "$((bytes / 512))" -le "$sectors" ] || die 'image does not fit eMMC'""",
         geometry),
        ("""[ "$(cat "$sys/size")" = "$sectors" ] || die 'eMMC capacity changed'""", "check_geometry"),
        ("write_started=1", "check_geometry\nwrite_started=1"),
        ('bs=4M iflag=count_bytes count="$bytes"', 'bs=4M iflag=fullblock count="$chunks"'),
        ("# Direct I/O bypasses the Linux block cache. count_bytes includes the\n"
         "# final partial 4 MiB block without hashing the unused eMMC tail.",
         "# Direct I/O bypasses the Linux block cache for the entire eMMC user area."),
        ('bs=4M iflag=direct,count_bytes count="$bytes"', 'bs=4M iflag=direct,fullblock count="$chunks"'),
    )
    for old, new in changes:
        if script.count(old) != 1:
            raise ValueError("Unexpected full FEL receiver template")
        script = script.replace(old, new)
    return script.encode("ascii")


def render_single_pass_receiver(template: bytes, receipt_sha: str, size: int) -> bytes:
    """Keep the full-disk admission and shutdown paths, replace the transfer only."""
    script = render_full_receiver(template, receipt_sha, size).decode("ascii")

    def section(first, last, replacement):
        nonlocal script
        if script.count(first) != 1 or script.count(last) != 1:
            raise ValueError("Unexpected single-pass FEL receiver template")
        start = script.index(first)
        stop = script.index(last, start + len(first))
        script = script[:start] + replacement + script[stop:]

    section('stage "CHECK:', 'stage "WRITE:', '')
    section('write_started=1', '# The stock FEL BusyBox init', '''# dd may return success on early EOF. Share its input offset with the shell
# and compare it as a decimal string, even on the 32-bit recovery system.
input_position() {
    awk '$1=="pos:" {print $2}' "/proc/$$/fdinfo/3"
}
write_image() {
    [ "$(input_position)" = 0 ] || die 'cannot track image position'
    write_started=1
    dd of="$target" bs=4M iflag=fullblock count="$chunks" conv=notrunc,fsync <&3 || die 'write failed'
    [ "$(input_position)" = "$bytes" ] || die 'incomplete image transfer'
}
write_image 3<"$image" || die 'cannot open image'
sync || die 'sync failed'
stage "WRITTEN: $bytes bytes synced"
''')
    # No partition tools or verifier mount point are needed for this mode.
    section('    [ -z "$mounted" ]', '    [ "$write_started" = 1 ] || rmdir', '')
    section('mkdir "$lock/view"', "trap 'cleanup'", '')
    changes = (
        ('mounted=\n', ''),
        ('rmdir "$lock/view" "$lock"', 'rmdir "$lock"'),
        ('mkdir mount partprobe readlink', 'mkdir readlink'),
        ('sync umount wc', 'sync wc'),
        ('A failed eMMC read must fail the hash pipeline.', 'Propagate USB status pipeline errors.'),
        ('direct readback and FAT/ext4 checks', 'shutdown after the write'),
        ('verified bytes to $target', 'bytes to $target in one pass'),
        ('FEL verified complete eMMC range, FAT boot script and sealed ext4.', 'FEL write complete.'),
        ('verified image but reboot request failed', 'image written but reboot request failed'),
    )
    for old, new in changes:
        if script.count(old) != 1:
            raise ValueError("Unexpected single-pass FEL receiver template")
        script = script.replace(old, new)
    return script.encode("ascii")


def render_identity_receiver(template: bytes, receipt_sha: str, size: int) -> bytes:
    """Generate the public .14 receiver without embedding any board identity."""
    script = render_single_pass_receiver(template, receipt_sha, size).decode("ascii")
    hooks = (ROOT / "identity-fel.sh").read_text(encoding="ascii")
    if size == 7_818_182_656:
        # Pin a few small installed files, not a second pass over the disk.
        # Avoid releasing a key onto a stale .13 root with the same seal.
        checks = []
        for source, dst in (
            ("www/network_config/VERSION", "var/www/network_config/VERSION"),
            ("etc/sa02m-pre-start.sh", "usr/local/sbin/sa02m-pre-start.sh"),
            ("usr/local/sbin/sa02m-net-identity.py", "usr/local/sbin/sa02m-net-identity.py"),
            ("usr/local/sbin/sa02m-mplc-identity.py", "usr/local/sbin/sa02m-mplc-identity.py"),
            ("etc/systemd/sa02m-iface-canonical.service", "etc/systemd/system/sa02m-iface-canonical.service"),
        ):
            data = (ROOT.parents[1]/source).read_bytes()
            checks.append(f'    check_file "$view/{dst}" {len(data)} {hashlib.sha256(data).hexdigest()} || return 1')
        hooks = hooks.replace("restore_layout() {", "restore_layout() {\n" + "\n".join(checks))
    steps = (
        ("cleanup() {", 'mounted=\n' + hooks + '\ncleanup() {\n'
         '    [ -z "$mounted" ] || umount "$mounted" || return 1\n'
         '    [ ! -d "$view" ] || rmdir "$view" || return 1'),
        ("for cmd in awk cat dd", "for cmd in chmod chown cp mktemp mount mv od partprobe tr umount awk cat dd"),
        ("stage 'RELEASE:", "board_admit\nstage 'RELEASE:"),
        ('stage "WRITE:', 'board_recheck\nstage "WRITE:'),
        ('# The stock FEL BusyBox init', 'board_restore\n# The stock FEL BusyBox init'),
    )
    for old, new in steps:
        if script.count(old) != 1:
            raise ValueError("Unexpected identity FEL template")
        script = script.replace(old, new)
    return script.encode("ascii")


def validate_boot(path):
    data = path.read_bytes()
    magic, header_crc, _, length, _, _, data_crc = struct.unpack(">7I", data[:28])
    payload = (ROOT.parents[1] / "etc/boot.cmd.sa02m.min").read_bytes()
    if (magic != 0x27051956 or data[30] != 6 or len(data) != 64 + length
        or zlib.crc32(data[:4] + bytes(4) + data[8:64]) != header_crc
        or zlib.crc32(data[64:]) != data_crc
        or data[64:] != struct.pack(">2I", len(payload), 0) + payload):
        raise ValueError("Payload FAT boot.scr does not match the release boot command and U-Boot CRCs")


def verify_ext4_seal(raw, offset, seal):
    seal_bytes = (json.dumps(seal, sort_keys=True, separators=(",", ":")) + "\n").encode()
    disk = f"{raw}?offset={offset}"
    receipt = run(["debugfs", "-R", "cat /var/lib/sa02m-runtime-transition/image-epoch.json", disk])
    if receipt != seal_bytes:
        raise ValueError("Captured ext4 image-epoch.json differs from the managed seal")
    active = run(["debugfs", "-R", "cat /var/lib/sa02m-python-activation/current.json", disk])
    if hashlib.sha256(active).hexdigest() != seal["selector_sha256"]:
        raise ValueError("Captured ext4 current.json differs from the managed seal")
    selector = json.loads(active)
    if any(selector.get(k) != seal[k] for k in ("schema","release_id","manifest_sha256")):
        raise ValueError("Active selector identity differs from the managed seal")
    return hashlib.sha256(seal_bytes).hexdigest(), selector


def read_mbr(path):
    with path.open("rb") as f:
        block = f.read(512)
    if len(block) != 512 or block[-2:] != bytes.fromhex("55aa"):
        raise ValueError("Missing MBR")
    return [(block[446 + 16*i + 4], *struct.unpack_from("<II", block, 446 + 16*i + 8)) for i in range(4)]


@contextmanager
def mounted(image, directory, read_only):
    mode = "-readonly" if read_only else "-readwrite"
    response = plistlib.loads(run(["hdiutil","attach","-plist",mode,"-nobrowse","-mountpoint",directory,image]))
    entries = response["system-entities"]
    entry = next(x for x in entries if x.get("mount-point") == str(directory))
    try:
        if entry["volume-kind"] != "exfat" or not any(x.get("content-hint") == "FDisk_partition_scheme" for x in entries):
            raise ValueError("Expected MBR/exFAT mount")
        info = plistlib.loads(run(["diskutil","info","-plist",entry["dev-entry"]]))
        if info.get("BusProtocol") != "Disk Image" or info.get("Writable") != (not read_only):
            raise ValueError("Unexpected virtual disk or write mode")
        yield entry
    finally:
        run(["hdiutil","detach",directory])


def release_media(profile, version, boot_reference):
    if profile != "sa02m-1eth" or version not in ("1.0.8.3", "1.0.8.13"):
        raise ValueError("Unsupported release or serial profile")
    pinned = json.loads((ROOT / f"{profile}-{version}-boot.json").read_bytes())
    expected = json.loads(boot_reference.read_bytes())
    if (expected != pinned or set(pinned) != {"zImage", "zImage.smp", "zImage.rt", "sun8i-a40i-sk.dtb"}
        or any(not isinstance(value, str) or not re.fullmatch("[0-9a-f]{64}", value)
               for value in pinned.values())):
        raise ValueError("Boot reference differs from the reviewed release profile")
    return f"SA-02m-1eth-{version}-USB.img", "SA02M" + version.replace(".", ""), pinned


def verify_payload_version(raw, offset, version):
    content = run(["debugfs", "-R", "cat /var/www/network_config/VERSION", f"{raw}?offset={offset}"])
    versions = [row.strip() for row in content.decode("utf-8").splitlines()
                if row.strip() and not row.lstrip().startswith("#")]
    if versions != [version]:
        raise ValueError("Version in the eMMC filesystem differs from its capture manifest")


def verify_profile(raw, offset):
    disk = f"{raw}?offset={offset}"
    for conf, field in (("hw_variant", "SA02M_HW_VARIANT"), ("serial_profile", "SA02M_SERIAL_PROFILE")):
        data = run(["debugfs", "-R", f"cat /etc/sa02m_{conf}.conf", disk])
        settings = [line.strip() for line in data.decode().splitlines()
                    if line.strip().startswith(field + "=")]
        if settings != [field + "=sa02m-1eth"]:
            raise ValueError("Hardware or serial profile differs from the 1ETH release")


def assemble(image, destination, boot_reference, *, scratch=None):
    sidecar = Path(str(image) + ".sha256")
    basename = image.name
    if not basename.endswith(".img.xz"):
        raise ValueError("Expected a managed .img.xz capture")
    manifest = image.with_name(basename.removesuffix(".img.xz") + ".manifest.json")
    doc = json.loads(manifest.read_bytes())
    expected = re.fullmatch(r"([A-Fa-f0-9]{64}) [ *]([^\r\n]+)\n?",sidecar.read_text())
    if (not expected or Path(expected[2]).name != basename or doc.get("image_name") != basename
        or expected[1].lower() != doc.get("image_sha256") or doc.get("runtime_capture") != "managed"):
        raise ValueError("Capture identity, checksum record or profile mismatch")
    disk_name, volume_name, expected_boot = release_media(doc.get("serial_profile"), doc.get("release_version"), boot_reference)
    seal = doc.get("runtime_image_seal", {})
    if (set(seal) != {"schema","source","release_id","manifest_sha256","selector_sha256"}
        or type(seal["schema"]) is not int or seal["schema"] != 1
        or any(not isinstance(v,str) or not re.fullmatch("[0-9a-f]{64}",v) for k,v in seal.items() if k != "schema")):
        raise ValueError("Missing or invalid managed seal")
    compressed_sha = digest(image)
    if compressed_sha != expected[1].lower():
        raise ValueError("Compressed image SHA-256 mismatch")
    if destination.exists():
        raise FileExistsError(destination)
    # macOS rejects nested mounts on external noowners volumes. The private,
    # empty system-volume directory is only a mount point; image bytes stay on SSD.
    with (tempfile.TemporaryDirectory(dir=destination.parent, prefix=".usb-work-") as name,
          tempfile.TemporaryDirectory(dir=scratch or name, prefix=".fel-payload-") as payload_dir,
          tempfile.TemporaryDirectory(dir="/private/tmp", prefix="sa02m-usb-mount-") as mount_name):
        work = Path(name)
        raw = Path(payload_dir)/"sdcard.img"
        with raw.open("xb") as handle:
            subprocess.run(["xz","--decompress","--stdout","--",image],stdout=handle,check=True)
        table = read_mbr(raw)
        p1, p2 = table[:2]
        if (p1[0] not in (11,12) or p2[0] != 131 or p1[1] < 1 or p1[2] < 1
            or p2[1] < p1[1]+p1[2] or p2[2] < 1 or (p2[1]+p2[2])*512 > raw.stat().st_size):
            raise ValueError("Expected an eMMC disk with FAT p1 and Linux p2 inside the captured file")
        verify_payload_version(raw, p2[1]*512, doc["release_version"])
        if doc["release_version"] == "1.0.8.13":
            verify_profile(raw, p2[1] * 512)
        seal_sha, active_selector = verify_ext4_seal(raw, p2[1] * 512, seal)
        boot = work/"boot.scr"
        run(["mcopy","-i",f"{raw}@@{p1[1]*512}","::boot.scr",boot])
        validate_boot(boot)
        boot_hashes = {}
        for name, expected_sha in expected_boot.items():
            artifact = work/name
            run(["mcopy","-i",f"{raw}@@{p1[1]*512}","::"+name,artifact])
            boot_hashes[name] = digest(artifact)
            if boot_hashes[name] != expected_sha:
                raise ValueError(f"eMMC FAT artifact differs from reviewed .136 snapshot: {name}")
        items = {"sdcard.img":raw, "boot.scr":boot}
        hashes = {n:digest(p) for n,p in items.items()}
        if hashes["sdcard.img"] != doc.get("uncompressed_sha256"):
            raise ValueError("Uncompressed disk does not match final free-block receipt")
        if digest(image) != compressed_sha:
            raise ValueError("Compressed payload changed during verification")
        sealed_receipt = work/"SEALED-FEL"
        sealed_receipt.write_text(" ".join(("SA02M-SEALED-FEL-1", str(raw.stat().st_size),
            hashes["sdcard.img"], hashes["boot.scr"], seal_sha,
            seal["selector_sha256"])) + "\n")
        launcher = work/"autorun.sh"
        launcher.write_bytes(render_receiver((ROOT/"autorun-sealed.sh").read_bytes(), digest(sealed_receipt)))
        items["autorun.sh"] = launcher
        hashes["autorun.sh"] = digest(launcher)
        items["SEALED-FEL"] = sealed_receipt
        hashes["SEALED-FEL"] = digest(sealed_receipt)
        (work/"SHA256SUMS").write_text("".join(f"{h}  {n}\n" for n,h in hashes.items()))
        items["SHA256SUMS"] = work/"SHA256SUMS"
        expected_readback = {**hashes,"SHA256SUMS":digest(items["SHA256SUMS"])}
        result = work/"verified";result.mkdir()
        disk = result/disk_name
        dmg = work/"disk.dmg"
        # Use the disk-image service only on a newly created regular file.
        size_mib = max(128, (raw.stat().st_size + MIB - 1)//MIB + 64)
        run(["hdiutil","create","-size",f"{size_mib}m","-fs","ExFAT","-volname",volume_name,"-layout","MBRSPUD","-type","UDIF","-o",dmg])
        mnt = Path(mount_name)
        with mounted(dmg,mnt,False):
            for n,p in items.items():
                with p.open("rb") as src, (mnt/n).open("xb") as out:
                    shutil.copyfileobj(src,out,length=4*MIB)
            for f in mnt.glob("._*"):
                f.unlink()
        dmg.rename(disk)
        usb_parts = read_mbr(disk)
        if usb_parts[0][0] != 7 or any(t != (0,0,0) for t in usb_parts[1:]) or (usb_parts[0][1]+usb_parts[0][2])*512 != disk.stat().st_size:
            raise ValueError("USB carrier is not a one-partition raw MBR disk")
        with mounted(disk,mnt,True) as entry:
            names = set(os.listdir(mnt))
            housekeeping = names - items.keys()
            if not housekeeping.issubset({".fseventsd",".Spotlight-V100",".Trashes"}) or not items.keys() <= names:
                raise ValueError(f"Unexpected read-back contents: {names}")
            readback = {n:digest(mnt/n) for n in items}
            if readback != expected_readback:
                raise ValueError("Read-back checksum mismatch")
            verify = subprocess.run(["/sbin/fsck_exfat","-n",entry["dev-entry"]],stdout=subprocess.PIPE,stderr=subprocess.STDOUT,check=True)
        (result/"fsck-exfat.txt").write_bytes(verify.stdout)
        image_sha = digest(disk)
        (result/(disk.name+".sha256")).write_text(f"{image_sha}  {disk.name}\n")
        metadata = {"profile":doc["serial_profile"],"version":doc["release_version"],"source_xz":basename,
            "source_xz_sha256":compressed_sha,"source_manifest_sha256":digest(manifest),"managed_seal":seal,"active_selector":active_selector,"sealed_epoch_file_sha256":seal_sha,
            "source_bytes":raw.stat().st_size,"disk_file":disk.name,"disk_bytes":disk.stat().st_size,
            "disk_sha256":image_sha,"partition_table":"MBR","filesystem":"exFAT","filesystem_check":"fsck_exfat -n passed",
            "files_sha256_readback":readback,"emmc_fat_boot_sha256":boot_hashes,"recovery_entrypoint":"/mnt/autorun.sh","health_check":"offline file-backed image",
            "filesystem_metadata":sorted(housekeeping)}
        (result/"usb-manifest.json").write_text(json.dumps(metadata,indent=2)+"\n")
        result.rename(destination)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("image",type=Path)
    parser.add_argument("destination",type=Path)
    parser.add_argument("--boot-reference",type=Path,required=True)
    parser.add_argument("--scratch", type=Path, help="Existing private directory for the temporary eMMC file")
    args=parser.parse_args()
    os.umask(0o077)
    assemble(args.image.resolve(strict=True), args.destination.resolve(), args.boot_reference,
             scratch=args.scratch.resolve(strict=True) if args.scratch else None)
