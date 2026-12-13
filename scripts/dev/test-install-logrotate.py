#!/usr/bin/env python3
# comment-mutation-proof-exempt: runs shipped shell calls in a disposable root tree and checks file contents, metadata and rollback.
"""Exercise only the logrotate steps, never run a complete installer on the host."""
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
STEPS = {'01-system.sh': 'sa02m-mplc4', '04-flasher.sh': 'sa02m-flasher',
         '13-agent-api.sh': 'sa02m-agent-api'}
VENDOR = b'/var/log/mplc4/*.log {\n missingok\n}\n'


class LogrotateInstall(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.repo = self.work / 'repo/etc/logrotate.d'
        self.live = self.work / 'etc/logrotate.d'
        self.backups = self.work / 'var/backups'
        self.live.mkdir(parents=True)
        self.backups.mkdir(parents=True)
        shutil.copytree(ROOT/'etc/logrotate.d', self.repo)
        self.conf = self.work/'logrotate.conf'
        self.conf.write_text(f'include {self.live}\n')

    def run_step(self, module='01-system.sh', *, success=True, rootfs=False):
        existing_dirs = set(self.live.glob('.sa02m-rule.*'))
        rule = STEPS[module]
        src = (ROOT/'scripts'/module).read_text()
        lines = [line for line in src.splitlines() if line.startswith('sa02m_install_logrotate ')]
        self.assertEqual(len(lines), 1)
        call = lines[0]
        prefix = {'01-system.sh':'$ETC_REPO','04-flasher.sh':'$ETC_DIR','13-agent-api.sh':'$BASE_DIR/etc'}[module]
        mode = ' system' if module == '01-system.sh' else ''
        self.assertEqual(call, f'sa02m_install_logrotate "{prefix}/logrotate.d/{rule}" '
                               f'/etc/logrotate.d/{rule}{mode} || exit 1')
        # Retarget only the three known arguments. Never eval the rest of the module.
        call = call.replace(' /etc/logrotate.d/', ' "$WORK"/etc/logrotate.d/')
        call = call.replace(' || exit 1', (' ' if module=='01-system.sh' else ' install ') +
                            '"$WORK/var/backups" || exit 1')
        env = dict(os.environ, WORK=str(self.work), BASE_DIR=str(self.repo.parents[1]),
                   ETC_REPO=str(self.repo.parent), ETC_DIR=str(self.repo.parent),
                   LOG_FILE=str(self.work/'install.log'), SA02M_ROOTFS_BUILD='1' if rootfs else '')
        proc = subprocess.run(['bash', '-euc', 'source scripts/lib.sh\n'+call],
                              cwd=ROOT, env=env, text=True, capture_output=True, timeout=15)
        self.assertEqual(proc.returncode == 0, success, proc.stderr)
        self.assertEqual(set(self.live.glob('.sa02m-rule.*')), existing_dirs)
        return proc.stderr

    def debug(self, success):
        # Opt-in for a Linux image with logrotate and the product's account.
        exe = os.environ.get('SA02M_TEST_LOGROTATE')
        if exe:
            result = subprocess.run([exe, '-d', '-s', '/dev/null', str(self.conf)],
                                    text=True, capture_output=True, timeout=10)
            self.assertEqual(result.returncode == 0, success, result.stderr)

    def test_zero_bytes_preserve_every_backup_and_valid_similar_name(self):
        valid = self.live/'sedUSER99'
        valid.write_bytes(b'/var/log/valid.log {\n missingok\n}\n')
        original = valid.read_bytes()
        old = self.backups/'sedugpz00.logrotate.corrupt'
        old.write_bytes(b'previous')
        for n in (112, 113):
            (self.live/'sedugpz00').write_bytes(bytes(n))
            self.debug(False)
            (self.live/'wtmp').write_bytes(bytes(154))
            self.run_step()
            self.assertEqual(valid.read_bytes(), original)
            self.assertEqual(old.read_bytes(), b'previous')
            self.assertFalse((self.live/'sedugpz00').exists())
            self.assertEqual((self.live/'wtmp').read_bytes(), (self.repo/'wtmp').read_bytes())
            self.debug(True)
        self.assertCountEqual([p.read_bytes() for p in self.backups.iterdir()],
                              [b'previous',bytes(112),bytes(113),bytes(154),bytes(154)])
        before = set(self.backups.iterdir())
        self.run_step()
        self.assertEqual(set(self.backups.iterdir()), before)

    def test_lf_only_for_all_modules_and_rootfs(self):
        self.live.rmdir()
        for module, name in STEPS.items():
            src = self.repo/name
            expected = src.read_bytes()
            src.write_bytes(expected.replace(b'\n',b'\r\n'))
            dest = self.live/name
            self.run_step(module,rootfs=True)
            self.assertEqual(dest.read_bytes(), expected)
            meta = dest.stat()
            self.assertEqual((meta.st_mode & 0o7777, meta.st_uid, meta.st_gid),(0o644,0,0))
            self.run_step(module)
            self.assertEqual(dest.stat().st_ino, meta.st_ino)
        self.debug(True)

    def test_interrupted_staging_and_disabled_rules_are_inert(self):
        orphan = self.live/'.sa02m-rule.interrupted'
        orphan.mkdir()
        (orphan/'unfinished').write_bytes(bytes(112))
        (self.live/'off.disabled').write_bytes(bytes(112))
        (self.live/'blank').write_bytes(b'\n')
        self.debug(True)
        self.run_step()
        self.assertEqual((self.live/'off.disabled').read_bytes(),bytes(112))
        self.assertEqual((self.live/'blank').read_bytes(),b'\n')
        self.assertEqual((orphan/'unfinished').read_bytes(),bytes(112))
        self.assertFalse(list(self.backups.iterdir()))
        self.debug(True)

    def test_regular_vendor_and_symlink_win_but_inactive_rules_do_not(self):
        for name in ('vendor.bak','vendor.disabled','vendor.dpkg-old'):
            (self.live/name).write_bytes(VENDOR)
        (self.live/'comment').write_bytes(b'  # /var/log/mplc4/*.log\n')
        self.run_step()
        own = self.live/'sa02m-mplc4'
        self.assertTrue(own.exists())
        other = self.live/'vendor'
        for linked in (False, True):
            if linked:
                (self.work/'real').write_bytes(VENDOR)
                other.symlink_to(self.work/'real')
            else:
                other.write_bytes(VENDOR)
            self.run_step()
            self.assertEqual(other.is_symlink(),linked)
            self.assertEqual(other.read_bytes(),VENDOR)
            self.assertFalse(own.exists())
            self.debug(True)
            other.unlink()
            self.run_step()
            self.assertTrue(own.exists())
        self.assertEqual(len(list(self.backups.iterdir())),2)

    def test_backup_failure_or_invalid_source_never_truncates_live_rule(self):
        dest = self.live/'sa02m-flasher'
        dest.write_bytes(b'previous bytes\n')
        self.backups.rmdir()
        self.backups.write_bytes(b'not a directory')
        self.run_step('04-flasher.sh',success=False)
        self.assertEqual(dest.read_bytes(),b'previous bytes\n')
        self.backups.unlink()
        (self.repo/dest.name).write_bytes(bytes(112))
        self.run_step('04-flasher.sh',success=False)
        self.assertEqual(dest.read_bytes(),b'previous bytes\n')
        self.assertEqual(list(self.live.iterdir()),[dest])

    def check_alias(self, *, dangling=False, hard=False):
        own = self.live/'sa02m-mplc4'
        alias = self.live/'legacy'
        if not dangling:
            own.write_bytes(VENDOR)
        if hard:
            os.link(own, alias)
        else:
            alias.symlink_to(own.name)
        inode = alias.lstat().st_ino
        if not dangling:
            self.debug(False)
        # This sorts before the alias. Even unrelated repairs must wait.
        corrupt = self.live/'aaa'
        corrupt.write_bytes(bytes(112))
        for _ in range(3):
            message = self.run_step(success=False)
            self.assertIn(str(alias), message)
            self.assertIn(str(own), message)
            self.assertEqual(alias.lstat().st_ino, inode)
            self.assertEqual(own.exists(), not dangling)
            if not dangling:
                self.assertEqual(own.read_bytes(), VENDOR)
                self.assertTrue(alias.samefile(own))
            self.assertEqual(corrupt.read_bytes(), bytes(112))
            self.assertFalse(list(self.backups.iterdir()))
        alias.rename(self.live/'legacy.disabled')
        self.run_step()
        self.debug(True)

    def test_symlink_to_own_rule_refuses_before_repair(self):
        self.check_alias()

    def test_dangling_symlink_to_own_rule_refuses_before_repair(self):
        self.check_alias(dangling=True)

    def test_hardlink_to_own_rule_refuses_before_repair(self):
        self.check_alias(hard=True)


if __name__ == '__main__':
    unittest.main(verbosity=2)
