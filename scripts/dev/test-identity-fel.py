# comment-mutation-proof-exempt: executes the generated record and old-root guard on synthetic trees, and tests the in-memory receiver and initramfs.
"""Manufacturing tests with synthetic board data only."""
from pathlib import Path
import gzip
import hashlib
import re
import runpy
import struct
import subprocess
import tempfile
import unittest
import zlib

HERE = Path(__file__).resolve().parents[2] / "tools/imaging"
FEL = runpy.run_path(str(HERE/"assemble-sealed-fel.py"))
HOST = runpy.run_path(str(HERE/"prepare-board-fel.py"))
SOURCE = (HERE/"autorun-sealed.sh").read_bytes()
SIZE = 7818182656
CUSTOM = "/var/lib/fixture/group-a/unit.key"
DEFAULT = "/opt/mplc4/server/mplc.key"


def sha(body):
    return hashlib.sha256(body).hexdigest()


class OldRoot(unittest.TestCase):
    """Execute only the pre-write guards. No mounts, device nodes or disk images."""
    @classmethod
    def setUpClass(cls):
        cls.receiver = FEL["render_identity_receiver"](SOURCE, "1"*64, SIZE)
        script = cls.receiver.decode("ascii")
        helpers = []
        for name in ("check_file", "read_record", "check_marker", "stored_keys_ok"):
            match = re.search(r"^" + name + r"\(\) \{\n.*?^\}", script, re.M | re.S)
            if not match:
                raise AssertionError("missing guard: " + name)
            helpers.append(match[0])
        cls.guards = "\n".join(helpers) + r"""
# Portable shims for the two BusyBox commands. Compare the fixture bytes
# directly and only return their expected digest on an exact match.
stat() { n=$(wc -c < "$3"); echo "$((n+0))"; }
digest() { cmp -s "$1" expected && printf '%s\n' "$expected_hash"; }
view=$PWD/root
media=$PWD/media
receipt_pin=$1
bond=$2
record_hash=$bond
expected_hash=$3
read_record < record || exit 11
check_marker || exit 12
stored_keys_ok || exit 13
"""

    def test_guards_run_before_write_and_marker_survives_until_readback(self):
        script = self.receiver.decode("ascii")
        session = script.split("session_ok() {", 1)[1].split("\n}", 1)[0]
        self.assertIn('    read_record < "$session/record" || return 1', session.splitlines())
        recheck = script.split("board_recheck() {", 1)[1].split("\n}", 1)[0]
        lines = [line.strip() for line in recheck.splitlines() if not line.lstrip().startswith("#")]
        order = ["session_ok || die ", "check_marker || die ", "stored_keys_ok || die ",
                 'if [ "$resume" = 1 ]', '(set -C; printf ']
        positions = [next(i for i, line in enumerate(lines) if line.startswith(prefix)) for prefix in order]
        self.assertEqual(positions, sorted(positions))
        self.assertLess(script.index("\nboard_recheck\n"), script.index('dd of="$target"'))
        restore = script.split("board_restore() {", 1)[1].split("\n}", 1)[0]
        self.assertLess(restore.index('read_private "$key_dest"'), restore.index('\n    rm "$marker" ||'))

    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "root"
        self.root.mkdir()
        self.marker = self.base / "media/.sa02m-incomplete"
        self.marker.parent.mkdir()
        self.sample = b"synthetic"
        self.capture()

    def capture(self, path=CUSTOM, mode="active", key=None):
        key = self.sample if key is None else key
        record = dict(sid="12"*16, cid="34"*16, profile="sa02m-1eth", mode=mode,
                      eth0="02:11:22:33:44:ff", key_path=path, key_size=len(key),
                      key_sha256=sha(key) if key else None)
        items = HOST["session_items"](self.receiver, record, key)
        self.row = items["record"]
        self.assertNotIn(CUSTOM.encode(), self.receiver)
        self.assertEqual(items["record.sha256"], (sha(self.row) + "\n").encode())
        self.bond = items["record.sha256"]
        (self.base / "expected").write_bytes(key)
        self.expected_hash = sha(key)

    def put(self, path=CUSTOM, body=None):
        file = self.root / path.lstrip("/")
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(self.sample if body is None else body)
        return file

    def check(self, status=0, row=None):
        data = self.row if row is None else row
        (self.base / "record").write_bytes(data)
        result = subprocess.run(["/bin/sh", "-eu", "-c", self.guards, "guards", "1"*64,
                                 sha(data), self.expected_hash], cwd=self.base, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, status)
        self.assertFalse(result.stdout or result.stderr)

    def test_custom_key_change_or_removal_stops_a_first_write(self):
        self.put()
        self.check()
        file = self.put(body=b"different")
        self.check(13)
        file.unlink()
        self.check(13)

    def test_new_or_pending_cannot_erase_a_later_key(self):
        for mode in ("new", "pending"):
            with self.subTest(mode=mode):
                self.capture(mode=mode, key=b"")
                self.check()
                for body in (self.sample, b""):
                    file = self.put(body=body)
                    self.check(13)
                    self.marker.write_bytes(self.bond)
                    self.check(13)
                    self.marker.unlink()
                    file.unlink()

    def test_interrupted_restore_must_match_the_same_record(self):
        self.marker.write_bytes(self.bond)
        self.check()
        changed = self.put(body=b"different")
        self.check(13)
        changed.unlink()
        self.put(DEFAULT)
        self.check()
        self.put(DEFAULT, b"different")
        self.check(13)
        self.capture(path="/etc/fixture/other.key")
        self.check(12)

    def test_marker_is_one_exact_regular_record(self):
        self.marker.write_bytes(self.bond + b"\n")
        self.check(12)
        saved = self.marker.rename(self.base / "saved")
        saved.write_bytes(self.bond)
        self.marker.symlink_to(saved)
        self.check(12)

    def test_known_paths_remain_exclusive(self):
        for path in (DEFAULT, "/opt/mplc4/mplc.key", "/opt/mplc4/license.key", "/etc/fixture/custom.key"):
            with self.subTest(path=path):
                self.capture(path=path)
                current = self.put(path)
                self.check()
                duplicate = self.put(DEFAULT if path != DEFAULT else "/opt/mplc4/license.key")
                self.check(13)
                duplicate.unlink()
                current.unlink()

    def test_linked_file_or_ancestor_fails_even_on_retry(self):
        self.marker.write_bytes(self.bond)
        key = self.put()
        moved = key.rename(self.base / "saved")
        key.symlink_to(moved)
        self.check(13)
        key.unlink()
        key.parent.rmdir()
        key.parent.symlink_to(self.base / "absent", target_is_directory=True)
        self.check(13)

    def test_invalid_path_and_legacy_record_cannot_be_admitted(self):
        self.check(11, self.row.replace(b"SA02M-BOARD-2", b"SA02M-BOARD-1"))
        for path in ("/tmp/a/b.key", "/etc/b.key", "/opt/x/../b.key", "/var/lib//b.key",
                     "/opt/.x/b.key", "/opt/x/*", "/etc/x/a.key extra", "/opt/x/" + "a"*250 + ".key"):
            with self.subTest(path=path):
                with self.assertRaises(ValueError):
                    self.capture(path=path)
                self.check(11, self.row.replace(CUSTOM.encode(), path.encode()))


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
                           eth0="02:11:22:33:44:ff", key_path=CUSTOM,
                           key_size=len(self.key), key_sha256=sha(self.key))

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
