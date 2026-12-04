#!/usr/bin/env python3
"""Offline factory log and journal directory retirement, including raw ext4 name slack."""
import gzip
import importlib.util
import os
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
TOOL = ROOT/'tools/imaging/sanitize-factory-logs.py'
SOURCE_ID = 'c011d00df00dface123456789a112233'
if sys.platform == 'linux':
    spec = importlib.util.spec_from_file_location('factory_logs', TOOL)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    from offline_image import mount_id


@unittest.skipUnless(sys.platform == 'linux', 'Linux image descriptor semantics')
class FactoryLogs(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.a = self.root/'var/log'
        self.journal = self.root/'var/log.hdd/journal'
        self.a.mkdir(parents=True)
        self.old = self.journal/SOURCE_ID
        self.old.mkdir(parents=True)
        (self.old/'system.journal').write_bytes(bytes.fromhex(SOURCE_ID))
        (self.a/'journal').symlink_to('/var/log.hdd/journal')
        self.file = self.a/'armbian-hardware-monitor.log'
        self.file.write_text('fixture machine ' + SOURCE_ID)
        self.file.chmod(0o640)
        (self.a/'syslog.1.gz').write_bytes(gzip.compress(SOURCE_ID.encode()))
        self.journal.chmod(0o2750)
        os.setxattr(self.journal, 'user.fixture', b'kept')
        self.readme = self.a/'README'
        self.readme.write_text('package-owned information')

    def sanitize(self, apply):
        fd = os.open(self.root, os.O_DIRECTORY)
        try:
            return mod.sanitize(fd, mount_id(fd), apply)
        finally:
            os.close(fd)

    def test_original_refused_and_empty_directory_replaces_suspect_inode(self):
        with self.assertRaises(ValueError):
            self.sanitize(False)
        initial = self.journal.stat()
        self.sanitize(True)
        self.assertNotEqual(self.journal.stat().st_ino, initial.st_ino)
        self.assertEqual(self.journal.stat().st_mode, initial.st_mode)
        self.assertEqual(self.journal.stat().st_gid, initial.st_gid)
        self.assertEqual(os.getxattr(self.journal, 'user.fixture'), b'kept')
        self.assertEqual(list(self.journal.iterdir()), [])
        self.assertEqual(self.file.read_bytes(), b'')
        self.assertEqual(stat.S_IMODE(self.file.stat().st_mode), 0o640)
        self.assertFalse((self.a/'syslog.1.gz').exists())
        self.assertEqual(os.readlink(self.a/'journal'), '/var/log.hdd/journal')
        self.assertEqual(self.readme.read_text(), 'package-owned information')
        self.assertEqual(self.sanitize(False), 0)

    def test_unknown_journal_content_symlink_or_shared_log_refuses_before_actions(self):
        for target in ('unknown', 'alias', 'hardlink', 'journal-target'):
            with self.subTest(target=target):
                if target == 'unknown':
                    item = self.old/'private-project'
                    item.write_text('keep')
                elif target == 'alias':
                    item = self.old/'user-1000.journal'
                    item.symlink_to(self.readme)
                elif target == 'hardlink':
                    item = self.a/'syslog'
                    os.link(self.readme, item)
                else:
                    item = self.a/'journal'
                    item.unlink()
                    item.symlink_to('/tmp/outside')
                try:
                    with self.assertRaises((ValueError, OSError)):
                        self.sanitize(True)
                    self.assertTrue(self.file.stat().st_size)
                    self.assertEqual(self.readme.read_text(), 'package-owned information')
                finally:
                    item.unlink()

    def test_mplc_instance_logs_and_diagnostic_archives_exclude_factory_configuration(self):
        plc = self.a/'mplc4'
        for name in ('0', 'monitor', 'dumps/_old'):
            (plc/name).mkdir(parents=True)
        daily = plc/'0/2026_12_04_old.txt'
        dump = plc/'dumps/_old/report-2026_12_04T01_02_03Z.zip'
        service = plc/'monitor/monitor_daemon.log'
        other = plc/'0/project-description.txt'
        for file in (daily, dump, service, other):
            file.write_text('test payload')
        self.sanitize(True)
        self.assertFalse(daily.exists())
        self.assertFalse(dump.exists())
        self.assertEqual(service.read_bytes(), b'')
        self.assertEqual(other.read_text(), 'test payload')
        self.assertEqual(self.sanitize(False), 0)

    def test_cli_refuses_ordinary_tree(self):
        result = subprocess.run([sys.executable, TOOL, '--root', self.root, '--image', self.file,
                                 '--device', self.file, '--apply'], capture_output=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertTrue(self.file.stat().st_size)

    def test_offline_patcher_checks_real_helper_both_times(self):
        source = (ROOT/'tools/imaging/patch-firstboot-image.sh').read_text()
        for mode in ('--apply', '--check'):
            self.assertEqual(source.count(f'"$SCRIPT_DIR/sanitize-factory-logs.py" --root "$mnt" --device "$rootpart" --image "$IMG" {mode}'), 1)


if __name__ == '__main__':
    unittest.main()
