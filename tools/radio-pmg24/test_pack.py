"""Offline wheel assembler checks. Use only a synthetic package and a test cache."""
import hashlib
import importlib.util
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
import zipfile

HERE = Path(__file__).resolve().parent
SPEC = importlib.util.spec_from_file_location("pmg24_pack", HERE / "pack.py")
pack = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(pack)


class Installer(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)
        self.target = self.folder / "destination"
        self.wheel = self.folder / "fixture-1.0-py3-none-any.whl"

    def stage(self, member):
        with zipfile.ZipFile(self.wheel, "w") as z:
            z.writestr(member, "pass")
        digest = hashlib.sha256(self.wheel.read_bytes()).hexdigest()
        lock = self.folder / "list"
        lock.write_text(f"{digest} https://files.pythonhosted.org/packages/{self.wheel.name}\n")
        patcher = patch.object(pack, "LOCK", lock)
        self.addCleanup(patcher.stop)
        patcher.start()

    def test_packer_pins(self):
        digest = hashlib.sha256(pack.LOCK.read_bytes()).hexdigest()
        self.assertIn('VENDOR_SHA = "' + digest + '"',
                      (HERE.parents[1] / "opt/sa02m-radio/pmg24.py").read_text())
        rows = pack.LOCK.read_text().splitlines()
        self.assertEqual(len(rows), 6)
        for row in rows:
            self.assertRegex(row, r"^[0-9a-f]{64} https://files\.pythonhosted\.org/packages/.+-py3-none-any\.whl$")

    def test_verified_bundle_without_overwrite(self):
        self.stage("fixture/__init__.py")
        self.assertEqual(pack.prepare(self.target, self.folder), 1)
        self.assertTrue((self.target / "pmg24-vendor/pmg24-ready").is_file())
        with self.assertRaises(FileExistsError):
            pack.prepare(self.target, self.folder)

    def test_tampered_cache(self):
        self.stage("fixture/__init__.py")
        self.wheel.write_bytes(b"corrupt")
        with self.assertRaisesRegex(ValueError, "checksum"):
            pack.prepare(self.target, self.folder)
        self.assertEqual(list(self.target.iterdir()), [])

    def test_wheel_redirections(self):
        for member in ("../escape", "/outside", "loader.pth", "fixture.data/bin/tool"):
            self.stage(member)
            with self.subTest(member=member), self.assertRaisesRegex(ValueError, "member"):
                pack.prepare(self.target, self.folder)
            self.assertEqual(list(self.target.iterdir()), [])
