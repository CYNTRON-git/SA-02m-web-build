#!/usr/bin/python3.12 -IB
"""Install a pinned runtime without opening a fabric. Keep the former version for explicit rollback."""
import argparse
import ctypes
import fcntl
import hashlib
import json
import os
from pathlib import Path
import platform
import shutil
import stat
import tarfile
import tempfile

ARCHIVE_SHA256 = "b8d886c3baa9cf8b6cc1dac098cfe9be3ebd1a62125f90c6cf2a74407f56e8ec"
CURRENT = "2eb2f6162aaec83a9ebdc40a4e3b618ba0b23940db20513629f34fc409954a9e"
PRIOR = "f888e42fa637b011478bd1ac8c306e31e975637a2b91f6661853d06cf41947ae"
ATOMIC_SHA256 = "01022663449d58939bcbc6ffdc7fac45f06186409bdf206008740d35808067ef"
PREFIX = "opt/sa02m-matter-bridge/"
LIB = Path("/opt/sa02m-lts/lib/libatomic.so.1")
OPT = Path('/opt')
STATE = Path('/var/lib/sa02m-export')
PROFILE = Path('/etc/sa02m-matter-identity')
LIVE = Path('/run/sa02m-export/active')
LOCK = Path('/run/sa02m-pmg24.lock')


def check(value, reason):
    if not value:
        raise ValueError(reason)


def digest(stream):
    return hashlib.file_digest(stream,"sha256").hexdigest()


def file_digest(path):
    with path.open('rb') as stream:
        return digest(stream)


def fsync_dir(path):
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def inventory(folder, secure=True):
    check(folder.resolve(strict=True)==folder and folder.is_dir(), 'invalid directory')
    observed = {}
    for item in (folder, *folder.rglob('*')):
        info=item.lstat()
        if secure:
            execute = stat.S_ISDIR(info.st_mode) or item==folder/'bin/node'
            expected = 0o755 if execute else 0o644
            check(info.st_uid==0 and info.st_gid==0 and stat.S_IMODE(info.st_mode)==expected,
                  'untrusted owner or invalid accession mode')
        if stat.S_ISDIR(info.st_mode):
            continue
        check(stat.S_ISREG(info.st_mode) and info.st_nlink==1, 'unexpected inode')
        name=PREFIX+item.relative_to(folder).as_posix()
        check('\n' not in name and '\\' not in name, 'unexpected path')
        observed[name]=file_digest(item)
    doc=''.join(observed[name]+'  '+name+'\n' for name in sorted(observed))
    return hashlib.sha256(doc.encode('ascii')).hexdigest(),set(observed)


def verify(root):
    expected=root/'SHA256SUMS'
    check(expected.is_file() and not expected.is_symlink() and file_digest(expected)==CURRENT,
          'wrong manifest')
    actual,names=inventory(root/PREFIX,secure=False)
    check(actual==CURRENT,'runtime content mismatch')
    return names


def unpack(stream, base):
    """Read only after the outer digest check. Never extract links or device nodes."""
    with tarfile.open(fileobj=stream,mode='r:gz') as archive:
        names=set()
        total=0
        for entry in archive:
            name=entry.name
            total+=entry.size
            check(name=='SHA256SUMS' or name.startswith(PREFIX),'wrong target')
            check(total<=175*1024**2 and len(names)<128 and name not in names and
                  entry.isreg() and '..' not in Path(name).parts, 'invalid archive')
            names.add(name)
            dest=base/name
            dest.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
            with dest.open('xb') as f:
                shutil.copyfileobj(archive.extractfile(entry),f)
                os.fchmod(f.fileno(),0o755 if name==PREFIX+'bin/node' else 0o644)
                f.flush()
                os.fsync(f.fileno())
    check(names==verify(base)|{'SHA256SUMS'},'incomplete payload')
    for p in sorted((base/'opt').rglob('*'),reverse=True):
        if p.is_dir():
            p.chmod(0o755)
            fsync_dir(p)
    (base/PREFIX).chmod(0o755)
    fsync_dir(base/PREFIX)


def exchange(first, second):
    # Never introduce a missing /opt path, including across a power interruption.
    lib=ctypes.CDLL(None,use_errno=True)
    check(hasattr(lib,'renameat2'),'atomic exchange unsupported')
    op=lib.renameat2
    op.argtypes=[ctypes.c_int,ctypes.c_char_p,ctypes.c_int,ctypes.c_char_p,ctypes.c_uint]
    op.restype=ctypes.c_int
    if op(-100,os.fsencode(first),-100,os.fsencode(second),2):
        raise OSError(ctypes.get_errno(),'atomic exchange failed')
    fsync_dir(first.parent)


def inactive():
    check(not os.path.lexists(LIVE),'stop publication first')
    if os.path.lexists(STATE/'config.json'):
        cfg=json.loads((STATE/'config.json').read_bytes())
        check(cfg.get('enabled') is False,'disable publication first')


def switch(stage, mode):
    target=OPT/'sa02m-matter-bridge'
    other=OPT/'.sa02m-bridge-fallback'
    inactive()
    check(not target.is_symlink() and not other.is_symlink(),'unexpected link')
    if mode=='rollback':
        check(not os.path.lexists(PROFILE) and not os.path.lexists(STATE/'production.lock'),
              'production policy prevents a test-only runtime')
        check(inventory(target)[0]==CURRENT and inventory(other)[0]==PRIOR,'unexpected rollback pair')
        exchange(target,other)
        return
    if mode=='install':
        check(not target.exists() and not other.exists(),'existing deployment preserved')
        check(inventory(stage)[0]==CURRENT,'invalid prepared runtime')
        stage.rename(target)
        fsync_dir(OPT)
        return
    check(mode=='upgrade','unknown mode')
    active=inventory(target)[0]
    if active==CURRENT:
        print('Already installed')
        return
    check(active==PRIOR,'refusing an unknown installation')
    if other.exists():
        check(inventory(other)[0]==CURRENT,'unknown rollback contents')
    else:
        check(inventory(stage)[0]==CURRENT,'invalid prepared runtime')
        stage.rename(other)
        fsync_dir(OPT)
    inactive()
    exchange(target,other)


def run(package,mode):
    if mode=='verify':
        with os.fdopen(os.open(package,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as f:
            check(stat.S_ISREG(os.fstat(f.fileno()).st_mode) and digest(f)==ARCHIVE_SHA256,
                  'archive checksum mismatch')
        print('Verified ARM runtime',ARCHIVE_SHA256)
        return
    check(os.geteuid()==0 and platform.machine() in ('armv7l','armv8l'),'requires ARMv7 Linux')
    check(file_digest(LIB)==ATOMIC_SHA256,'install pinned radio2 libatomic first')
    os.umask(0o022)
    with os.fdopen(os.open(LOCK,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as lock:
        st=os.fstat(lock.fileno())
        check(stat.S_ISREG(st.st_mode) and not st.st_uid and not st.st_mode&0o022,'invalid lock')
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        inactive()
        if mode=='rollback':
            switch(None, mode)
            return
        check(shutil.disk_usage(OPT).free>=250*1024**2,'insufficient free space')
        with tempfile.TemporaryDirectory(dir=OPT,prefix='.matter-install-') as tmp:
            base=Path(tmp)
            with tempfile.TemporaryFile(dir=base) as copy:
                with os.fdopen(os.open(package,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as src:
                    st=os.fstat(src.fileno())
                    check(stat.S_ISREG(st.st_mode) and st.st_size<=55*1024**2 and st.st_uid==0
                          and st.st_nlink==1 and not st.st_mode&0o022,'invalid package')
                    shutil.copyfileobj(src,copy)
                copy.seek(0)
                check(digest(copy)==ARCHIVE_SHA256,'archive checksum mismatch')
                copy.seek(0)
                unpack(copy,base)
            switch(base/PREFIX,mode)
    print('Verified runtime installed',CURRENT)


if __name__=='__main__':
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('archive',type=Path,nargs='?')
    group=parser.add_mutually_exclusive_group()
    for action in ('install','upgrade','rollback'):
        group.add_argument('--'+action,dest='mode',action='store_const',const=action)
    parser.set_defaults(mode='verify')
    ns=parser.parse_args()
    if (ns.mode=='rollback') != (ns.archive is None):
        parser.error('supply a runtime archive except for --rollback')
    run(ns.archive,ns.mode)
