"""Retire authenticated PyCA 50.0.2 releases after the new selection survives a boot."""
import hashlib
import json
import os
import re
from pathlib import Path
import shutil
import sys

from files import ACTIVE, HEX, STATE, directory, optional, sync, write_json


WHEELS = Path('/opt/sa02m-python-manager/wheelhouse')
BASE = Path('/opt/sa02m-python-runtimes')
OLD_WHEELSET = '81dbdcd6cefc7c730b75bd7a2f86bf6e9b2d37354f93d02d80bd891221ebccb4'
# Catalogue.identity for Git d96fa66, 1481e90 and 90f7519.
OLD_MANIFESTS = {
    '68fe41475bf715678f0f4def1fd5dd9687456e83457def55920856a46f53e939',
    '2ee915aa632281b0b9a255c087d8a749a7b332cc64fe29ff6870924dcd87bf75',
    '82519ebf472f9bed82963e18543bdeec75bb066ed370af20110c8a06981bfdb6',
}
OLD_ELF = '3547bf7902477933b7355dff3c88bddb46078624dca717921d48ffd4876d8d65'
PENDING = STATE / 'retire-pyca50.json'
sys.path.append(str(WHEELS.parent))


def check(condition):
    if not condition:
        raise ValueError('previous_python_release_unverified')


def verify_wheelset(folder):
    from integrity import sha, trusted
    rows = sorted((path.name, sha(trusted(path))) for path in folder.iterdir())
    encoded = json.dumps(rows, separators=(',', ':')).encode()
    check(hashlib.sha256(encoded).hexdigest() == OLD_WHEELSET)


def verify_release(folder, manifest, release_id, manager):
    from integrity import read_json, sha, tree_digest, trusted
    check({p.name for p in folder.iterdir()} == set(manager.cat.manifest['groups']) | {'native-guard.json', 'receipt.json'})
    receipt = read_json(folder / 'receipt.json')
    check(receipt['release_id'] == release_id and receipt['manifest_sha256'] == manifest and
          sha(trusted(folder / 'native-guard.json')) == receipt['guard_sha256'])
    for group, config in manager.cat.manifest['groups'].items():
        prefix = trusted(folder / group, directory=True)
        site, links, _ = manager.layout(prefix, config)
        check(tree_digest(prefix, links) == receipt['inventories'][group]['tree_sha256'])
        if group == 'opcua':
            check(sha(trusted(site / config['native']['members']['cryptography']['path'])) == OLD_ELF)


def mounts(data):
    def path(value):
        raw = re.sub(rb'\\(040|011|012|134)', lambda m:bytes([int(m[1], 8)]), value)
        return Path(os.fsdecode(raw))
    for row in data.splitlines():
        _, _, device, root, point, *_ = row.split()
        yield device, path(root), path(point)


def mounted_alias(folder, device, root, reference, rows):
    for dev, mount_root, point in rows:
        if point.is_relative_to(folder):
            return True
        if dev != device:
            continue
        if mount_root.is_relative_to(root):
            return True
        # A bind of a parent at a second name also exposes this release.
        if root.is_relative_to(mount_root) and mount_root.is_relative_to(reference[1]):
            if point != reference[2] / mount_root.relative_to(reference[1]):
                return True
    return False


def unused(folder):
    device = f'{os.major(folder.stat().st_dev)}:{os.minor(folder.stat().st_dev)}'.encode()
    own_mounts = list(mounts(Path('/proc/self/mountinfo').read_bytes()))
    covering = [m for m in own_mounts if m[0] == device and folder.is_relative_to(m[2])]
    check(covering)
    reference = max(covering, key=lambda m:len(m[2].parts))
    fs_root = reference[1] / folder.relative_to(reference[2])
    checked_namespaces = set()
    prefix = os.fsencode(str(folder) + '/')
    for proc in Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            ns = (proc / 'ns/mnt').stat().st_ino
            if ns not in checked_namespaces:
                if mounted_alias(folder, device, fs_root, reference, mounts((proc / 'mountinfo').read_bytes())):
                    return False
                checked_namespaces.add(ns)
            if prefix in (proc / 'cmdline').read_bytes() or prefix in (proc / 'maps').read_bytes():
                return False
            for link in [proc / 'cwd', *(proc / 'fd').iterdir()]:
                try:
                    if os.fsencode(os.readlink(link) + '/').startswith(prefix):
                        return False
                except (FileNotFoundError, ProcessLookupError):
                    continue
        except (FileNotFoundError, ProcessLookupError):
            continue
    return True


def retire(previous_epoch, status, boot):
    pending = optional(PENDING)
    if pending is None and not (previous_epoch and previous_epoch.get('phase') == 'owned'
                            and previous_epoch.get('source') == status['source'] and previous_epoch.get('boot_id') != boot):
        return
    indices = {m: BASE / ('prepared-' + m + '.json') for m in OLD_MANIFESTS}
    wheelset = WHEELS / OLD_WHEELSET
    if pending is None and not os.path.lexists(wheelset) and not any(os.path.lexists(p) for p in indices.values()):
        return

    from runtime import Catalogue, Manager
    from integrity import trusted
    manager = Manager(Catalogue(WHEELS.parent))
    selected = optional(ACTIVE)
    check(status['phase'] == 'complete' and status['boot_id'] == boot and selected == status['runtime']
          and selected['manifest_sha256'] == manager.cat.identity and manager.cat.identity not in OLD_MANIFESTS
          and manager.cat.manifest['wheelset'] != OLD_WHEELSET and not os.path.lexists(STATE / 'transaction.json')
          and not os.path.lexists(STATE / 'delivery-pending'))
    if pending is None:
        pending = {'schema': 1, 'releases': {}, 'wheelset': os.path.lexists(wheelset)}
        for manifest, index in sorted(indices.items()):
            row = optional(index)
            if row is not None:
                check(set(row) == {'release_id'} and HEX.fullmatch(row['release_id']) and row['release_id'] != selected['release_id'])
                folder = BASE / 'releases' / row['release_id']
                trusted(folder, directory=True)
                check(not os.path.lexists(folder.with_name('.retired-pyca50-' + folder.name)))
                pending['releases'][manifest] = row['release_id']
        if pending['wheelset']:
            check(not os.path.lexists(wheelset.with_name('.retired-pyca50-' + wheelset.name)))
        write_json(PENDING, pending)
    check(set(pending) == {'schema', 'releases', 'wheelset'} and pending['schema'] == 1
          and type(pending['wheelset']) is bool and isinstance(pending['releases'], dict)
          and set(pending['releases']) <= OLD_MANIFESTS)
    folders = []
    for manifest, rid in pending['releases'].items():
        check(isinstance(rid, str) and HEX.fullmatch(rid) and rid != selected['release_id'])
        i = indices[manifest]
        index = optional(i)
        check(index is None or index == {'release_id': rid})
        folders.append((BASE / 'releases' / rid, i, manifest))
    if pending['wheelset']:
        folders.append((wheelset, None, None))
    for folder, index, manifest in folders:
        saved = folder.with_name('.retired-pyca50-' + folder.name)
        directory(folder.parent)
        if os.path.lexists(folder):
            check(not os.path.lexists(saved))
            trusted(folder, directory=True)
            if manifest is None:
                verify_wheelset(folder)
            else:
                verify_release(folder, manifest, folder.name, manager)
            if not unused(folder):
                raise BlockingIOError('runtime_busy')
            folder.rename(saved)
            sync(folder.parent)
        if os.path.lexists(saved):
            trusted(saved, directory=True)
            if not unused(saved):
                raise BlockingIOError('runtime_busy')
            shutil.rmtree(saved)
            sync(saved.parent)
        if index is not None:
            index.unlink(missing_ok=True)
            sync(index.parent)
    PENDING.unlink()
    sync(PENDING.parent)
