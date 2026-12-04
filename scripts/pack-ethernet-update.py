#!/usr/bin/env python3
"""Pack a full SA-02m release from one Git commit and its locked offline dependencies."""
import argparse
import email
import gzip
import hashlib
import io
import itertools
import json
import os
from pathlib import Path
import re
import shutil
import stat
import sys
import subprocess
import tarfile
import tempfile
import zipfile


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'tools' / 'imaging'))
from release_ticket_scan import inspect_release


NODE_DIR = 'vendor/nodered'
WHEEL_DIR = 'vendor/homekit'
MANIFEST = 'etc/vendor-payloads.json'
LOCK = 'opt/sa02m-homekit/requirements.lock'
WHEEL_MANIFEST = 'vendor-src/admission/homekit/package-files.json'
ARM = {'manylinux_2_31_armv7l', 'manylinux2014_armv7l', 'manylinux_2_17_armv7l', 'linux_armv7l'}
DIGEST = r'[0-9a-f]{64}'


def require(ok, message):
    if not ok:
        raise ValueError(message)


def canonical(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def parse_lock(text):
    pins = {}
    for line in re.sub(r'\\\r?\n', ' ', text).splitlines():
        line = line.partition('#')[0].strip()
        if not line or line in ('--require-hashes', '--only-binary=:all:'):
            continue
        spec, *hashes = line.split()
        pin = re.fullmatch(r'([\w.-]+)==([\w.+!-]+)', spec, re.ASCII)
        require(pin and hashes and all(re.fullmatch('--hash=sha256:' + DIGEST, h) for h in hashes),
                'unsupported or unhashed requirement: ' + spec)
        name, version = canonical(pin[1]), pin[2]
        require(name not in pins, 'duplicate requirement: ' + name)
        pins[name] = (version, {h.split(':', 1)[1] for h in hashes})
    require(pins, 'empty HomeKit lock')
    return pins


def read_payload(path, allowed, expected_size=None):
    require(not path.is_symlink() and path.is_file(), 'expected regular file: ' + str(path))
    descriptor = os.open(path, os.O_RDONLY | getattr(os, 'O_NOFOLLOW', 0) | getattr(os, 'O_NONBLOCK', 0))
    with os.fdopen(descriptor, 'rb') as stream:
        info = os.fstat(stream.fileno())
        require(stat.S_ISREG(info.st_mode), 'expected regular file: ' + str(path))
        size = info.st_size
        require(0 < size <= 160 * 1024**2 and (expected_size is None or size == expected_size),
                'wrong payload size: ' + path.name)
        data = stream.read(size + 1)
    require(len(data) == size and hashlib.sha256(data).hexdigest() in allowed, 'SHA-256 mismatch: ' + path.name)
    return data


def node_payloads(manifest, directory):
    package = manifest['packages']['node-red']
    require(package['architecture'] == 'armv7l', 'unexpected Node architecture')
    roots = {'node': 'node-v' + package['node_version'] + '-linux-armv7l', 'runtime': 'node-red'}
    entries = {}
    for kind, root in roots.items():
        entry = package[kind]
        name = entry['filename']
        require(entry['root'] == root and re.fullmatch(r'[A-Za-z0-9][A-Za-z0-9_.-]+', name)
                and re.fullmatch(DIGEST, entry['sha256']) and type(entry['size']) is int, 'invalid ' + kind + ' manifest')
        data = read_payload(directory / name, {entry['sha256']}, entry['size'])
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:*') as archive:
            member = archive.getmember(root + ('/bin/node' if kind == 'node' else '/package.json'))
            require(member.isreg(), 'missing regular release entry in ' + name)
            with archive.extractfile(member) as f:
                if kind == 'node':
                    header = f.read(20)
                    require(len(header) == 20 and header[:6] == b'\x7fELF\x01\x01' and header[18:20] == b'\x28\x00',
                            'expected little-endian ARM32 Node ELF: ' + name)
                else:
                    require(member.size <= 1024**2 and json.load(f)['version'] == package['version'],
                            'Node-RED release version mismatch: ' + name)
        key = NODE_DIR + '/' + name
        require(key not in entries, 'duplicate Node archive filename')
        entries[key] = data
    producer_metadata = {'nodered.service', 'runtime-packages.json', 'build-receipt.json', 'vendor-payloads.json'}
    extra = {p.name for p in directory.iterdir() if p.name not in producer_metadata and NODE_DIR + '/' + p.name not in entries}
    require(not extra, 'unlisted Node input(s): ' + ', '.join(sorted(extra)))
    return entries


def compatible_tag(python, abi, platform):
    if platform == 'any':
        return abi == 'none' and python in ('py3', 'py312', 'cp312')
    if platform not in ARM:
        return False
    if abi == 'cp312':
        return python == 'cp312'
    if abi == 'none':
        return python in ('py3', 'py312', 'cp312')
    minor = re.fullmatch(r'cp3([0-9]{1,2})', python)
    return abi == 'abi3' and minor and 2 <= int(minor[1]) <= 12


def wheel_payloads(lock, manifest, directory):
    pending = parse_lock(lock)
    require(not directory.is_symlink() and directory.is_dir(), 'invalid HomeKit wheelhouse')
    approved = {name: row for name, row in manifest['wheels'].items()
                if name.endswith(('-none-any.whl', '_armv7l.whl'))}
    entries = {}
    for file in sorted(directory.iterdir()):
        parts = file.name.removesuffix('.whl').split('-')
        require(file.name.endswith('.whl') and len(parts) in (5, 6), 'unexpected wheelhouse entry: ' + file.name)
        name = canonical(parts[0])
        require(name in pending and parts[1] == pending[name][0], 'unlisted, duplicate or wrong version: ' + file.name)
        row = approved.get(file.name)
        require(row and row.get('sha256') in pending[name][1] and type(row.get('bytes')) is int,
                'wheel filename or digest not in the release manifest: ' + file.name)
        data = read_payload(file, {row['sha256']}, row['bytes'])
        filename_tags = set(itertools.product(*(p.split('.') for p in parts[-3:])))
        with zipfile.ZipFile(io.BytesIO(data)) as wheel:
            metadata = [m for m in wheel.infolist() if re.fullmatch(r'[^/]+\.dist-info/WHEEL', m.filename)]
            require(len(metadata) == 1 and metadata[0].file_size <= 65536, 'invalid WHEEL metadata: ' + file.name)
            expected_info = f'{parts[0]}-{parts[1]}.dist-info/WHEEL'
            require(metadata[0].filename == expected_info, 'wheel filename differs from package metadata: ' + file.name)
            headers = email.message_from_bytes(wheel.read(metadata[0]))
            build_tag = parts[2] if len(parts) == 6 else None
            require(headers.get('Build') == build_tag, 'wheel build tag mismatch: ' + file.name)
            internal = headers.get_all('Tag', [])
            internal_tags = {t for tag in internal for t in itertools.product(*(s.split('.') for s in tag.split('-')))}
        require(internal_tags == filename_tags and any(len(t) == 3 and compatible_tag(*t) for t in filename_tags),
                'wheel is not compatible with ARMv7 CPython 3.12: ' + file.name)
        del pending[name]
        entries[WHEEL_DIR + '/' + file.name] = data
    require(not pending, 'missing HomeKit wheels: ' + ', '.join(sorted(pending)))
    require({WHEEL_DIR + '/' + n for n in approved} == set(entries), 'incomplete ARM wheel release manifest')
    return entries


def verify_source(git, commit, tree):
    rows = subprocess.check_output(git + ['ls-tree', '-rz', commit]).split(b'\0')
    leaves = {item.name: item for item in tree.getmembers() if not item.isdir()}
    for row in filter(None, rows):
        metadata, path = row.split(b'\t', 1)
        mode, kind, oid = metadata.split()
        name = os.fsdecode(path)
        member = leaves.pop(name, None)
        require(kind == b'blob' and member is not None, 'source file absent from Git archive: ' + name)
        if mode == b'120000':
            require(member.issym(), 'Git link changed: ' + name)
            contents = os.fsencode(member.linkname)
            digest = hashlib.sha1(b'blob ' + str(len(contents)).encode() + b'\0' + contents)
        else:
            require(member.isreg() and mode in (b'100644', b'100755') and member.mode == int(mode[-3:], 8),
                    'Git file mode changed: ' + name)
            digest = hashlib.sha1(b'blob ' + str(member.size).encode() + b'\0')
            with tree.extractfile(member) as data:
                while block := data.read(1024 * 1024):
                    digest.update(block)
        require(digest.hexdigest().encode() == oid, 'Git file contents changed: ' + name)
    require(not leaves, 'extra source files in Git archive')


def build(repo, commit, node_dir, wheels, output):
    require(re.fullmatch(r'[0-9a-f]{40}', commit), 'provide the full Git commit SHA')
    require(output.name.endswith('.tar.gz') and not output.is_symlink(), 'expected a .tar.gz output file')
    if output.exists():
        for directory in (node_dir, wheels):
            require(not any(f.is_file() and f.samefile(output) for f in directory.iterdir()),
                    'output would replace a dependency input')
    git = ['git', '-C', str(repo)]
    resolved = subprocess.check_output(git + ['rev-parse', '--verify', commit + '^{commit}'], text=True).strip()
    require(resolved == commit, 'expected a commit object')
    epoch = int(subprocess.check_output(git + ['show', '-s', '--format=%ct', commit]))
    with tempfile.TemporaryDirectory(prefix='.sa02m-pack-', dir=output.parent) as temporary:
        raw, result = (Path(temporary) / name for name in ('tree.tar', 'bundle.tar.gz'))
        subprocess.run(git + ['-c', 'tar.umask=0022', 'archive', '--format=tar', '-o', str(raw), commit], check=True)
        with tarfile.open(raw, 'r:') as tree:
            verify_source(git, commit, tree)
            members = {m.name: m for m in tree.getmembers()}
            source_files = sum(not m.isdir() for m in members.values())
            reserved = ('vendor', NODE_DIR, WHEEL_DIR)
            require(all(n not in members or members[n].isdir() for n in reserved), 'Git vendor path collision')
            require(not any(n.startswith((NODE_DIR + '/', WHEEL_DIR + '/')) for n in members),
                    'Git tree already contains files in a reserved vendor directory')
            with tree.extractfile(MANIFEST) as manifest:
                entries = node_payloads(json.load(manifest), node_dir)
            with tree.extractfile(LOCK) as lock, tree.extractfile(WHEEL_MANIFEST) as manifest:
                entries.update(wheel_payloads(lock.read().decode('utf-8'), json.load(manifest), wheels))
        with tarfile.open(raw, 'a', format=tarfile.PAX_FORMAT) as tree:
            for path in [n for n in reserved if n not in members] + sorted(entries):
                item = tarfile.TarInfo(path)
                item.uid = item.gid = 0
                item.uname = item.gname = 'root'
                item.mtime = epoch
                if path in entries:
                    item.mode = 0o644
                    item.size = len(entries[path])
                    tree.addfile(item, io.BytesIO(entries[path]))
                else:
                    item.type = tarfile.DIRTYPE
                    item.mode = 0o755
                    tree.addfile(item)
        with raw.open('rb') as source, result.open('wb') as target:
            with gzip.GzipFile(filename='', fileobj=target, mode='wb', mtime=epoch, compresslevel=6) as gz:
                shutil.copyfileobj(source, gz, length=1024 * 1024)
            target.flush()
            os.fsync(target.fileno())
        with result.open('rb') as stream:
            sha = hashlib.file_digest(stream, 'sha256').hexdigest()
        inspect_release(result, output_name=output.name)
        os.replace(result, output)
    return {'commit': commit, 'sha256': sha, 'size': output.stat().st_size,
            'git_files': source_files, 'node_archives': 2, 'homekit_wheels': len(entries) - 2}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--repo', type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument('--commit', required=True)
    parser.add_argument('--nodered-dir', type=Path, required=True)
    parser.add_argument('--homekit-dir', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    args = parser.parse_args()
    try:
        print(json.dumps(build(args.repo, args.commit, args.nodered_dir, args.homekit_dir, args.output.absolute()), sort_keys=True))
    except (ValueError, KeyError, TypeError, OSError, subprocess.CalledProcessError, tarfile.TarError, zipfile.BadZipFile) as exc:
        parser.exit(1, 'pack-ethernet-update: ' + str(exc) + '\n')


if __name__ == '__main__':
    main()
