"""Production admission negatives with inert, invalid test input. No customer credentials."""
import base64
import json
import os
from pathlib import Path
import subprocess
import tempfile


def run():
    if not (os.geteuid() == 0 and Path('/.dockerenv').is_file() and Path.cwd() == Path('/lab')):
        raise SystemExit('Requires disposable root lab')
    assert os.listdir('/sys/class/net') == ['lo']
    os.umask(0o077)
    marker = base64.b64encode(b'!' * 32).decode()
    data = dict(v=1, vendorId=1, productId=1, vendorName='fixture', productName='fixture',
                serialNumber='fake-id', dac=marker, pai=marker, cd=marker, key=marker)
    assert len(base64.b64decode(marker)) == 32
    path = Path('/lab/placeholder')
    path.write_text(json.dumps(data))
    path.chmod(0o600)
    # The signed runtime reads the already open FD after dropping privileges.
    with tempfile.TemporaryDirectory(dir='/tmp') as folder:
        os.chown(folder,65534,65534)
        binary = str(Path('/lab/bridge.mjs'))
        def reject(*flags, raw=False, access=os.O_RDONLY):
            fd = os.open(path,access)
            try:
                args = [str(fd) if value == 'FD' else value for value in flags]
                command = ['node',binary] + ([] if raw else ['--check-attestation']) + args
                sample = (b'{"id":1,"op":"start","devices":[]}\n' if raw else b'')
                result = subprocess.run(command,cwd=folder,env=dict(HOME=folder,PATH='/usr/local/bin:/usr/bin:/bin'),
                                        user=65534,group=65534,extra_groups=[],pass_fds=(fd,),
                                        input=sample,capture_output=True,timeout=30)
            finally:
                os.close(fd)
            assert result.returncode != 0 and not result.stderr
            expected = dict(ok=False,error='attestation')
            if raw:
                expected.update(id=1)
            assert json.loads(result.stdout) == expected
            # Some Node builds create an empty or populated .cache directory.
            # No Matter state or issuer input may be retained by the checker.
            assert not any(f.name != '.cache' for f in Path(folder).iterdir())
            for item in Path(folder).rglob('*'):
                if item.is_file():
                    saved = item.read_bytes()
                    assert marker.encode() not in saved and b'fake-id' not in saved
        production = ('--attestation','production','--credential-fd','FD')
        reject('--attestation','test')
        reject('--attestation','production')
        reject('--attestation','production','--attestation','test','--credential-fd','FD')
        reject('--attestation','test','--credential-fd','FD',raw=True)
        reject(*production)
        reject(*production,raw=True)
        reject(*production,access=os.O_RDWR)
        path.chmod(0o640)
        reject(*production)
        path.chmod(0o600)
        print('PASS 8 refusals with one redacted response, no SDK storage and no pairing secrets')
    if Path('attestation.mjs').is_file():
        subprocess.run(['node','provider.mjs'],check=True,timeout=30)
    assert os.listdir('/sys/class/net') == ['lo']


if __name__ == '__main__':
    run()
