"""Exercise the installer probe in real isolated venvs with competing import roots."""
import hashlib
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
import venv

SOURCE = Path(__file__).resolve().parents[1]
ROOT = SOURCE.parents[1]


class LockedOrigins(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.venv = root / 'venv'
        venv.EnvBuilder(with_pip=False).create(self.venv)
        self.python = self.venv / 'bin/python'
        site = subprocess.check_output([self.python, '-I', '-c',
                'import sysconfig; print(sysconfig.get_path("platlib"))'], text=True).strip()
        self.site = Path(site)
        self.ambient = root / 'other-packages'
        self.ambient.mkdir()
        (self.site / 'reference.pth').write_text(str(self.ambient) + '\n')
        modules = ['cryptography/__init__.py', 'cryptography/hazmat/bindings/_rust.py', 'cffi.py', 'pycparser.py',
                   '_cffi_backend.py', 'pyhap/accessory_driver.py', 'segno.py']
        for prefix in (self.ambient, self.site):
            for name in modules:
                path = prefix / name
                path.parent.mkdir(exist_ok=True, parents=True)
                path.write_text('origin = "fixture"\n')
            backend = prefix / 'cryptography/hazmat/backends/openssl/backend.py'
            backend.parent.mkdir(exist_ok=True, parents=True)
            backend.write_text('from types import SimpleNamespace\nbackend=SimpleNamespace(openssl_version_text=lambda:"OpenSSL 4.1.1")\n')
        self.lock = root / 'requirements.lock'
        self.lock.write_text('cryptography==51.0.1\ncffi==2.1.1\npycparser==3.12\n')
        for line in self.lock.read_text().splitlines():
            name, ver = line.split('==')
            info = self.site / (name + '-' + ver + '.dist-info')
            info.mkdir()
            (info / 'METADATA').write_text(f'Name: {name}\nVersion: {ver}\n')
        members = {name:{'path':str(path), 'sha256':hashlib.sha256((self.site/path).read_bytes()).hexdigest()}
                   for name,path in [('cffi', '_cffi_backend.py'), ('cryptography', 'cryptography/hazmat/bindings/_rust.py')]}
        self.manifest = root / 'manifest.json'
        self.manifest.write_text(json.dumps({'groups':{'opcua':{'native':{'openssl':'4.1.1', 'members':members}}}}))
        self.command = [self.python, '-I', SOURCE / 'verify-locked.py', self.lock, self.manifest]
        self.env = dict(os.environ, PYTHONPATH=str(self.ambient))

    def test_private_and_ambient_backend(self):
        subprocess.run(self.command, env=self.env, check=True)
        (self.site / '_cffi_backend.py').unlink()
        fail = subprocess.run(self.command, env=self.env, capture_output=True, text=True)
        self.assertNotEqual(fail.returncode, 0)
        self.assertIn('outside its venv: _cffi_backend', fail.stderr)

    def test_stamped_venv_rechecks_origin_and_preserves_it_on_offline_failure(self):
        (self.site / '_cffi_backend.py').unlink()
        marker = self.venv / '.sa02m-lock.sha256'
        marker.write_text(hashlib.sha256(self.lock.read_bytes()).hexdigest() + '\n')
        empty = self.venv.parent / 'wheels'
        empty.mkdir()
        lib = (ROOT / 'scripts/lib.sh').read_text()
        start = lib.index('sa02m_venv_install_locked() {')
        function = lib[start:lib.index('\n}',start)+2]
        script = function + '\nlog() { :; }\nsa02m_venv_install_locked "$@"'
        args = [self.venv, self.lock, 'cffi', empty, '', *self.command[2:]]
        completed = subprocess.run(['bash','-c',script,'probe',*args], env=dict(self.env,LOG_FILE=os.devnull),
                                   capture_output=True, timeout=45)
        self.assertNotEqual(completed.returncode, 0)
        self.assertTrue(marker.is_file() and (self.venv / 'bin/python').exists())


if __name__ == '__main__':
    unittest.main()
