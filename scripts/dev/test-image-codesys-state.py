#!/usr/bin/env python3
"""Regression tests on an isolated Linux root; no vendor payload or real identity."""
import contextlib
import hashlib
import importlib.util
import os
from pathlib import Path
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
SPEC = importlib.util.spec_from_file_location('vendor_state', ROOT/'tools/imaging/sanitize-codesys-state.py')
factory = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(factory)


def fixture(root, uid=65534, gid=65534):
    def put(path, content):
        dest = root/path
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(content)
        return dest
    put('etc/passwd', f'codemeter-backend-classic:x:{uid}:{gid}::/:/usr/sbin/nologin\n'.encode())
    pkg = {}
    for path, name in factory.PUBLIC.items():
        value = ('synthetic '+path).encode()
        put(path, value)
        pkg.setdefault(name, []).append((path, hashlib.md5(value).hexdigest()))
    trust = factory.PLC+'/.pki/trusted/cert/test-ca.der'
    value = b'public local trust anchor'
    put(trust,value)
    pkg['codesyscontrol'].append((trust,hashlib.md5(value).hexdigest()))
    for name, files in pkg.items():
        put('var/lib/dpkg/info/'+name+'.list',''.join('/'+path+'\n' for path, _ in files).encode())
        put('var/lib/dpkg/info/'+name+'.md5sums',''.join(md+'  '+path+'\n' for path, md in files).encode())
    base = '1234567_'+'a'*40
    private = [
        factory.CMACT+'/'+base+'.'+suffix for suffix in ('wbc','WibuCmActLic','WibuCmActDyn')
    ]+[factory.CMACT+'/Catalogue.WibuCmHt',factory.SPOOL+'/BuHt.winsecurity',factory.SPOOL+'/FS98miniHead.winsecurity',
       factory.PKI+'/cert/'+'1'*40+'.der',factory.PKI+'/key/'+'2'*40+'.key',factory.PLC+'/.Audit.log',factory.PLC+'/codesyscontrol.log']
    for path in private:
        body=b'synthetic catalogue' if path.endswith(('Catalogue.WibuCmHt','BuHt.winsecurity')) else ('synthetic '+path).encode()
        leaf=put(path,body)
        if path.startswith((factory.CMACT+'/', factory.SPOOL+'/')):
            os.chown(leaf,uid,gid)
            os.chown(leaf.parent,uid,gid)
    (root/factory.PKI/'key_exportable').mkdir()
    return private


class FactoryStateTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.private = fixture(self.root)
        self.ctx = contextlib.ExitStack()
        self.addCleanup(self.ctx.close)
        fd = self.ctx.enter_context(factory.opened(self.root, os.O_DIRECTORY | os.O_RDONLY))
        self.image=factory.Image(fd, factory.mount_id(fd), self.ctx)

    def inspect(self):
        plan=self.image.plan()
        self.image.package_ownership(plan)
        self.image.reject_stray_copies(plan, factory.plan_fingerprints(plan))
        return plan

    def test_classifies_only_scoped_unowned_files(self):
        self.assertEqual(set(self.inspect()),set(self.private))
        self.assertTrue((self.root/factory.PLC/'.pki/trusted/cert/test-ca.der').is_file())
        for path in factory.PUBLIC:
            self.assertEqual((self.root/path).read_bytes(),('synthetic '+path).encode())

    def test_changed_rights_policy_and_unknown_directory_entry_fail_before_mutation(self):
        for path in (factory.PLC+'/.ObjectDatabase.csv',factory.CMACT+'/new-shape',factory.PKI+'/backup',factory.PKI+'/key_exportable/unreviewed.key',factory.PLC+'/.UserDatabase.csv'):
            with self.subTest(path=path):
                leaf=self.root/path
                leaf.write_bytes(b'operator state')
                with self.assertRaises(ValueError): self.inspect()
                leaf.unlink()
                self.assertTrue(all((self.root/k).is_file() for k in self.private))

    def test_no_hardlink_symlink_or_renamed_copy(self):
        key=self.root/self.private[7]
        spare=self.root/'backup.bin'
        os.link(key,spare)
        with self.assertRaisesRegex(ValueError, 'hard link'): self.inspect()
        spare.unlink()
        spare.write_bytes(key.read_bytes())
        with self.assertRaisesRegex(ValueError, 'duplicate donor'): self.inspect()
        spare.unlink()
        key.rename(spare)
        key.symlink_to(spare)
        with self.assertRaisesRegex(ValueError, 'file type'): self.inspect()
        self.assertTrue(spare.is_file())

    def test_resets_only_matching_runtime_assignments(self):
        path = self.root/factory.USER_CFG
        path.parent.mkdir(parents=True)
        original = b'; special comment\r\n[CmpUserMgr]\r\nSecurity.UserMgmtEnforce=YES\r\n'
        manager = b'AsymmetricAuthKey=' + b'2'*40 + b'\r\n'
        channel = b'[CmpSecureChannel]\r\nSECURITY.CommunicationMode=ONLY_ENCRYPTED\r\n'
        certificate = b'CertificateHash = ' + b'1'*40 + b'\r\n'
        path.write_bytes(original+manager+channel+certificate)
        os.chmod(path, 0o640)
        os.setxattr(path, 'user.fixture', b'preserved')
        change = self.image.config_change(self.inspect())
        self.image.reset_assignments(change)
        self.assertEqual(path.read_bytes(), original+channel)
        self.assertEqual(path.stat().st_mode & 0o777, 0o640)
        self.assertEqual(os.getxattr(path, 'user.fixture'), b'preserved')
        self.assertIsNone(self.image.config_change(self.inspect()))
        for bad in (manager+manager, b'AsymmetricAuthKey='+b'3'*40+b'\n',
                    b'; captured other reference '+b'2'*40+b'\n'):
            path.write_bytes(original+bad)
            with self.assertRaises(ValueError): self.image.config_change(self.inspect())
            self.assertEqual(path.read_bytes(), original+bad)

    def test_postcheck_rejects_reintroduced_reference_after_private_keys_are_gone(self):
        captured = factory.key_name_fingerprints(self.inspect())
        self.assertEqual(len(captured),2)
        for name in self.private:
            (self.root/name).unlink()
        cfg = self.root/factory.USER_CFG
        cfg.parent.mkdir()
        cfg.write_bytes(b'[Other]\nUntouched=YES\n')
        self.assertIsNone(self.image.config_change({},captured))
        for copied in (b'; old key = '+b'2'*40, b'Changed='+b'f'+b'1'*40+b'e'):
            cfg.write_bytes(b'[Other]\n'+copied+b'\r\n; new text\n')
            with self.assertRaisesRegex(ValueError, 'recorded donor identity'):
                self.image.config_change({},captured)

    def test_out_of_scope_license_suffix_and_nested_backup(self):
        extra=self.root/'other/vendor-backup'
        extra.mkdir(parents=True)
        for name in ('saved.wbc','saved.wbb','extra.WibuCmLif','unknown.WibuCmActLic','Catalogue.WibuCmHt','FS98miniHead.winsecurity'):
            duplicate=extra/name
            duplicate.write_bytes(b'unknown donor archive')
            with self.assertRaisesRegex(ValueError,'outside its reviewed location'):
                self.inspect()
            duplicate.unlink()

    def test_refuses_operator_trust_or_quarantine_without_deleting(self):
        extra=self.root/factory.PLC/'.pki/trusted/cert/other-ca.der'
        extra.write_bytes(b'operator trust')
        with self.assertRaisesRegex(ValueError,'template and package owner'):
            self.inspect()
        self.assertEqual(extra.read_bytes(),b'operator trust')
        extra.unlink()
        unknown=self.root/factory.PLC/'.pki/quarantine/pending'
        unknown.parent.mkdir()
        unknown.write_bytes(b'old peer')
        with self.assertRaisesRegex(ValueError,'trust or quarantine'):
            self.inspect()
        self.assertTrue(unknown.exists())

    def test_package_ownership_and_unmodified_public_template(self):
        path=self.root/'var/lib/dpkg/info/other.list'
        path.write_text('/'+self.private[0]+'\n')
        with self.assertRaisesRegex(ValueError, 'package-owned'):self.inspect()
        path.unlink()
        (self.root/next(iter(factory.PUBLIC))).write_bytes(b'replaced')
        with self.assertRaisesRegex(ValueError, 'differs from dpkg'):self.inspect()

    def test_clean_tree_postcheck_uses_original_fingerprints(self):
        plan = self.inspect()
        known = factory.plan_fingerprints(plan)
        key = self.root/self.private[7]
        moved = key.read_bytes()
        for name in self.private:
            (self.root/name).unlink()
        unrelated_name = self.root/'temporary.bin'
        unrelated_name.write_bytes(moved)
        empty = self.image.plan()
        self.assertEqual(empty, {})
        with self.assertRaisesRegex(ValueError, 'duplicate donor'):
            self.image.reject_stray_copies(empty, known)

    def test_guard_rejects_live_tree_and_mounts(self):
        with self.assertRaises((OSError,ValueError)):
            factory.sanitize(self.root,Path('/dev/null'),Path(__file__),True,self.root/'fingerprints')
        with self.assertRaisesRegex(ValueError, 'mount boundary'):
            factory.require_mount(self.image.root,self.image.mid+1)
        self.assertEqual(len(self.inspect()),len(self.private))

    def test_firstboot_applies_and_checks_before_sealing(self):
        script=(ROOT/'tools/imaging/patch-firstboot-image.sh').read_text()
        start=script.index('mount "$rootpart" "$mnt"')
        for mode in ('apply', 'check'):
            needle='"$SCRIPT_DIR/sanitize-codesys-state.py" --root "$mnt" --device "$rootpart" --image "$IMG" --'+mode
            self.assertEqual(script.count(needle),1)
            index=script.index(needle)
            self.assertGreater(index,start)
            self.assertIn('|| die',script[index:].splitlines()[1])
            start=index
        self.assertLess(start,script.index('install -d "$mnt/etc/systemd/system"'))


if __name__ == '__main__':
    if os.geteuid() != 0:
        os.execvp('sudo', ['sudo', '-n', '--', sys.executable, '-I', '-B', str(Path(__file__).resolve()), *sys.argv[1:]])
    unittest.main()
