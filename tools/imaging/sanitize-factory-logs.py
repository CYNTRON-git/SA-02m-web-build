#!/usr/bin/env python3
"""Retire node-specific system logs on the selected offline ext4 factory copy."""
import argparse
import contextlib
import os
from pathlib import Path
import re
import stat
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from offline_image import image_root, opened, require_mount


MACHINE = re.compile(r'[0-9a-f]{32}(?:\.[a-zA-Z0-9_-]+)?')
JOURNAL = re.compile(r'(?:system|user-[0-9]+)(?:@[0-9a-f-]+)?\.journal~?|fss')
# Historical records can contain systemd IDs, physical addresses and accounts.
LOG = re.compile(r'(?:[A-Za-z0-9_-]+\.log|syslog|auth\.log|dmesg|btmp|wtmp|lastlog|faillog|mail\.err)'
                 r'(?P<rotation>(?:\.\d+|-[0-9]{8})(?:\.(?:gz|bz2|xz|zst))?)?')
DIR = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC
ITEM = os.O_PATH | os.O_NOFOLLOW | os.O_CLOEXEC


def stamp(st):
    return st.st_dev, st.st_ino, st.st_mode, st.st_nlink, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def inspect(parent, name, mid, directory=False):
    with opened(name, DIR if directory else ITEM, parent) as fd:
        require_mount(fd, mid)
        st = os.fstat(fd)
        if not directory and (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1):
            raise ValueError('unsafe file type or hard link in factory log scope')
        return st


def unchanged(parent, name, mid, before):
    now = inspect(parent, name, mid)
    if stamp(now) != stamp(before):
        raise ValueError('offline log changed during inspection')


def journal_plan(parent, mid):
    folders = []
    with opened('journal', DIR, parent) as journal:
        require_mount(journal, mid)
        for machine in sorted(os.listdir(journal)):
            if not MACHINE.fullmatch(machine):
                raise ValueError('unrecognised journal directory')
            with opened(machine, DIR, journal) as folder:
                require_mount(folder, mid)
                files = []
                for name in sorted(os.listdir(folder)):
                    if not JOURNAL.fullmatch(name):
                        raise ValueError('unrecognised object inside machine journal')
                    files.append((name, inspect(folder, name, mid)))
                folders.append((machine, os.fstat(folder), files))
        return os.fstat(journal), folders


def empty_journal(parent, mid, before, folders):
    # Replace the directory inode as well. ext4 can retain a removed
    # machine-id basename in the slack of a still-allocated directory.
    with opened('journal', DIR, parent) as source:
        require_mount(source, mid)
        if stamp(os.fstat(source)) != stamp(before) or set(os.listdir(source)) != {r[0] for r in folders}:
            raise ValueError('journal directory changed')
        for name, old, entries in folders:
            with opened(name, DIR, source) as folder:
                require_mount(folder, mid)
                if stamp(os.fstat(folder)) != stamp(old) or set(os.listdir(folder)) != {r[0] for r in entries}:
                    raise ValueError('machine journal changed')
                for file, attr in entries:
                    unchanged(folder, file, mid, attr)
                    os.unlink(file, dir_fd=folder)
            os.rmdir(name, dir_fd=source)
        metadata = [(k, os.getxattr(source, k)) for k in os.listxattr(source)]
        tmp = Path(tempfile.mkdtemp(prefix='.sa02m-factory-journal-', dir=f'/proc/self/fd/{parent}')).name
        try:
            with opened(tmp, DIR, parent) as fresh:
                require_mount(fresh, mid)
                os.fchown(fresh, before.st_uid, before.st_gid)
                for k in os.listxattr(fresh):
                    if k not in dict(metadata):
                        os.removexattr(fresh, k)
                for k, value in metadata:
                    os.setxattr(fresh, k, value)
                os.fchmod(fresh, stat.S_IMODE(before.st_mode))
                os.fsync(fresh)
            os.replace(tmp, 'journal', src_dir_fd=parent, dst_dir_fd=parent)
        finally:
            try:
                os.rmdir(tmp, dir_fd=parent)
            except FileNotFoundError:
                pass
        os.fsync(parent)


MPLC_DUMP = re.compile(r'report-[0-9]{4}_[0-9]{2}_[0-9]{2}T[0-9]{2}_[0-9]{2}_[0-9]{2}Z\.zip')


def mplc_dumps(folder, mid, stack, actions, depth=0):
    if depth > 8:
        raise ValueError('unexpected MPLC diagnostic archive depth')
    for name in sorted(os.listdir(folder)):
        if MPLC_DUMP.fullmatch(name):
            actions.append(('remove', folder, name, inspect(folder, name, mid), None))
            continue
        mode = os.stat(name, dir_fd=folder, follow_symlinks=False).st_mode
        if stat.S_ISLNK(mode):
            raise ValueError('unexpected link inside diagnostic archives')
        if stat.S_ISDIR(mode):
            sub = stack.enter_context(opened(name, DIR, folder))
            require_mount(sub, mid)
            mplc_dumps(sub, mid, stack, actions, depth + 1)


def mplc_history(parent, mid, stack, actions):
    logs = stack.enter_context(opened('mplc4', DIR, parent))
    require_mount(logs, mid)
    for group in sorted(os.listdir(logs)):
        instance = re.fullmatch(r'[0-9]{1,8}', group)
        if not instance and group not in ('monitor', 'nginx', 'dumps'):
            continue
        folder = stack.enter_context(opened(group, DIR, logs))
        require_mount(folder, mid)
        if group == 'dumps':
            mplc_dumps(folder, mid, stack, actions)
            continue
        for name in sorted(os.listdir(folder)):
            match = LOG.fullmatch(name)
            if instance and re.fullmatch(r'[0-9]{4}_[0-9]{2}_[0-9]{2}(?:_old)?\.txt', name):
                op = 'remove'
            elif group in ('monitor', 'nginx') and match:
                op = 'remove' if match['rotation'] else 'clear'
            else:
                continue
            info = inspect(folder, name, mid)
            if op == 'remove' or info.st_size:
                actions.append((op, folder, name, info, None))


def sanitize(rootfd, mid, apply):
    # Open each parent component without following symlinks, including bind
    # mounts. The sole supported Armbian link points inside the same image.
    actions = []
    with contextlib.ExitStack() as stack:
        var = stack.enter_context(opened('var', DIR, rootfd))
        require_mount(var, mid)
        homes = {}
        link = False
        for home in ('log.hdd', 'log'):
            try:
                fd = stack.enter_context(opened(home, DIR, var))
            except FileNotFoundError:
                continue
            require_mount(fd, mid)
            homes[home] = fd
            for name in sorted(os.listdir(fd)):
                if name.startswith('.sa02m-factory-journal-'):
                    raise ValueError('incomplete prior offline journal preparation')
                if name == 'mplc4':
                    mplc_history(fd, mid, stack, actions)
                    continue
                if name == 'journal':
                    info = os.stat(name, dir_fd=fd, follow_symlinks=False)
                    if stat.S_ISLNK(info.st_mode):
                        if home != 'log' or os.readlink(name, dir_fd=fd) not in ('/var/log.hdd/journal', '../log.hdd/journal'):
                            raise ValueError('unexpected journal symlink')
                        link = True
                        continue
                    before, folders = journal_plan(fd, mid)
                    if folders or apply:
                        actions.append(('journal', fd, name, before, folders))
                    continue
                match = LOG.fullmatch(name)
                if match:
                    st = inspect(fd, name, mid)
                    if match['rotation'] or st.st_size:
                        actions.append(('remove' if match['rotation'] else 'clear', fd, name, st, None))
        if link:
            if 'log.hdd' not in homes:
                raise ValueError('missing journal link target')
            inspect(homes['log.hdd'], 'journal', mid, directory=True)
        if actions and not apply:
            raise ValueError('donor boot or login records remain')
        for op, fd, name, st, folders in actions:
            if op == 'journal':
                empty_journal(fd, mid, st, folders)
                continue
            unchanged(fd, name, mid, st)
            if op == 'remove':
                os.unlink(name, dir_fd=fd)
            else:
                with opened(name, os.O_WRONLY | os.O_NOFOLLOW | os.O_NONBLOCK, fd) as file:
                    require_mount(file, mid)
                    if stamp(os.fstat(file)) != stamp(st):
                        raise ValueError('log changed before truncation')
                    os.ftruncate(file, 0)
                    os.fsync(file)
            os.fsync(fd)
    return len(actions)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for field in ('root', 'device', 'image'):
        parser.add_argument('--' + field, type=Path, required=True)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument('--apply', action='store_true')
    modes.add_argument('--check', action='store_true')
    args = parser.parse_args()
    try:
        with image_root(args.root, args.device, args.image) as (rootfd, mid):
            if any(int(line.split()[1]) == mid for line in Path('/proc/self/mountinfo').read_text().splitlines()):
                raise ValueError('extra mount in selected root')
            count = sanitize(rootfd, mid, args.apply)
    except (OSError, ValueError):
        parser.exit(1, 'factory boot records: refused unsafe input or retained identity\n')
    print(f'factory boot records: clean; changed locations={count}')


if __name__ == '__main__':
    main()
