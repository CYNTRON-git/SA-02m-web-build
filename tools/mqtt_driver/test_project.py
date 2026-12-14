"""Exercise the driver as a source project, without a controller or git."""
import hashlib
import io
import json
import tarfile
import tempfile
import unittest
from pathlib import Path

import project as driver


class ProjectTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.root = self.directory / "driver"
        driver.export(driver.ROOT, self.root)

    def test_offline_export(self):
        self.assertTrue((self.root / driver.BASE / "modbus_mqtt_bridge.py").is_file())
        self.assertFalse((self.root / driver.BASE / "sa02m_telemetry.py").exists())
        self.assertFalse((self.root / "www").exists())
        self.assertFalse(list(self.root.rglob("*.yaml")))
        with self.assertRaises(FileExistsError):
            driver.export(driver.ROOT, self.root)
        result = driver.check(self.root)
        self.assertEqual(result, driver.check(driver.ROOT))
        archive = driver.archive(result)
        self.assertEqual(archive, driver.archive(driver.check(self.root)))
        with tarfile.open(fileobj=io.BytesIO(archive)) as source:
            self.assertEqual(set(source.getnames()), set(result))
            for path in source:
                self.assertEqual(source.extractfile(path).read(), result[path.name])

    def test_payload_and_deploy_are_both_bound(self):
        files = driver.check(self.root)
        deploy = [{"src": p, "dst": "/" + p} for p in files if p.startswith("opt/")]
        driver.verify_package(self.root, deploy)
        for invalid in (deploy[:-1], deploy + [deploy[0]], deploy + [{"src": "other", "dst": deploy[0]["dst"]}]):
            with self.assertRaises(ValueError):
                driver.verify_package(self.root, invalid)
        deploy[0]["dst"] = "/opt/other"
        with self.assertRaises(ValueError):
            driver.verify_package(self.root, deploy)
        (self.root / driver.BASE / "bridge_mqtt.py").write_text("changed")
        with self.assertRaisesRegex(ValueError, "bridge_mqtt.py"):
            driver.verify_package(self.root, deploy)

    def test_missing_and_extra_files(self):
        extra = self.root / driver.BASE / "bridge_extra.py"
        extra.touch()
        with self.assertRaisesRegex(ValueError, "bridge_extra.py"):
            driver.check(self.root)
        extra.unlink()
        path = self.root / driver.BASE / "bridge_mqtt.py"
        path.unlink()
        with self.assertRaises(ValueError):
            driver.check(self.root)
        path.symlink_to(driver.ROOT / driver.BASE / "bridge_mqtt.py")
        with self.assertRaisesRegex(ValueError, "symlink"):
            driver.check(self.root)

    def test_import_is_pinned_and_preserves_board_files(self):
        source = self.directory / "candidate"
        driver.export(self.root, source)
        board = self.root / driver.BASE / "sa02m_telemetry.py"
        board.write_text("board-owned")
        filename = driver.BASE / "bridge_meta.py"
        (source / filename).write_bytes((source / filename).read_bytes() + b"\n")
        before = (self.root / filename).read_bytes()
        version = json.loads((source / driver.LOCK).read_bytes())["version"]
        with self.assertRaises(ValueError):
            driver.freeze(source, version)
        version = version.rsplit(".", 1)[0] + "." + str(int(version.split(".")[-1]) + 1)
        driver.freeze(source, version)
        digest = hashlib.sha256((source / driver.LOCK).read_bytes()).hexdigest()
        with self.assertRaises(ValueError):
            driver.import_project(self.root, source, "0"*64)
        self.assertEqual((self.root / filename).read_bytes(), before)
        driver.import_project(self.root, source, digest)
        self.assertEqual((self.root / filename).read_bytes(), before + b"\n")
        self.assertEqual(board.read_text(), "board-owned")
        self.assertEqual(driver.check(self.root), driver.check(source))

    def test_dependency_changes_require_separate_review(self):
        source = self.directory / "candidate"
        driver.export(self.root, source)
        (source / driver.BASE / "devices_tables.py").write_text("external")
        driver.freeze(source, "999.1.0.0")
        digest = hashlib.sha256((source / driver.LOCK).read_bytes()).hexdigest()
        with self.assertRaisesRegex(ValueError, "dependency"):
            driver.import_project(self.root, source, digest)


if __name__ == "__main__":
    unittest.main()
