"""Installer boundaries. All material is disposable and local."""
from pathlib import Path
from unittest.mock import patch
import importlib.util
import tempfile
import unittest

MODULE=Path(__file__).resolve().parents[2]/'tools/radio-matter-bridge/install-arm.py'
spec=importlib.util.spec_from_file_location("runtime_installer",MODULE)
install=importlib.util.module_from_spec(spec)
spec.loader.exec_module(install)


class Replacement(unittest.TestCase):
    def setUp(self):
        base=tempfile.TemporaryDirectory()
        self.addCleanup(base.cleanup)
        self.dest=Path(base.name).resolve()
        self.live=self.dest/'active'
        self.state=self.dest/'state'
        self.state.mkdir()
        self.old=self.dest/'sa02m-matter-bridge'
        self.new=self.dest/'staging'
        self.other=self.dest/'.sa02m-bridge-fallback'
        self.profile=self.dest/'etc'
        self.old.mkdir()
        self.new.mkdir()
        overrides=patch.multiple(install,OPT=self.dest,LIVE=self.live,STATE=self.state,PROFILE=self.profile)
        overrides.start()
        self.addCleanup(overrides.stop)

    def test_policy_preserves_previous_installation(self):
        with self.assertRaises(ValueError):
            install.switch(self.new,'install')
        with self.assertRaises(ValueError):
            install.switch(self.new,'upgrade')
        self.assertTrue(self.old.is_dir() and self.new.is_dir())

    def test_no_force_upgrade_of_busy_service(self):
        for marker in (self.live,self.state/'config.json'):
            marker.write_text('{"enabled":true}')
            with self.assertRaises(ValueError):
                install.inactive()
            marker.unlink()

    def test_neither_production_marker_allows_rollback(self):
        for marker in (self.profile,self.state/'production.lock'):
            marker.touch()
            with patch.object(install,'exchange') as change, self.assertRaisesRegex(ValueError,"production policy"):
                install.switch(None,'rollback')
            change.assert_not_called()
            marker.unlink()

    def test_unexpected_link_or_inode_refused(self):
        sample=self.old/'sample'
        sample.write_bytes(b'stand-in')
        link=self.old/'other'
        link.symlink_to(sample)
        with self.assertRaises(ValueError):
            install.inventory(self.old,secure=False)
        link.unlink()
        link.hardlink_to(sample)
        with self.assertRaises(ValueError):
            install.inventory(self.old,secure=False)

    def test_same_named_but_modified_archive_refused(self):
        fake=self.dest/'runtime.tgz'
        fake.write_bytes(b'not an approved distribution')
        with self.assertRaisesRegex(ValueError,'checksum'):
            install.run(fake,'verify')
