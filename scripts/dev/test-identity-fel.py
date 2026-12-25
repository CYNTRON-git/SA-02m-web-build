"""Manufacturing tests with synthetic board data only."""
from pathlib import Path
import gzip
import hashlib
import runpy
import struct
import subprocess
import unittest
import zlib

HERE = Path(__file__).resolve().parents[2] / "tools/imaging"
FEL = runpy.run_path(str(HERE/"assemble-sealed-fel.py"))
HOST = runpy.run_path(str(HERE/"prepare-board-fel.py"))
SOURCE = (HERE/"autorun-sealed.sh").read_bytes()
SIZE = 7818182656


def sha(body):
    return hashlib.sha256(body).hexdigest()


class Receiver(unittest.TestCase):
    def setUp(self):
        self.rx = FEL["render_identity_receiver"](SOURCE, "1"*64, SIZE)
        entry = HOST["entry"]
        body = entry("bin/auto_mount", b"original", 10, 0o100755)
        body += entry("TRAILER!!!", b"", 0, 0)
        self.base = bytes(64)+gzip.compress(body)
        pins = HOST["FEL"]
        self.addCleanup(pins.__setitem__, HOST["INIT"], pins[HOST["INIT"]])
        pins[HOST["INIT"]] = sha(self.base)
        self.key = b"synthetic fixture only"
        self.record = dict(sid="12"*16, cid="34"*16, profile="sa02m-1eth", mode="active",
                           eth0="02:11:22:33:44:ff", key_size=len(self.key), key_sha256=sha(self.key))

    def test_order_and_single_pass(self):
        subprocess.run(["sh", "-n"], input=self.rx, check=True)
        markers = [b"\nboard_admit\n", b"\nrelease_export\n", b"\nboard_recheck\n",
                   b'dd of="$target"', b'\nstage "WRITTEN:', b"\nboard_restore\n", b"\nreboot ||"]
        self.assertEqual(sorted(markers, key=self.rx.index), markers)
        self.assertEqual(self.rx.count(b'dd of="$target"'), 1)
        self.assertIn(b"chunks=1864\n", self.rx)
        for phrase in [b'if="$target"', b'digest "$image"', b"reboot -f", self.key,
                       self.record["eth0"].encode(), b"stage 'VERIFIED"]:
            self.assertNotIn(phrase, self.rx)

    def test_private_initramfs_and_crcs(self):
        ram = HOST["make_ramdisk"](self.base, self.rx, self.record, self.key)
        head = bytearray(ram[:64])
        crc = struct.unpack_from(">I", head, 4)[0]
        struct.pack_into(">I", head, 4, 0)
        self.assertEqual(zlib.crc32(head), crc)
        self.assertEqual(struct.unpack_from(">I", head, 12)[0], len(ram)-64)
        self.assertEqual(struct.unpack_from(">I", head, 24)[0], zlib.crc32(ram[64:]))
        raw = gzip.decompress(ram[64:])
        self.assertIn(b"SA02M_MAC_ETH0=02:11:22:33:44:ff\n", raw)
        self.assertEqual(raw.count(self.key), 1)
        self.assertIn(HOST["AUTOMOUNT"], raw)
        self.assertIn(self.rx, raw)
        self.assertNotIn(b"/bin/sh /mnt/autorun.sh", raw)

    def test_unverified_input_is_rejected(self):
        make = HOST["make_ramdisk"]
        for edit in ({"key_size": 0}, {"mode": "blank"}, {"cid": "0"*32}, {"sid": "X"*32},
                     {"profile": "sa02m-2eth"}, {"key_sha256": "0"*64}):
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                make(self.base, self.rx, dict(self.record, **edit), self.key)
        with self.assertRaises(ValueError):
            make(self.base+b"bad", self.rx, self.record, self.key)
        with self.assertRaises(ValueError):
            make(self.base, SOURCE, self.record, self.key)

    def test_empty_target_has_no_key_or_manual_mac(self):
        for mode in ("new", "blank"):
            row = dict(self.record, mode=mode, key_size=0, key_sha256=None)
            ram = HOST["make_ramdisk"](self.base, self.rx, row, b"")
            body = gzip.decompress(ram[64:])
            self.assertNotIn(b"etc/sa02m-session/mplc.key\x00", body)
            self.assertNotIn(b"etc/sa02m-session/mac\x00", body)

    def test_profile_and_version_checks_precede_restoration(self):
        for dst in (b"var/www/network_config/VERSION", b"usr/local/sbin/sa02m-net-identity.py",
                    b"usr/local/sbin/sa02m-pre-start.sh", b"usr/local/sbin/sa02m-mplc-identity.py"):
            self.assertIn(b'check_file "$view/'+dst+b'"', self.rx)
        self.assertLess(self.rx.index(b"restore_layout ||"), self.rx.index(b'copy_private "$session/mac"'))
        self.assertIn(b"unreadable old root", self.rx)
        self.assertIn(b"different interrupted enrollment", self.rx)


if __name__ == "__main__":
    unittest.main()
