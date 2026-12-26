#!/usr/bin/env python3
# comment-mutation-proof-exempt: executes the overlay producer on a disposable donor and compares contents, metadata and refusal state.
"""Check the FULL overlay on disposable, unmounted ext4 files using e2fsprogs."""
import hashlib
from pathlib import Path
import runpy
import subprocess
import tempfile
import unittest
from unittest.mock import patch


ROOT = Path(__file__).resolve().parents[2]
IMAGING = ROOT / "tools/imaging"
ASSEMBLER = runpy.run_path(str(IMAGING / "assemble-full-1eth.py"))
IDENTITY = runpy.run_path(str(IMAGING / "full-identity.py"))

# Keep the expected release paths independent of the producer's file map.
REQUIRED = (
    "/opt/sa02m-alice/sa02m_alice/client/auto_provision.py",
    "/opt/sa02m-alice/sa02m_alice/client/converters.py",
    "/opt/sa02m-alice/sa02m_alice/client/device_registry.py",
    "/opt/sa02m-alice/sa02m_alice/client/main.py",
    "/opt/sa02m-alice/sa02m_alice/client/state_sender.py",
    "/opt/sa02m-rules/sa02m_rules/engine.py",
    "/opt/sa02m-rules/sa02m_rules/logic_templates.py",
    "/opt/sa02m-modbus-mqtt/bridge_dtv_ce.py",
    "/opt/sa02m-modbus-mqtt/bridge_mr02m.py",
)
STAMP = "/var/lib/sa02m-web-build/deployed_commit"
PIN = "/etc/sa02m-mac.conf"
STALE = b"old module\n"


class FullInventory(unittest.TestCase):
    def test_version_and_modules_come_from_the_requested_revision(self):
        def blob(command, *, cwd):
            self.assertEqual(cwd, ROOT)
            if command == ["git", "show", "-s", "--format=%ct", "revision"]:
                return b"1"
            self.assertEqual(command[:2], ["git", "show"])
            return command[2].encode()

        with patch.object(subprocess, "check_output", side_effect=blob):
            targets = IDENTITY["contents"](ROOT, "revision")
        for path in REQUIRED:
            self.assertEqual(targets.get(path), (("revision:" + path[1:]).encode(), 0, 0o644), path)
        self.assertEqual(targets.get("/var/www/network_config/VERSION"),
                         (b"revision:www/network_config/VERSION", 33, 0o644))


class FullIdentity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.commit = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=ROOT, text=True).strip()
        cls.targets = IDENTITY["contents"](ROOT, cls.commit)

    def donor(self, missing=None):
        temp = tempfile.TemporaryDirectory(dir=ROOT, prefix=".test-full-")
        self.addCleanup(temp.cleanup)
        self.tmp = Path(temp.name)
        self.fs = self.tmp / "root.ext4"
        tree = self.tmp / "donor"
        for path in set(self.targets).union(REQUIRED, {PIN}) - {missing}:
            file = tree / path.lstrip("/")
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_bytes(STALE)
            file.chmod(0o755 if path.startswith("/opt/sa02m-modbus-mqtt/") else 0o644)
        (tree / STAMP.lstrip("/")).write_text(IDENTITY["BASE_COMMIT"] + "\n")
        (tree / PIN.lstrip("/")).write_bytes(b"")
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-b", "4096", "-d", tree,
                        "-F", self.fs, "16M"], check=True)

    def test_replace_modules_from_commit(self):
        self.assertFalse(set(REQUIRED).difference(self.targets), "missing mandatory FULL modules")
        self.donor()
        read = ASSEMBLER["readfs"]
        for path in REQUIRED:
            self.assertEqual(read(self.fs, "cat " + path), STALE, path)
        installed = IDENTITY["patch"](ASSEMBLER, self.fs, self.tmp, self.commit)
        subprocess.run(["e2fsck", "-fn", self.fs], check=True)
        for path in REQUIRED:
            with self.subTest(path=path):
                blob = subprocess.check_output(
                    ["git", "cat-file", "blob", self.commit + ":" + path[1:]], cwd=ROOT)
                self.assertEqual(self.targets[path], (blob, 0, 0o644))
                self.assertEqual(read(self.fs, "cat " + path), blob)
                self.assertEqual(installed[path], hashlib.sha256(blob).hexdigest())
                stat = read(self.fs, "stat " + path)
                self.assertRegex(stat, rb"Type:\s+regular\s+Mode:\s+0644\b")
                self.assertRegex(stat, rb"User:\s+0\s+Group:\s+0\b")

    def test_missing_required_module_preserves_donor(self):
        missing = "/opt/sa02m-modbus-mqtt/bridge_mr02m.py"
        self.donor(missing)
        before = hashlib.sha256(self.fs.read_bytes()).digest()
        with self.assertRaises(ValueError) as error:
            IDENTITY["patch"](ASSEMBLER, self.fs, self.tmp, self.commit)
        self.assertEqual(str(error.exception), "missing " + missing)
        self.assertEqual(hashlib.sha256(self.fs.read_bytes()).digest(), before)


if __name__ == "__main__":
    unittest.main()
