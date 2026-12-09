#!/usr/bin/env python3
# comment-mutation-proof-exempt: builds real Git tarballs and twelve hashed offline fixtures; verifies bytes, modes, wheel tags and failure atomicity without a source-text assertion.
"""Offline end-to-end tests for the full Ethernet packager."""
import hashlib
import gzip
import importlib.util
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import unittest
import zipfile

SCRIPT = Path(__file__).resolve().parents[1] / 'pack-ethernet-update.py'
spec = importlib.util.spec_from_file_location('ethernet_packager', SCRIPT)
packer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packer)


def sha(data):
    return hashlib.sha256(data).hexdigest()


class FullArchive(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.repo, self.nodes, self.wheels = (root / key for key in ('source', 'node-output', 'arm-wheels'))
        for directory in (self.repo, self.nodes, self.wheels):
            directory.mkdir()
        self.output = root / 'full.tar.gz'
        self.git('init', '-q')
        self.git('config', 'user.name', 'fixture')
        self.git('config', 'user.email', 'fixture@example.invalid')
        (self.repo / 'install.sh').write_bytes(b'#!/bin/sh\n')
        (self.repo / 'install.sh').chmod(0o755)
        (self.repo / 'current').symlink_to('install.sh')
        elf = bytearray(20); elf[:6] = b'\x7fELF\x01\x01'; elf[18:20] = (40).to_bytes(2, 'little')
        node = self.make_node('node-v22.23.5-linux-armv7l', '/bin/node', bytes(elf))
        runtime = self.make_node('node-red', '/package.json', b'{"version":"4.1.13"}')
        self.manifest = {'packages': {'node-red': {'architecture': 'armv7l', 'version': '4.1.13',
                              'node_version': '22.23.5', 'node': node, 'runtime': runtime}}}
        self.pins = []
        for i in range(10):
            tags = 'cp311-abi3-manylinux_2_31_armv7l' if i == 0 else 'py2.py3-none-any'
            name = 'example' + str(i)
            wheel = self.make_wheel(name, tags)
            line = name + '==1.0 \\\n    --hash=sha256:' + sha(wheel.read_bytes())
            self.pins.append(line)
        self.revision = self.commit_inputs()

    def git(self, *args):
        return subprocess.check_output(['git', '-C', str(self.repo), *args], text=True).strip()

    def commit_inputs(self):
        wheels = {p.name: {'sha256': sha(p.read_bytes()), 'bytes': p.stat().st_size} for p in self.wheels.glob('*.whl')}
        for dest, data in ((packer.MANIFEST, json.dumps(self.manifest)), (packer.LOCK, '\n'.join(self.pins)),
                           (packer.WHEEL_MANIFEST, json.dumps({'wheels': wheels}))):
            p = self.repo / dest
            p.parent.mkdir(parents=True, exist_ok=True)
            p.write_text(data)
        self.git('add', '.')
        self.git('commit', '-qm', 'fixture')
        return self.git('rev-parse', 'HEAD')

    def make_node(self, root, member, data):
        path = self.nodes / (root + '.tar.gz')
        with tarfile.open(path, 'w:gz') as archive:
            info = tarfile.TarInfo(root + member); info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
        return {'filename': path.name, 'root': root, 'size': path.stat().st_size, 'sha256': sha(path.read_bytes())}

    def make_wheel(self, name, tags, inner=None):
        p = self.wheels / f'{name}-1.0-{tags}.whl'
        with zipfile.ZipFile(p, 'w') as z:
            z.writestr(f'{name}-1.0.dist-info/WHEEL', 'Wheel-Version: 1.0\nTag: ' + (inner or tags) + '\n')
        return p

    def build(self):
        return packer.build(self.repo, self.revision, self.nodes, self.wheels, self.output)

    def test_complete_git_snapshot_original_modes_and_reproducible_bytes(self):
        (self.repo / 'install.sh').write_text('dirty checkout')
        (self.repo / 'untracked-secret').write_text('omitted')
        (self.nodes / 'build-receipt.json').write_text('producer-only')
        first = self.build()
        original = self.output.read_bytes()
        for f in list(self.wheels.iterdir()) + list(self.nodes.iterdir()):
            os.utime(f, (100, 100))
            f.chmod(0o600)
        self.assertEqual(self.build(), first)
        self.assertEqual(self.output.read_bytes(), original)
        self.assertEqual(first['homekit_wheels'], 10)
        self.assertEqual(first['node_archives'], 2)
        with tarfile.open(self.output) as t:
            tracked = self.git('ls-tree', '-r', '--name-only', self.revision).splitlines()
            expected = set(tracked) | {packer.WHEEL_DIR + '/' + p.name for p in self.wheels.iterdir()}
            expected |= {packer.NODE_DIR + '/' + self.manifest['packages']['node-red'][k]['filename'] for k in ('node','runtime')}
            self.assertEqual({m.name for m in t if not m.isdir()}, expected)
            self.assertEqual(t.extractfile('install.sh').read(), b'#!/bin/sh\n')
            self.assertEqual(t.getmember('install.sh').mode, 0o755)
            self.assertEqual(t.getmember('current').linkname, 'install.sh')
            self.assertTrue(t.getmember('current').issym())
            for name in expected - set(tracked):
                self.assertEqual(t.getmember(name).mode, 0o644)
                self.assertEqual(t.getmember(name).mtime, t.getmember('install.sh').mtime)
        self.assertEqual(subprocess.check_output(['git','get-tar-commit-id'],input=gzip.decompress(original)).decode().strip(), self.revision)

    def test_nested_activation_ticket_rejects_actual_finished_archive_atomically(self):
        self.build()
        previous = self.output.read_bytes()
        token = '-'.join(f'A{i:04d}' for i in range(5))
        with zipfile.ZipFile(self.repo / 'manual.docx', 'w', zipfile.ZIP_DEFLATED) as z:
            z.writestr('word/document.xml', token.encode('utf-16be'))
        self.revision = self.commit_inputs()
        with self.assertRaisesRegex(ValueError, 'activation-ticket candidates') as error:
            self.build()
        self.assertNotIn(token, str(error.exception))
        self.assertEqual(previous, self.output.read_bytes())

    def test_image_release_checks_reference_and_preserves_existing_current(self):
        import lzma
        token = '-'.join(f'R{i:04d}' for i in range(5))
        root = self.output.parent
        dest = root / 'published'
        dest.mkdir()
        current = dest / 'current.img.xz'
        current.write_bytes(b'previous release')
        image = root / 'candidate.img.xz'
        image.write_bytes(lzma.compress(b'_' * (1024*1024 - 11) + token.lower().encode() + b'_'))
        refs = root / 'digest.private'
        refs.write_text(sha(token.encode()) + '\n')
        refs.chmod(0o600)
        tool = SCRIPT.parents[1] / 'tools/imaging/publish-image.sh'
        result = subprocess.run(['bash', str(tool), '--image', str(image), '--dest', str(dest)],
                                capture_output=True, env={**os.environ, 'SA02M_RELEASE_TICKET_FINGERPRINTS': str(refs)})
        self.assertNotEqual(result.returncode, 0)
        self.assertIn(b'matches=1', result.stderr)
        self.assertNotIn(token.lower().encode(), result.stderr.lower())
        self.assertEqual(current.read_bytes(), b'previous release')
        self.assertFalse(Path(str(image) + '.sha256').exists())

        absent = root / 'not-published'
        retry = subprocess.run(['bash', str(tool), '--image', str(image), '--dest', str(absent)],
                               capture_output=True, env={**os.environ, 'SA02M_RELEASE_TICKET_FINGERPRINTS': str(refs)})
        self.assertNotEqual(retry.returncode, 0)
        self.assertFalse(absent.exists())

    def test_portable_image_publisher_needs_no_external_fingerprints(self):
        import lzma
        source = SCRIPT.parents[1] / 'tools/imaging'
        root = self.output.parent
        portable = root / 'stand'
        portable.mkdir()
        for name in ('publish-image.sh', 'release_ticket_scan.py'):
            shutil.copy2(source / name, portable / name)
        image = root / 'candidate.img.xz'
        image.write_bytes(lzma.compress(b'clean disk contents'))
        dest = root / 'published'
        env = dict(os.environ)
        env.pop('SA02M_RELEASE_TICKET_FINGERPRINTS', None)
        subprocess.run(['bash', str(portable/'publish-image.sh'), '--image', str(image), '--dest', str(dest)],
                       env=env, check=True, capture_output=True)
        self.assertEqual((dest/'current.img.xz').read_bytes(), image.read_bytes())
        self.assertEqual((dest/'current.img.xz.sha256').read_text().split()[0], sha(image.read_bytes()))

    def test_missing_wheel_extra_file_and_damage_leave_previous_output_intact(self):
        self.build()
        original = self.output.read_bytes()
        wheel = next(self.wheels.iterdir()); raw = wheel.read_bytes()
        wheel.unlink()
        with self.assertRaisesRegex(ValueError, 'missing HomeKit'): self.build()
        wheel.write_bytes(raw)
        (self.nodes / 'private.env').write_text('unrequested')
        with self.assertRaisesRegex(ValueError, 'unlisted Node'): self.build()
        (self.nodes / 'private.env').unlink()
        (self.wheels / 'note.txt').touch()
        with self.assertRaisesRegex(ValueError, 'unexpected wheelhouse'): self.build()
        (self.wheels / 'note.txt').unlink()
        wheel.write_bytes(raw + b'corrupt')
        with self.assertRaisesRegex(ValueError, 'SHA-256|size'): self.build()
        self.assertEqual(self.output.read_bytes(), original)

    def test_renamed_hash_allowed_x86_wheel_is_rejected_by_internal_tags(self):
        f = next(self.wheels.glob('example0-*.whl'))
        tags = 'cp311-abi3-manylinux_2_31_armv7l'
        f.unlink()
        f = self.make_wheel('example0', tags, 'cp311-abi3-manylinux_2_28_x86_64')
        self.pins[0] += ' --hash=sha256:' + sha(f.read_bytes())
        self.revision = self.commit_inputs()
        with self.assertRaisesRegex(ValueError, 'ARMv7 CPython'): self.build()

    def test_equivalent_compressed_tag_order_must_keep_the_original_release_filename(self):
        f = next(self.wheels.glob('example0-*.whl'))
        f.unlink()
        name = 'cp312-cp312-manylinux2014_armv7l.manylinux_2_17_armv7l'
        file = self.make_wheel('example0', name)
        self.pins[0] = 'example0==1.0 --hash=sha256:' + sha(file.read_bytes())
        self.revision = self.commit_inputs()
        self.build()
        original = self.output.read_bytes()
        file.rename(file.with_name(file.name.replace('manylinux2014_armv7l.manylinux_2_17_armv7l',
                                                    'manylinux_2_17_armv7l.manylinux2014_armv7l')))
        with self.assertRaisesRegex(ValueError, 'release manifest'): self.build()
        self.assertEqual(self.output.read_bytes(), original)

    def test_wrong_node_machine_fails_even_when_artifact_hash_matches(self):
        root = self.manifest['packages']['node-red']['node']['root']
        elf = bytearray(20); elf[:6] = b'\x7fELF\x02\x01'; elf[18:20] = (183).to_bytes(2, 'little')
        self.manifest['packages']['node-red']['node'] = self.make_node(root, '/bin/node', bytes(elf))
        self.revision = self.commit_inputs()
        with self.assertRaisesRegex(ValueError, 'ARM32'): self.build()

    def test_duplicate_wheel_symlink_and_tracked_collision(self):
        f = next(self.wheels.glob('example1-*.whl'))
        duplicate = self.wheels / f.name.replace('-py2.', '-1-py2.')
        shutil.copyfile(f, duplicate)
        with self.assertRaisesRegex(ValueError, 'duplicate|release manifest'): self.build()
        duplicate.unlink()
        outside = self.wheels.parent / f.name
        f.rename(outside); f.symlink_to(outside)
        with self.assertRaisesRegex(ValueError, 'regular file'): self.build()
        f.unlink(); outside.rename(f)
        reserved = self.repo / packer.NODE_DIR
        reserved.mkdir(parents=True); (reserved/'foreign').touch()
        self.revision = self.commit_inputs()
        with self.assertRaisesRegex(ValueError, 'reserved vendor'): self.build()

    def test_local_git_export_attributes_cannot_drop_committed_sources(self):
        (self.repo / '.git/info/attributes').write_text('install.sh export-ignore\n')
        with self.assertRaisesRegex(ValueError, 'absent from Git archive'):
            self.build()
        self.assertFalse(self.output.exists())

    def test_output_cannot_replace_an_input(self):
        self.output = self.nodes / self.manifest['packages']['node-red']['runtime']['filename']
        before = self.output.read_bytes()
        with self.assertRaisesRegex(ValueError, 'replace a dependency input'): self.build()
        self.assertEqual(self.output.read_bytes(), before)

    def test_requires_immutable_commit(self):
        self.revision = 'HEAD'
        with self.assertRaisesRegex(ValueError, 'full Git commit'): self.build()


if __name__ == '__main__':
    unittest.main()
