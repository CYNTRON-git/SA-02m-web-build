"""Negative controls for build and service admission. No Docker or target required."""
from pathlib import Path
import subprocess
import tempfile
import unittest

import admit
import build
import overlay


class Limits(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.unit = self.root / "system.slice/test.service"
        self.unit.mkdir(parents=True)

    def accepted(self, kind, n, path="0::/system.slice/test.service"):
        return admit.check(kind, "MemAvailable:     %d kB\n" % (n * 1024), path, self.root)

    def test_require_actual_limit_and_headroom(self):
        for kind, (high, maximum) in admit.BUDGETS.items():
            with self.subTest(service=kind):
                for key, value in (("high", high), ("max", maximum)):
                    (self.unit / ("memory." + key)).write_text(str(value * admit.MIB))
                self.assertTrue(self.accepted(kind, maximum + 64))
                self.assertFalse(self.accepted(kind, maximum + 63))
                self.assertFalse(self.accepted(kind, 491, "0::/"))
                self.assertFalse(self.accepted(kind, 491, "0::/../system.slice/test.service"))
                self.assertFalse(self.accepted(kind, 491, "3:cpu:/system.slice/test.service"))
                (self.unit / "memory.max").write_text("1")
                self.assertFalse(self.accepted(kind, 491))

    def test_only_one_resident_node_service(self):
        first = "sa02m-matter.service"
        second = "sa02m-zjs@0000000000000001.service"
        self.assertFalse(admit.single_owner(self.root, first))
        for name in (first, second):
            (self.root / ("sa02m-budget-" + name)).mkdir()
            self.assertEqual(admit.single_owner(self.root, first), name == first)
        self.assertFalse(admit.single_owner(self.root, second))
        (self.root / ("sa02m-budget-" + first)).rmdir()
        self.assertTrue(admit.single_owner(self.root, second))

    def test_old_kernel_and_low_memory(self):
        self.assertFalse(self.accepted("matter", 140))
        self.assertFalse(self.accepted("zjs", 140))
        with self.assertRaises(OSError):
            self.accepted("matter", 512)


class Release(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path = Path(tmp.name)

    def test_config_matrix(self):
        config = self.path / ".config"
        check = ["bash", str(build.HERE / "check.sh"), "rt", ".config"]
        required = (build.HERE / "required.config").read_text() + "\nCONFIG_PREEMPT_RT=y\n"
        for key in ("", "CONFIG_MEMCG=y", "CONFIG_TUN=y", "CONFIG_BT_HCIUART=y", "CONFIG_IPV6=y",
                    "CONFIG_USB_SERIAL_CP210X=m", "CONFIG_CRYPTO_USER_API_AEAD=y",
                    "CONFIG_PREEMPT_RT=y", "CONFIG_CRYPTO_USER_API_ENABLE_OBSOLETE=n"):
            with self.subTest(key=key):
                config.write_text(required.replace(key, key.partition("=")[0] + "=y"
                                  if key.endswith("=n") else "") if key else required)
                result = subprocess.run(check, cwd=self.path, capture_output=True)
                self.assertEqual(result.returncode, int(bool(key)), result.stdout)

    def test_forged_manifests(self):
        sums = self.path / "SHA256SUMS"
        sums.write_text(("0" * 64 + "  zImage\n") * 2)
        with self.assertRaises(ValueError):
            build.verify("rt", self.path)
        sums.write_text("0" * 64 + "  ../kernel.config\n")
        with self.assertRaises(ValueError):
            build.verify("smp", self.path)
        with self.assertRaises(ValueError):
            build.verify_thread(self.path)

    def test_reject_before_unpack(self):
        file = self.path / "archive"
        file.write_bytes(b"foreign")
        for name in overlay.PIN:
            with self.assertRaisesRegex(ValueError, "checksum"):
                overlay.service(name, file, self.path / "root", self.path / "units")
            self.assertFalse((self.path / "root").exists())


if __name__ == "__main__":
    unittest.main()
