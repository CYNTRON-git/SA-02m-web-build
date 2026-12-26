"""Build a separate unpersonalized 1.0.8.14 kit from the verified .13 FULL disk."""
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess as sp
import tempfile

VERSION = "1.0.8.14"
BASE_SHA = "13a1959917e4a63f5036b35985103cdc7c7881d63bd2f3b2cb85cc39f14eccb8"
BASE_COMMIT = "be2969d145909309db42b8944adcf4cf05a77078"


def verify(ok, reason):
    if not ok:
        raise ValueError(reason)


def contents(root, commit):
    """Exact release bytes, including files added after the original .13 was sealed."""
    files = {
        "/usr/local/sbin/sa02m-restore-backup.sh": "etc/sa02m-restore-backup.sh",
        "/usr/local/sbin/sa02m-web-backup.sh": "etc/sa02m-web-backup.sh",
        "/usr/local/libexec/sa02m-factory-reset-runner": "etc/sa02m-factory-reset-runner.sh",
        "/opt/sa02m-update/lib/config_archive_policy.py": "opt/sa02m-update/lib/config_archive_policy.py",
        "/usr/local/bin/fix-eth.sh": "etc/fix-eth.sh",
        "/usr/local/sbin/sa02m-iface-conf-write.sh": "etc/sa02m-iface-conf-write.sh",
        "/usr/local/sbin/sa02m-pre-start.sh": "etc/sa02m-pre-start.sh",
        "/usr/local/sbin/sa02m-net-identity.py": "usr/local/sbin/sa02m-net-identity.py",
        "/usr/local/sbin/sa02m-mplc-identity.py": "usr/local/sbin/sa02m-mplc-identity.py",
        "/usr/local/libexec/sa02m-update-runner": "etc/sa02m-update-runner.sh",
        "/etc/systemd/system/sa02m-iface-canonical.service": "etc/systemd/sa02m-iface-canonical.service",
        "/etc/systemd/system/sa02m-iface-canonical-retry.service":
            "etc/systemd/system/sa02m-iface-canonical-retry.service",
        "/opt/sa02m-update/lib/validate_package.py": "opt/sa02m-update/lib/validate_package.py",
    }
    for directory, names in (
        ("opt/sa02m-flasher/sa02m_flasher", ("firmware_repo.py", "runner.py")),
        ("opt/sa02m-alice/sa02m_alice/client",
         ("auto_provision.py", "converters.py", "device_registry.py", "main.py", "state_sender.py")),
        ("opt/sa02m-rules/sa02m_rules", ("engine.py", "logic_templates.py")),
        ("opt/sa02m-modbus-mqtt", ("bridge_dtv_ce.py", "bridge_mr02m.py")),
    ):
        for name in names:
            src = f"{directory}/{name}"
            files["/" + src] = src
    for rel in ("VERSION", "index.html", "login.html", "static/js/app.js", "static/js/devices.js",
                "static/js/mqtt.js", "static/js/flasher.js"):
        files["/var/www/network_config/" + rel] = "www/network_config/" + rel
    result = {}
    for dst, src in files.items():
        data = sp.check_output(["git", "show", commit + ":" + src], cwd=root)
        uid = 33 if dst.startswith("/var/www/") else 998 if dst.startswith("/opt/sa02m-flasher/") else 0
        result[dst] = data, uid, 0o755 if dst.startswith("/usr/local/") else 0o644
    stamp = int(sp.check_output(["git", "show", "-s", "--format=%ct", commit], cwd=root))
    deployed = datetime.fromtimestamp(stamp, timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    for parent in ("/var/lib/sa02m-web-build/", "/var/lib/sa02m-update/state/"):
        result[parent+"deployed_commit"] = ((commit+"\n").encode(), 0, 0o644)
        result[parent+"deployed_at"] = ((deployed+"\n").encode(), 0, 0o644)
    for name in ("runner.version", "state/deployed_version", "state/updater_version"):
        result["/var/lib/sa02m-update/"+name] = ((VERSION+"\n").encode(), 0, 0o644)
    return result


def patch(api, fs, tmp, commit):
    read, sha = api["readfs"], api["sha"]
    verify(read(fs, "cat /var/lib/sa02m-web-build/deployed_commit").strip().decode() == BASE_COMMIT,
           "unexpected original build")
    commands = []
    targets = contents(api["ROOT"], commit)
    for path in ("/opt/mplc4/server/mplc.key", "/opt/mplc4/mplc.key", "/opt/mplc4/license.key"):
        verify(not read(fs, "stat " + path), "personalized input")
    pin = "/etc/sa02m-mac.conf"
    verify(b"Type: regular" in read(fs, "stat "+pin) and not read(fs, "cat "+pin), "MAC configured on source")
    commands.append("rm " + pin)
    for i, (dst, (data, owner, mode)) in enumerate(targets.items()):
        before = read(fs, "stat " + dst)
        if before:
            verify(b"Type: regular" in before, "not a regular file: " + dst)
            commands.append("rm " + dst)
        else:
            verify(dst.endswith(("/sa02m-mplc-identity.py", "/sa02m-net-identity.py")), "missing " + dst)
        local = f"payload-{i}"
        (tmp/local).write_bytes(data)
        commands += [f"write {local} {dst}", f"set_inode_field {dst} mode 0100{mode:o}",
                     f"set_inode_field {dst} uid {owner}", f"set_inode_field {dst} gid {owner}"]
    sp.run(["debugfs", "-w", "-f", "-", fs], cwd=tmp, input=("\n".join(commands)+"\n").encode(),
           stdout=sp.DEVNULL, check=True)
    verify(not read(fs, "stat "+pin), "personal MAC in Golden")
    for dst, (data, owner, mode) in targets.items():
        folder, name = dst.rsplit("/", 1)
        expected = f"/100{mode:o}/{owner}/{owner}/{name}/".encode()
        verify(expected in read(fs, "ls -p "+folder) and data == read(fs, "cat "+dst), "failed: "+dst)
    return {dst:sha(data) for dst,(data,_,_) in targets.items()}


def build(api, source, out):
    root, fel, size = api["ROOT"], api["FEL"], api["SIZE"]
    sha, digest = api["sha"], api["digest"]
    verify(not os.path.lexists(out) and not source.is_symlink() and source.is_file()
           and source.stat().st_size == size, "require an original FULL image and a new destination")
    verify(shutil.disk_usage(out.parent).free >= size*2 + (2 << 30), "insufficient free space")
    commit = sp.check_output(["git", "rev-parse", "HEAD"], cwd=root, text=True).strip()
    verify(not sp.check_output(["git", "status", "--porcelain", "--untracked-files=no"], cwd=root),
           "build from a clean commit")
    sp.run(["python3", "-B", "scripts/sync-app-version.py", "--check"], cwd=root, check=True)
    verify((root/"www/network_config/VERSION").read_text().splitlines()[-1].strip() == VERSION,
           "wrong source version")
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".sa14-") as name:
        tmp = Path(name).resolve()
        fs, dest = tmp/"root.ext4", tmp/"release"
        usb = dest/"usb"
        usb.mkdir(parents=True, mode=0o700)
        with source.open("rb") as src, fs.open("xb") as dst:
            prefix = src.read(api["OFFSET"])
            h = hashlib.sha256(prefix)
            left = api["P2_LENGTH"] * api["SECTOR"]
            while left:
                buf = src.read(min(left, api["CHUNK"]))
                verify(buf, "short rootfs")
                h.update(buf)
                dst.write(buf)
                left -= len(buf)
            tail = src.read()
            h.update(tail)
            verify(h.hexdigest() == BASE_SHA and len(tail) == 1048064 and not any(tail),
                   "wrong .13 FULL or unexpected tail")
        verify(struct.unpack_from("<II", prefix, 470) == (api["P2"], api["P2_LENGTH"]), "wrong p2")
        boot = api["check_boot"](prefix, tmp)
        api["check_system"](fs)
        installed = patch(api, fs, tmp, commit)
        sp.run(["e2fsck", "-fn", fs], check=True)
        api["check_system"](fs)
        img = usb/"sdcard.img"
        with img.open("xb") as dst, fs.open("rb") as src:
            dst.write(prefix)
            shutil.copyfileobj(src, dst, api["CHUNK"])
            dst.write(tail)
            dst.flush()
            os.fsync(dst.fileno())
        verify(img.stat().st_size == size, "unexpected disk length")
        fel["verify_profile"](img, api["OFFSET"])
        fel["verify_payload_version"](img, api["OFFSET"], VERSION)
        raw = digest(img)
        receipt = (" ".join(("SA02M-SEALED-FEL-1", str(size), raw, api["BOOT_SHA"],
                             api["EPOCH_SHA"], api["SELECTOR_SHA"]))+"\n").encode()
        receiver = fel["render_identity_receiver"]((api["HERE"]/"autorun-sealed.sh").read_bytes(),
                                                   sha(receipt), size)
        hashes = {"sdcard.img": raw}
        for item, body in (("boot.scr", boot), ("autorun.sh", receiver), ("SEALED-FEL", receipt)):
            (usb/item).write_bytes(body)
            hashes[item] = sha(body)
        (usb/"autorun.sh").chmod(0o700)
        sp.run(["sh", "-n", usb/"autorun.sh"], check=True)
        sums = "".join(f"{v}  {k}\n" for k,v in hashes.items()).encode()
        (usb/"SHA256SUMS").write_bytes(sums)
        hashes["SHA256SUMS"] = sha(sums)
        manifest = dict(version=VERSION, profile="sa02m-1eth", status="TEST", repo_commit=commit,
                        bytes=size, parent_raw_sha256=BASE_SHA, files=hashes, installed=installed,
                        p2_lba=api["P2"], p2_sectors=api["P2_LENGTH"], sector_size=512,
                        ext4_bytes=api["BLOCKS"]*4096, unallocated_tail_bytes=len(tail),
                        fel_mode="single-pass", automatic_expansion=False, compression="none",
                        private_fel_required=True, fel_source_hash=False, fel_readback=False,
                        physical_install=False)
        (dest/"manifest.json").write_text(json.dumps(manifest, indent=2, sort_keys=True)+"\n")
        shutil.copyfile(api["HERE"]/"MPLC-RESTORE.md",dest/"MPLC-RESTORE.md")
        verify(not os.path.lexists(out), "destination appeared during build")
        dest.rename(out)
    print("Verified FULL", VERSION, size, raw)
