#!/usr/bin/env python3
"""Scrub donor-specific CODESYS files from partition two of a separate factory image."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline_image import PATH_FLAGS, image_root, mount_id, opened, require_mount

CMACT = 'var/lib/CodeMeter/CmAct'
SPOOL = 'var/spool/ctmp'
PLC = 'var/opt/codesys'
PKI = PLC + '/.pki/own'
USER_CFG = 'etc/codesyscontrol/CODESYSControl_User.cfg'
ASSIGNMENTS = {(b'cmpusermgr', b'asymmetricauthkey'): '/key/',
               (b'cmpsecurechannel', b'certificatehash'): '/cert/'}
CMACT_FILE = re.compile(r'[0-9]{7}_[a-fA-F0-9]{40}\.(?:wbc|WibuCmActLic|WibuCmActDyn)')
SPOOL_FILES = {'BuHt.winsecurity', 'FS98miniHead.winsecurity'}
PUBLIC = {
    'usr/lib/CodeMeter/Plugins/CmReady/cmready.wbc': 'codemeter-lite',
    'usr/lib/CodeMeter/Plugins/CmReady/cmready.so': 'codemeter-lite',
    PLC + '/.SoftContainer_CmRuntime.wbb': 'codesyscontrol',
    PLC + '/.UFC_SoftContainer_CmRuntime.WibuCmLif': 'codesyscontrol',
}
POLICY_FILES = {'.ObjectDatabase.csv', '.ObjectDatabase.csv_'}
DEFAULT_POLICY = '07fbeba76b24a003227995deb4f5d8ef7de4e3227b7e54400c0c7f8bce65279d'


def file_info(parent, name, mid, algorithm='sha256'):
    with opened(name, PATH_FLAGS, parent) as fd:
        before = os.fstat(fd)
        require_mount(fd, mid)
        if not stat.S_ISREG(before.st_mode) or before.st_nlink != 1:
            raise ValueError('unexpected file type or hard link in vendor state')
        digest = hashlib.new(algorithm)
        with open(f'/proc/self/fd/{fd}', 'rb') as f:
            for data in iter(lambda: f.read(1 << 20), b''):
                digest.update(data)
        after = os.fstat(fd)
        if (before.st_ctime_ns, before.st_size) != (after.st_ctime_ns, after.st_size):
            raise ValueError('vendor state changed during inspection')
        return after, digest.hexdigest()


def check_no_submounts(mid):
    for line in Path('/proc/self/mountinfo').read_text().splitlines():
        if int(line.split()[1]) == mid:
            raise ValueError('extra mount in the offline root')


class Image:
    def __init__(self, rootfd, mid, stack):
        self.root = rootfd
        self.mid = mid
        self.stack = stack
        self.dirs = {'': rootfd}

    def directory(self, path):
        if path not in self.dirs:
            parent, _, name = path.rpartition('/')
            parentfd = self.directory(parent)
            if parentfd is None:
                return None
            try:
                fd = self.stack.enter_context(opened(name, os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW, parentfd))
            except FileNotFoundError:
                return None
            require_mount(fd, self.mid)
            self.dirs[path] = fd
        return self.dirs[path]

    def lines(self, parent, name):
        with opened(name, PATH_FLAGS, parent) as fd:
            require_mount(fd, self.mid)
            st = os.fstat(fd)
            if not stat.S_ISREG(st.st_mode) or st.st_uid or st.st_mode & 0o022:
                raise ValueError('invalid offline system metadata')
            with open(f'/proc/self/fd/{fd}', encoding='utf-8', errors='surrogateescape') as f:
                yield from f

    def trust_templates(self):
        """Only an installed, unmodified system/vendor certificate can enter a factory trust store."""
        home = PLC + '/.pki'
        stores = {'': {'own', 'trusted', 'quarantine', 'untrusted'}, '/trusted': {'cert', 'crl'},
                  '/quarantine': set(), '/untrusted': set()}
        for subpath, allowed in stores.items():
            parent = self.directory(home + subpath)
            if parent is not None:
                st = os.fstat(parent)
                if st.st_uid or st.st_gid or st.st_mode & 0o022 or set(os.listdir(parent)) - allowed:
                    raise ValueError('unexpected PLC trust or quarantine state')
        templates = {}
        for subpath in ('/trusted/cert', '/trusted/crl'):
            path = home + subpath
            parent = self.directory(path)
            if parent is None:
                continue
            st = os.fstat(parent)
            if st.st_uid or st.st_gid or st.st_mode & 0o022:
                raise ValueError('untrusted PLC certificate directory')
            for name in os.listdir(parent):
                templates[path + '/' + name] = {'codesyscontrol', 'ca-certificates'}
        return templates

    def package_ownership(self, candidates):
        """Consult the image's actual dpkg file lists before any unlink."""
        parent = self.directory('var/lib/dpkg/info')
        if parent is None:
            raise ValueError('missing offline dpkg metadata')
        registered = {}
        templates = {path: {owner} for path, owner in PUBLIC.items()}
        templates.update(self.trust_templates())
        for name in os.listdir(parent):
            if not name.endswith('.list'):
                continue
            package = name[:-5]
            for raw in self.lines(parent, name):
                path = raw.rstrip('\n').removeprefix('/')
                if path in candidates:
                    raise ValueError('refusing to remove a package-owned file')
                if path in templates:
                    if path in registered:
                        raise ValueError('ambiguous vendor template owner')
                    registered[path] = package
        for path, packages in templates.items():
            directory, _, filename = path.rpartition('/')
            leaf = self.directory(directory)
            present = leaf is not None and filename in os.listdir(leaf)
            owner = registered.get(path)
            if not present and owner is None:
                continue
            if not present or not owner or owner.split(':', 1)[0] not in packages:
                raise ValueError('vendor template and package owner disagree')
            st, digest = file_info(leaf, filename, self.mid, 'md5')
            if st.st_uid or st.st_gid or st.st_mode & 0o022:
                raise ValueError('untrusted package file owner or mode')
            trusted = [line.rstrip('\n').split(None, 1) for line in self.lines(parent, owner + '.md5sums')]
            if [s[0] for s in trusted if len(s) == 2 and s[1] == path] != [digest]:
                raise ValueError('vendor template differs from dpkg metadata')
        installed = {package.split(':', 1)[0] for package in registered.values()}
        for path in candidates:
            expected = 'codesyscontrol' if path.startswith(PLC + '/') else 'codemeter-lite'
            if expected not in installed:
                raise ValueError('missing installed vendor package evidence')

    def plan(self):
        candidates = {}
        scopes = (CMACT, SPOOL, PKI, PKI + '/cert', PKI + '/key', PKI + '/key_exportable', PLC)
        cm_identity = None
        for scope in scopes:
            parent = self.directory(scope)
            if parent is None:
                continue
            owner = os.fstat(parent)
            if scope in (CMACT, SPOOL):
                if cm_identity is None:
                    etc = self.directory('etc')
                    if etc is None:
                        raise ValueError('missing vendor account')
                    vals = [v.rstrip('\n').split(':') for v in self.lines(etc, 'passwd') if v.startswith('codemeter-backend-classic:')]
                    if len(vals) != 1 or len(vals[0]) != 7:
                        raise ValueError('missing or ambiguous CodeMeter backend account')
                    cm_identity = (int(vals[0][2]), int(vals[0][3]))
                    if 0 in cm_identity:
                        raise ValueError('unexpected privileged CodeMeter account')
                if (owner.st_uid, owner.st_gid) != cm_identity:
                    raise ValueError('unexpected CodeMeter storage owner')
            elif owner.st_uid or owner.st_gid or owner.st_mode & 0o022:
                raise ValueError('untrusted PLC storage')
            entries = os.listdir(parent)
            if scope == PKI + '/key_exportable' and entries:
                raise ValueError('unexpected contents in the exportable PLC key store')
            if scope == PLC and set(entries) & POLICY_FILES not in (set(), POLICY_FILES):
                raise ValueError('incomplete PLC object permission policy pair')
            for name in entries:
                path = scope + '/' + name
                if scope == PKI:
                    if name not in ('cert', 'key', 'key_exportable'):
                        raise ValueError('unreviewed entry below PLC own PKI')
                    continue
                if scope == PLC:
                    if name in POLICY_FILES:
                        info, content = file_info(parent, name, self.mid)
                        if info.st_uid or info.st_gid or info.st_mode & 0o022 or content != DEFAULT_POLICY:
                            raise ValueError('unreviewed PLC object permission policy')
                        continue
                    if name not in ('.Audit.log', 'codesyscontrol.log'):
                        if re.search(r'(?:UserDatabase|GroupDatabase|ObjectDatabase|\.Audit\.log|codesyscontrol\.log)', name, re.I):
                            raise ValueError('unreviewed PLC access or history data')
                        continue
                elif scope == CMACT:
                    if not (name == 'Catalogue.WibuCmHt' or CMACT_FILE.fullmatch(name)):
                        raise ValueError('unreviewed entry in CodeMeter CmAct')
                elif scope == SPOOL:
                    if name not in SPOOL_FILES:
                        raise ValueError('unreviewed entry in CodeMeter spool')
                else:
                    suffix = 'der' if scope.endswith('/cert') else 'key'
                    if not re.fullmatch(r'[a-fA-F0-9]{40}\.' + suffix, name):
                        raise ValueError('unreviewed file in PLC own PKI')
                info, digest = file_info(parent, name, self.mid)
                if (info.st_uid, info.st_gid) != (owner.st_uid, owner.st_gid) or info.st_mode & 0o022:
                    raise ValueError('unexpected owner or mode of donor state')
                candidates[path] = (parent, info, digest)
        return candidates

    def config_change(self, candidates, captured_names=frozenset()):
        directory, _, name = USER_CFG.rpartition('/')
        parent = self.directory(directory)
        if parent is None or name not in os.listdir(parent):
            return None
        info, digest = file_info(parent, name, self.mid)
        if info.st_uid or info.st_gid or info.st_mode & 0o022 or info.st_size > 1 << 20:
            raise ValueError('untrusted PLC user configuration')
        owned = {}
        for path in candidates:
            for kind in ASSIGNMENTS.values():
                if path.startswith(PKI + kind):
                    owned.setdefault(kind, set()).add(Path(path).stem.lower().encode())
        with opened(name, os.O_RDONLY | os.O_NOFOLLOW, parent) as fd:
            with os.fdopen(fd, 'rb', closefd=False) as f:
                old = f.read()
        if hashlib.sha256(old).hexdigest() != digest:
            raise ValueError('PLC user configuration changed during inspection')
        section = b''
        seen = set()
        kept = []
        for line in old.splitlines(keepends=True):
            stripped = line.strip()
            header = re.fullmatch(rb'\[([^]\r\n]+)\]\s*(?:[;#].*)?', stripped)
            if header:
                section = header[1].strip().lower()
            elif stripped.startswith(b'['):
                raise ValueError('ambiguous PLC configuration section')
            elif b'=' in stripped and not stripped.startswith((b';', b'#')):
                key, value = stripped.split(b'=', 1)
                field = (section, key.strip().lower())
                if field in ASSIGNMENTS:
                    if field in seen or value.strip().lower() not in owned.get(ASSIGNMENTS[field], set()):
                        raise ValueError('unverified PLC key or certificate assignment')
                    seen.add(field)
                    continue
            kept.append(line)
        clean = b''.join(kept)
        for values in owned.values():
            if any(value in clean.lower() for value in values):
                raise ValueError('obsolete PLC identity in an unreviewed configuration field')
        if captured_names:
            for run in re.finditer(rb'[0-9a-f]{40,}', clean.lower()):
                token = run[0]
                for start in range(len(token) - 39):
                    if hashlib.sha256(token[start:start + 40]).hexdigest() in captured_names:
                        raise ValueError('recorded donor identity in the PLC configuration')
        return (parent, info, digest, clean) if seen else None

    def reset_assignments(self, change):
        parent, planned, original, clean = change
        name = USER_CFG.rsplit('/', 1)[1]
        latest, digest = file_info(parent, name, self.mid)
        if digest != original or latest.st_ctime_ns != planned.st_ctime_ns or not os.path.samestat(planned, latest):
            raise ValueError('PLC user configuration changed before replacement')
        with opened(name, os.O_RDONLY | os.O_NOFOLLOW, parent) as source:
            output, staged = tempfile.mkstemp(prefix='.sa02m-factory-config-', dir=f'/proc/self/fd/{parent}')
            try:
                with os.fdopen(output, 'wb') as f:
                    f.write(clean)
                    f.flush()
                    os.fchown(f.fileno(), latest.st_uid, latest.st_gid)
                    os.fchmod(f.fileno(), stat.S_IMODE(latest.st_mode))
                    for key in os.listxattr(source):
                        os.setxattr(f.fileno(), key, os.getxattr(source, key))
                    os.fsync(f.fileno())
                os.replace(Path(staged).name, name, src_dir_fd=parent, dst_dir_fd=parent)
                os.fsync(parent)
            finally:
                try:
                    os.unlink(Path(staged).name, dir_fd=parent)
                except FileNotFoundError:
                    pass

    def reject_stray_copies(self, candidates, fingerprints):
        sizes = {size for size, _ in fingerprints}
        def fail(exc):
            raise exc
        for directory, _, files, parent in os.fwalk('.', dir_fd=self.root, onerror=fail, follow_symlinks=False):
            require_mount(parent, self.mid)
            for name in files:
                relative = (Path(directory) / name).as_posix()
                if relative in candidates or relative in PUBLIC:
                    continue
                if name.casefold().endswith(('.wbc', '.wbb', '.wibucmactlic', '.wibucmactdyn', '.wibucmht', '.wibucmlif')) or name in SPOOL_FILES:
                    raise ValueError('CodeMeter state copy outside its reviewed location')
                st = os.stat(name, dir_fd=parent, follow_symlinks=False)
                if stat.S_ISREG(st.st_mode) and st.st_size in sizes:
                    with opened(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, parent) as fd:
                        require_mount(fd, self.mid)
                        with os.fdopen(fd, 'rb', closefd=False) as f:
                            digest = hashlib.file_digest(f, 'sha256').hexdigest()
                        if (st.st_size, digest) in fingerprints:
                            raise ValueError('duplicate donor contents outside reviewed locations')


def plan_fingerprints(candidates):
    return {(item.st_size, digest) for _, item, digest in candidates.values() if item.st_size}


def key_name_fingerprints(candidates):
    return {hashlib.sha256(Path(path).stem.lower().encode('ascii')).hexdigest() for path in candidates
            if path.startswith((PKI + '/key/', PKI + '/cert/'))}


def source_fingerprints(path, target, current, current_names, apply):
    """Keep earlier donor fingerprints through partial removal and on copied final media."""
    if not path.is_absolute() or '..' in path.parts:
        raise ValueError('absolute external fingerprint path required')
    with contextlib.ExitStack() as stack:
        parent = stack.enter_context(opened('/', os.O_RDONLY | os.O_DIRECTORY))
        for part in path.parent.parts[1:]:
            parent = stack.enter_context(opened(part, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, parent))
        st = os.fstat(parent)
        if st.st_dev == os.fstat(target).st_dev or st.st_uid or stat.S_IMODE(st.st_mode) != 0o700:
            raise ValueError('fingerprints require a private root-owned directory outside the image')
        if apply:
            # Publish atomically, without replacing an earlier capture on retries.
            with tempfile.NamedTemporaryFile(dir=f'/proc/self/fd/{parent}', mode='w', encoding='ascii') as tmp:
                json.dump({'format': 2, 'files': sorted(current), 'plc_names': sorted(current_names)}, tmp)
                tmp.flush()
                os.fsync(tmp.fileno())
                try:
                    os.link(tmp.name, path.name, dst_dir_fd=parent)
                    os.fsync(parent)
                except FileExistsError:
                    pass
        with opened(path.name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, parent) as fd:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid or stat.S_IMODE(st.st_mode) != 0o600
                    or st.st_nlink != 1 or st.st_size > 1 << 20):
                raise ValueError('untrusted external fingerprint file')
            with os.fdopen(fd, closefd=False) as f:
                record = json.load(f)
        if not isinstance(record, dict) or set(record) != {'format', 'files', 'plc_names'} or type(record['format']) is not int or record['format'] != 2:
            raise ValueError('invalid external fingerprint record')
        rows = record['files']
        if not isinstance(rows, list) or not all(isinstance(r, list) and len(r) == 2
                and type(r[0]) is int and r[0] > 0 and isinstance(r[1], str)
                and re.fullmatch(r'[a-f0-9]{64}', r[1]) for r in rows):
            raise ValueError('invalid external fingerprint data')
        known = {tuple(r) for r in rows}
        names = record['plc_names']
        if not isinstance(names, list) or not all(isinstance(name, str) and re.fullmatch(r'[a-f0-9]{64}', name) for name in names):
            raise ValueError('invalid external PLC identity fingerprints')
        known_names = set(names)
        if not current <= known or not current_names <= known_names:
            raise ValueError('donor fingerprints differ from original capture')
        return known, known_names


def sanitize(root, device, image, apply, fingerprints):
    with image_root(root, device, image) as (fd, mid), contextlib.ExitStack() as stack:
        dev = os.fstat(fd).st_dev
        part = Path('/sys/dev/block', f'{os.major(dev)}:{os.minor(dev)}', 'partition')
        if part.read_text().strip() != '2':
            raise ValueError('vendor-state sanitation requires factory image partition two')
        check_no_submounts(mid)
        target = Image(fd, mid, stack)
        plan = target.plan()
        target.package_ownership(plan)
        config = target.config_change(plan)
        current = plan_fingerprints(plan)
        skip_paths = set(plan)
        if config:
            _, prior, digest, _ = config
            current.add((prior.st_size, digest))
            skip_paths.add(USER_CFG)
        names = key_name_fingerprints(plan)
        known, captured_names = source_fingerprints(fingerprints, fd, current, names, apply)
        if captured_names != names:
            target.config_change(plan, captured_names)
        target.reject_stray_copies(skip_paths, known)
        if (plan or config) and not apply:
            raise ValueError('donor CodeMeter or PLC state remains')
        check_no_submounts(mid)
        # Reset references first. A retry may find a clean config with pending private files.
        if config:
            target.reset_assignments(config)
        for path, (parent, before, digest) in plan.items():
            name = path.rsplit('/', 1)[1]
            after, now = file_info(parent, name, mid)
            if not os.path.samestat(before, after) or before.st_ctime_ns != after.st_ctime_ns or now != digest:
                raise ValueError('donor vendor state changed before removal')
            os.unlink(name, dir_fd=parent)
        return len(plan)


def main():
    args = argparse.ArgumentParser(description=__doc__)
    for key in ('root', 'device', 'image', 'fingerprints'):
        args.add_argument('--' + key, type=Path, required=True)
    mode = args.add_mutually_exclusive_group(required=True)
    mode.add_argument('--apply', action='store_true')
    mode.add_argument('--check', action='store_true')
    options = args.parse_args()
    try:
        count = sanitize(options.root, options.device, options.image, options.apply, options.fingerprints)
    except (OSError, ValueError) as exc:
        # An error can contain a private container identifier or key fingerprint.
        message = str(exc) if isinstance(exc, ValueError) else type(exc).__name__
        print('offline CodeMeter / PLC sanitation failed:', message, file=sys.stderr)
        return 1
    print(f'factory vendor state verified; removed {count} files')
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
