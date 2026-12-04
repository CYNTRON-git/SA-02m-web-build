#!/usr/bin/python3
"""Authenticate and cache the optional offline wheels supplied in a full ARM kit."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import tempfile


SUPERSEDED = {
    'cryptography-50.0.2-cp311-abi3-manylinux_2_31_armv7l.whl': 'ac9ed99d81760c62fe89d5f0815cdfa1ba9a35141cf30f1c2d044f04b4803d2e',
}


def sha(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def regular(path):
    return stat.S_ISREG(path.lstat().st_mode)


def stage(source, destination):
    wheels = source / 'vendor/homekit'
    if wheels.is_symlink() or not wheels.is_dir():
        raise ValueError('invalid HomeKit kit directory')
    rows = json.loads((source / 'vendor-src/admission/homekit/package-files.json').read_bytes())['wheels']
    expected = {name:row for name,row in rows.items() if name.endswith(('-none-any.whl','_armv7l.whl'))}
    pins = {}
    for line in (source / 'opt/sa02m-homekit/requirements.lock').read_text().replace('\\\n', ' ').splitlines():
        if not line or line.startswith(('#','--')):
            continue
        name, hashes = line.split(maxsplit=1)
        pins[name] = set(re.findall(r'--hash=sha256:([a-f0-9]{64})', hashes))
    actual = {p.name for p in wheels.iterdir()}
    projects = set()
    if set(expected) != actual:
        raise ValueError('incomplete or unexpected HomeKit wheel inventory')
    for name,row in expected.items():
        project, version, *_ = name.split('-')
        pin = project.replace('_','-') + '==' + version
        path = wheels / name
        if (pin in projects or row['sha256'] not in pins.get(pin, set()) or not regular(path)
                or path.stat().st_size != row['bytes'] or sha(path) != row['sha256']):
            raise ValueError('incorrect locked wheel: ' + name)
        projects.add(pin)
    if not projects or projects != set(pins):
        raise ValueError('HomeKit closure differs from lock')
    for directory in (*reversed(destination.parents), destination):
        directory.mkdir(mode=0o755, exist_ok=True)
        attrs = directory.lstat()
        if not stat.S_ISDIR(attrs.st_mode) or attrs.st_uid != 0 or attrs.st_mode & 0o022:
            raise ValueError('untrusted wheel cache: ' + str(directory))
    retired = []
    for path in destination.glob('*.whl'):
        attrs = path.lstat()
        digest = (sha(path) if stat.S_ISREG(attrs.st_mode) and attrs.st_uid == 0 and attrs.st_nlink == 1
                  and not attrs.st_mode & 0o022 else None)
        if path.name in expected and digest == expected[path.name]['sha256']:
            continue
        if digest is None or SUPERSEDED.get(path.name) != digest:
            raise ValueError('unrecognized existing wheel: ' + path.name)
        retired.append(path)
    for name,row in expected.items():
        target = destination / name
        if target.is_file():
            continue
        fd, tmp = tempfile.mkstemp(prefix='.homekit-stage-', dir=destination)
        try:
            with os.fdopen(fd, 'wb') as out, (wheels / name).open('rb') as src:
                shutil.copyfileobj(src, out)
                out.flush()
                os.fchmod(out.fileno(), 0o644)
                os.fsync(out.fileno())
            if sha(Path(tmp)) != row['sha256']:
                raise ValueError('changed staged wheel: ' + name)
            os.replace(tmp, target)
        finally:
            Path(tmp).unlink(missing_ok=True)
    dfd = os.open(destination, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(dfd)
        for path in retired:
            path.unlink()
        os.fsync(dfd)
    finally:
        os.close(dfd)
    return len(expected)


if __name__ == '__main__':
    source = Path(__file__).resolve().parents[1]
    print('HomeKit offline wheels:', stage(source, Path('/opt/vendor-installers/homekit')))
