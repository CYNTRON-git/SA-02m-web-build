#!/usr/bin/env python3
# comment-mutation-proof-exempt: executes the installed early MAC command against isolated sysfs, IP and ifupdown fixtures.
"""Exercise the boot and late Ethernet paths on Linux, without using a real device."""
import hashlib
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[2]
spec = importlib.util.spec_from_file_location("identity", ROOT / "usr/local/sbin/sa02m-net-identity.py")
network = importlib.util.module_from_spec(spec)
spec.loader.exec_module(network)
PRIMARY = "02:12:34:ab:ff:ff"
SECONDARY = "02:12:34:ac:00:00"
FALLBACK = "02:53:01:23:45:66"
OTHER = "02:01:12:23:34:45"


class Identity(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        r = self.root = Path(tmp.name).resolve()
        self.sys = r / "sys/class/net"
        self.ready = r / "run/sa02m-eth0-mac-ready"
        self.ready.parent.mkdir()
        self.add("eth0", 2)
        self.override = r / "etc/sa02m-mac.conf"
        self.override.parent.mkdir()
        self.pin(PRIMARY)
        self.sid = r / "sys/bus/nvmem/devices/sunxi-sid0/nvmem"
        self.sid.parent.mkdir(parents=True)
        self.sid.write_bytes(bytes.fromhex("ac"*12+"01234567"))
        self.calls = r / "calls"
        self.calls.touch()
        self.bin = r / "commands"
        self.bin.mkdir()
        for name in ("cat", "mv", "mktemp", "rm", "od", "tr"):
            (self.bin / name).symlink_to(shutil.which(name))
        (self.bin / "logger").write_text("#!/bin/sh\nexit 0\n")
        (self.bin / "logger").chmod(0o700)
        shim = self.bin / "ip"
        shim.write_text("""#!/bin/sh
set -eu
[ "$1 $2 $3" = "link set dev" ]
printf '%s\\n' "$*" >> calls
d=sys/class/net/$4
case "$5" in
    down) echo 0x1002 >"$d/flags" ;;
    up) echo 0x1003 >"$d/flags" ;;
    address)
        [ "$(cat "$d/flags")" = 0x1002 ]
        [ "$FAULT" != "$4" ] || exit 0
        echo "$6" >"$d/address"
        if [ "$FAULT" = index ]; then echo 7 >sys/class/net/eth0/ifindex; fi ;;
    *) exit 2 ;;
esac
""")
        shim.chmod(0o700)
        boot = (ROOT / "etc/sa02m-pre-start.sh").read_text()
        # No access to optional GPIO, I2C or reboot logging, even on failure.
        boot = boot[:boot.index("# ── i2c-2")]
        boot = boot.replace("/usr/local/sbin/sa02m-eth-early.sh", str(shim))
        for base in ("/sys/", "/run/", "/etc/", "/dev/"):
            boot = boot.replace(base, str(r) + base)
        (r / "dev").mkdir()
        self.boot = r / "boot"
        self.boot.write_text(boot)

    def pin(self, value):
        self.override.write_text('SA02M_MAC_ETH0="' + value + '"  # factory\n')

    def add(self, name, index, flags="0x1002", addr=OTHER):
        d = self.sys / name
        d.mkdir(parents=True)
        for k,v in dict(ifindex=index, address=addr, flags=flags).items():
            (d / k).write_text(f"{v}\n")
        return d

    def run_boot(self, mode="--mac-only", *, fault="", ok=True):
        r = subprocess.run([shutil.which("bash"), self.boot, mode], cwd=self.root,
                           env=dict(PATH=str(self.bin), FAULT=fault, LC_ALL="C"), text=True,
                           capture_output=True, timeout=5)
        self.assertEqual(r.returncode == 0, ok, (r.stderr, self.calls.read_text()))
        if mode == "--mac-only":
            self.assertEqual(self.ready.exists(), ok)
        return self.calls.read_text().splitlines()

    def test_saved_odd_mac_carries_across_two_octets_and_survives_restart(self):
        second = self.add("eth1", 4, "0x1003", "02:20:01:11:22:33")
        self.run_boot()
        self.assertEqual(self.ready.read_text(), f"2 {PRIMARY}\n")
        self.assertEqual((second / "address").read_text().strip(), SECONDARY)
        self.assertEqual((second / "flags").read_text().strip(), "0x1003")
        self.calls.write_text("")
        self.assertEqual(self.run_boot(), [])

    def test_config_is_never_executed_and_conflicts_do_not_write(self):
        for line in ("SA02M_MAC_ETH0=$(echo marker > PWN)", "source ./bad",
                     "SA02M_MAC_ETH0=" + PRIMARY + "\nSA02M_MAC_ETH0=" + PRIMARY,
                     "SA02M_MAC_ETH0=" + PRIMARY + "\nSA02M_MAC_ETH1=" + OTHER,
                     "SA02M_MAC_ETH0=" + PRIMARY + "\0"):
            self.override.write_text(line)
            self.ready.write_text("stale")
            self.assertEqual(self.run_boot(ok=False), [])
            self.assertFalse((self.root / "PWN").exists())
        for addr in ("01:00:00:00:00:ff", "00:00:00:00:00:00",
                     "ff:ff:ff:ff:ff:ff", "02:ff:ff:ff:ff:ff", "02:00:00:00:ff:100"):
            self.pin(addr)
            self.assertEqual(self.run_boot(ok=False), [])

    def test_other_interface_collision_rejected_before_io(self):
        self.add("br0", 5, addr=SECONDARY)
        self.assertEqual(self.run_boot(ok=False), [])

    def test_absent_port_not_created_and_late_add_does_not_touch_primary(self):
        self.run_boot()
        self.assertFalse((self.sys / "eth1").exists())
        second = self.add("eth1", 3, addr="02:20:01:11:22:33")
        self.calls.write_text("")
        self.assertEqual(self.run_boot("--late-mac"), ["link set dev eth1 address " + SECONDARY])
        self.assertEqual((second / "flags").read_text().strip(), "0x1002")
        self.calls.write_text("")
        (self.sys / "eth0/ifindex").write_text("7\n")
        self.assertEqual(self.run_boot("--late-mac", ok=False), [])

    def test_false_success_on_either_port_and_index_change_block_publication(self):
        self.add("eth1", 3, addr="02:20:01:11:22:33")
        for fault in ("index", "eth0", "eth1"):
            (self.sys / "eth0/address").write_text(OTHER + "\n")
            (self.sys / "eth1/address").write_text("02:20:01:11:22:33\n")
            self.run_boot(fault=fault, ok=False)
        self.assertFalse(self.ready.exists())

    def test_blank_or_absent_override_uses_historical_sid_algorithm(self):
        self.override.write_bytes(b"")
        self.run_boot()
        self.assertEqual(self.ready.read_text(), f"2 {FALLBACK}\n")
        self.override.unlink()
        self.sid.write_bytes(bytes.fromhex("1a"*12+"1100c101"))
        self.run_boot()
        self.assertEqual(self.ready.read_text(), "2 02:53:11:00:c1:00\n")
        self.sid.write_bytes(bytes(16))
        self.run_boot(ok=False)

    def test_stale_hwaddress_removed_in_managed_stanzas_only(self):
        directory = self.root / "etc/network"
        (directory / "interfaces.d").mkdir(parents=True)
        main = directory / "interfaces"
        conf = directory / "interfaces.d/eth0.conf"
        other = b"iface usb0 inet manual\n hwaddress ether 02:01:02:03:04:05\n"
        custom = b"# hwaddress unchanged\niface eth0 inet static\n address 192.0.2.10\n"
        main.write_bytes(other)
        conf.write_bytes(custom + b" hwaddress ether 02:00:00:00:00:02\n")
        with patch.object(network, "check_regular", side_effect=lambda path, size: path.lstat()):
            network.clean_stanzas(directory)
            before = conf.stat()
            network.clean_stanzas(directory)
        self.assertEqual(conf.read_bytes(), custom)
        self.assertTrue(os.path.samestat(before, conf.stat()))
        self.assertEqual(main.read_bytes(), other)
        conf.unlink()
        conf.symlink_to(main)
        with self.assertRaises(ValueError):
            network.clean_stanzas(directory)


    def test_retry_without_marker_checks_binding_then_initializes_primary(self):
        (self.sys / "eth0/flags").write_text("0x1003\n")
        with patch.multiple(network, NET=self.sys, READY=self.ready, LOCK=self.root / "lock",
                            STATUS=self.root / "missing", EARLY=self.boot, OVERRIDE=self.override), \
                patch.object(network, "check_regular"), patch.object(network, "clean_stanzas"), \
                patch.object(network.subprocess, "run") as command:
            network.apply("retry")
            self.assertEqual([c.args[0][-1] for c in command.call_args_list], ["pin-active", "--mac-only"])
            command.reset_mock()
            command.side_effect = subprocess.CalledProcessError(1, "pin-active")
            with self.assertRaises(subprocess.CalledProcessError):
                network.apply("retry")
            self.assertEqual([c.args[0][-1] for c in command.call_args_list], ["pin-active"])
            self.assertFalse(self.ready.exists())

    def test_cold_retry_uses_restored_mac_before_mplc_starts(self):
        with patch.multiple(network, NET=self.sys, READY=self.ready, LOCK=self.root / "lock",
                            STATUS=self.root / "missing", EARLY=self.boot, OVERRIDE=self.override), \
                patch.object(network, "check_regular"), patch.object(network, "clean_stanzas"), \
                patch.object(network.subprocess, "check_output", return_value="inactive\n") as state, \
                patch.object(network.subprocess, "run") as command:
            network.apply("retry")
            self.assertEqual([c.args[0][-1] for c in command.call_args_list], ["--mac-only"])
            self.assertEqual(state.call_args.args[0][-1], "mplc4.service")
            command.reset_mock()
            state.return_value = "active\n"
            network.apply("retry")
            self.assertEqual([c.args[0][-1] for c in command.call_args_list], ["pin-active", "--mac-only"])

    def test_retry_with_marker_never_reassigns_primary(self):
        self.ready.write_text(f"2 {PRIMARY}\n")
        with patch.multiple(network, NET=self.sys, READY=self.ready, LOCK=self.root / "lock",
                            EARLY=self.boot, OVERRIDE=self.override), \
                patch.object(network, "check_regular"), patch.object(network, "clean_stanzas") as clean, \
                patch.object(network.subprocess, "run") as command:
            network.apply("retry")
            command.assert_not_called()
            self.add("eth1", 3)
            network.apply("retry")
            clean.assert_not_called()
            self.assertEqual([c.args[0][-1] for c in command.call_args_list], ["--late-mac"])
            self.assertEqual(self.ready.read_text(), f"2 {PRIMARY}\n")

    def test_live_primary_recaptures_license_before_any_mac_change(self):
        status = self.root / "status"
        with patch.object(network, "STATUS", status), patch.object(network, "NET", self.sys), \
                patch.object(network, "check_regular"), patch.object(network.subprocess, "run") as command:
            network.protect_live_identity()
            command.assert_not_called()
            (self.sys / "eth0/flags").write_text("0x1003\n")
            network.protect_live_identity()
            self.assertEqual(command.call_args.args[0][-1], "pin-active")
            (self.sys / "eth0/flags").write_text("0x1002\n")
            status.touch()
            command.side_effect = subprocess.CalledProcessError(1, "pin-active")
            with self.assertRaises(subprocess.CalledProcessError):
                network.protect_live_identity()

    def test_legacy_backup_does_not_copy_or_restore_binding(self):
        collect = (ROOT / "etc/sa02m-web-backup.sh").read_text()
        collect = collect[collect.index("collect_paths() {"):collect.index("\nTMP=")]
        cmd = collect.replace("/etc/", str(self.root / "etc") + "/") + "\ncollect_paths"
        (self.root / "etc/sa02m_network.conf").write_text("# ordinary settings\n")
        result = subprocess.run(["bash", "-c", cmd], cwd=self.root, text=True,
                                capture_output=True, timeout=8)
        self.assertEqual(result.returncode, 0)
        self.assertNotIn("sa02m-mac.conf", result.stdout)
        self.assertIn("sa02m_network.conf", result.stdout)
        restore = (ROOT / "etc/sa02m-restore-backup.sh").read_text().replace(
            "/etc/", str(self.root / "etc") + "/")
        for path, body, ok in (("/etc/sa02m-mac.conf", b"", True),
                               ("/etc/network/interfaces.d/eth0.conf",
                                b"iface eth0 inet manual\n hwaddress ether 02:01:02:03:04:05\n", False)):
            dest = str(self.root / path[1:])
            Path(dest).parent.mkdir(exist_ok=True, parents=True)
            item = dict(path=dest, archive_path="files/sample", sha256=hashlib.sha256(body).hexdigest())
            manifest = json.dumps(dict(schema_version=1, paths=[item])).encode()
            archive = self.root / "saved.tar.gz"
            with tarfile.open(archive, "w:gz") as package:
                for filename, payload in (("backup-manifest.json", manifest), ("files/sample", body)):
                    member = tarfile.TarInfo(filename)
                    member.size = len(payload)
                    package.addfile(member, io.BytesIO(payload))
            r = subprocess.run(["bash", "-s", "--", "--dry-run", str(archive)], input=restore,
                               cwd=self.root, timeout=10, capture_output=True, text=True)
            self.assertEqual(r.returncode == 0, ok, r.stderr)
            if ok:
                self.assertIn("validated 0 files", r.stdout)
            else:
                self.assertIn("network override", r.stderr)

    def test_archive_v2_does_not_import_hwaddress(self):
        sys.path.insert(0, str(ROOT / "opt/sa02m-update"))
        from lib import config_archive_policy as archive
        for line in (b"   hwaddress ether 02:00:00:00:00:03\n", b"hwaddress 02:00:00:00:00:03\n"):
            path = "/etc/network/interfaces.d/eth1.conf"
            stream = io.BytesIO(line)
            with self.assertRaises(archive.ArchiveError):
                archive.validate_content(path, stream, len(line))
            self.assertEqual(stream.tell(), 0)
            archive.validate_content(path, io.BytesIO(b"# " + line), len(line) + 2)


if __name__ == "__main__":
    unittest.main()
