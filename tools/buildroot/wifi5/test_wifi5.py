"""Negative controls. No target hardware, kernel installation, root or network required."""
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
import build
import install


class Boundaries(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def test_firmware_override_precedence(self):
        release = install.RELEASES["rt"]
        fw = self.root / "lib/firmware"
        name = "mediatek/mt7610u.bin"
        normal = fw / name
        normal.parent.mkdir(parents=True)
        normal.write_bytes(b"preserved distribution file")
        normal.chmod(0o664)
        normal.parent.chmod(0o775)
        install.no_overrides(fw, release, name)
        for parent in (fw / "updates", fw / "updates" / release):
            for suffix in ("", ".xz", ".zst", ".gz"):
                f = parent / (name + suffix)
                f.parent.mkdir(parents=True,exist_ok=True)
                f.write_bytes(b"higher priority")
                with self.assertRaises(ValueError):
                    install.no_overrides(fw, release, name)
                f.unlink()
        (fw/"updates"/"mediatek").rmdir()
        (fw/"updates"/"mediatek").symlink_to(normal.parent)
        with self.assertRaises(ValueError):
            install.no_overrides(fw,release,name)
        self.assertEqual(normal.read_bytes(),b"preserved distribution file")
        self.assertEqual(normal.stat().st_mode & 0o777,0o664)

    def test_custom_paths(self):
        install.check_firmware_source("quiet root=/dev/mmcblk2p2", "\n")
        for cmdline, param in [("firmware_class.path=/custom", ""),("root=foo", "/different")]:
            with self.assertRaises(ValueError):
                install.check_firmware_source(cmdline,param)

    def test_pinned_payloads(self):
        for key in install.RELEASES:
            pins = install.manifest(install.HERE / f"{key}.sha256")
            self.assertEqual({n for n in pins if n.endswith(".ko")},
                             {"modules/"+n+".ko" for n in install.NAMES})
            self.assertEqual(len(install.NAMES),12)
            self.assertFalse(any("hwsim" in n for n in pins))
            self.assertEqual(set(install.manifest(install.HERE/f"{key}.qa.sha256")),
                             {"qa/mac80211_hwsim.ko"})
        with self.assertRaises(ValueError):
            install.check_profile(self.root,"rt",install.HERE)

    def test_no_unsigned_override(self):
        source = self.root / "payload"
        source.write_bytes(b"verified")
        dst = self.root / "existing"
        dst.write_bytes(b"existing")
        with patch.object(install,"secure_target"):
            with self.assertRaises(ValueError):
                install.select_changes([(source,dst,install.sha(source))])
            self.assertEqual(dst.read_bytes(),b"existing")
            dst.unlink()
            dst.symlink_to(source)
            with self.assertRaises(ValueError):
                install.select_changes([(source,dst,install.sha(source))])
            self.assertTrue(dst.is_symlink())

    def test_new_files_rolled_back_if_copy_verification_fails(self):
        source=self.root/"one"
        source.write_bytes(b"expected")
        entries=[(source,self.root/"a",install.sha(source)),(source,self.root/"b","0"*64)]
        with patch.object(install,"secure_target"), patch.object(install,"indexes") as indexes:
            with self.assertRaises(ValueError):
                install.apply(entries,["rt"])
            indexes.assert_called_once_with(["rt"])
            self.assertFalse((self.root/"a").exists() or (self.root/"b").exists())
            self.assertEqual(source.read_bytes(),b"expected")

    def test_manifest_paths_and_inputs(self):
        path=self.root/"x"
        for names in [["a","a"],["../dir"],["/etc"],["a/../b"],[]]:
            path.write_text("".join("f"*64+"  "+name+"\n" for name in names))
            with self.assertRaises(ValueError):
                install.manifest(path)
        with self.assertRaises(ValueError):
            build.verify_kernel(self.root,"rt")


if __name__=="__main__":
    unittest.main()
