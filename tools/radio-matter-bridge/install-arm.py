#!/usr/bin/python3.12 -IB
"""Verify a pinned standalone ARM runtime. Installing never opens a Matter fabric."""
import argparse
import hashlib
import os
from pathlib import Path
import platform
import shutil
import stat
import tarfile
import tempfile

ARCHIVE_SHA256 = "bc8cd345f53c7852d16be8b24fecbe4d1eb36066c590cf0fbdbfbe4226587ada"
ATOMIC_SHA256 = "01022663449d58939bcbc6ffdc7fac45f06186409bdf206008740d35808067ef"
PREFIX = "opt/sa02m-matter-bridge/"
LIB = Path("/opt/sa02m-lts/lib/libatomic.so.1")


def check(value, reason):
    if not value:
        raise ValueError(reason)


def digest(stream):
    return hashlib.file_digest(stream,"sha256").hexdigest()


def verify(root):
    rows = (root/'SHA256SUMS').read_text('ascii').splitlines()
    check(len(rows)==55,'incomplete manifest')
    seen = set()
    for line in rows:
        expected,name = line.split('  ')
        path = root/name
        check(name.startswith(PREFIX) and path.resolve()==path and name not in seen,'unexpected file')
        seen.add(name)
        with path.open('rb') as f:
            check(digest(f)==expected,'content mismatch')
        check(path.is_file() and path.stat().st_nlink==1,'invalid inode')
    return seen


def run(package, install):
    with os.fdopen(os.open(package,os.O_RDONLY|os.O_NOFOLLOW|os.O_NONBLOCK),'rb') as stream:
        st=os.fstat(stream.fileno())
        check(stat.S_ISREG(st.st_mode) and st.st_size<=55*1024**2,'not a package')
        if install:
            check(st.st_uid == 0 and st.st_nlink == 1 and not st.st_mode & 0o022,
                  'package must be a protected root-owned file')
        check(digest(stream)==ARCHIVE_SHA256,'archive checksum mismatch')
        print('Verified ARM runtime', ARCHIVE_SHA256)
        if not install:
            return
        check(os.geteuid()==0 and platform.machine() in ('armv7l','armv8l'),'requires ARMv7 Linux')
        with LIB.open('rb') as source:
            check(digest(source)==ATOMIC_SHA256,'install the pinned radio2 libatomic first')
        target=Path('/')/PREFIX
        check(not target.exists() and not target.is_symlink(),'existing deployment preserved')
        check(shutil.disk_usage('/opt').free>=250*1024**2,'insufficient free space')
        stream.seek(0)
        with tempfile.TemporaryDirectory(dir='/opt',prefix='.matter-install-') as tmp:
            base=Path(tmp)
            # Extract only files from the pinned archive, never snapshot symlinks or state.
            with tarfile.open(fileobj=stream,mode='r:gz') as archive:
                names=set()
                for entry in archive:
                    name=entry.name
                    check(name=='SHA256SUMS' or name.startswith(PREFIX),'wrong target')
                    check(name not in names and entry.isreg() and '..' not in Path(name).parts,'invalid path')
                    names.add(name)
                    dest=base/name
                    dest.parent.mkdir(mode=0o755,parents=True,exist_ok=True)
                    with dest.open('xb') as f:
                        shutil.copyfileobj(archive.extractfile(entry),f)
                        os.fchmod(f.fileno(),0o755 if name==PREFIX+'bin/node' else 0o644)
                        f.flush()
                        os.fsync(f.fileno())
            check(names==verify(base)|{'SHA256SUMS'},'incomplete payload')
            for p in (base/'opt').rglob('*'):
                if p.is_dir():
                    p.chmod(0o755)
            (base/PREFIX).rename(target)
            fd=os.open('/opt',os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
            print('Installed',target)


if __name__=='__main__':
    args=argparse.ArgumentParser(description=__doc__)
    args.add_argument('archive',type=Path)
    args.add_argument('--install',action='store_true')
    ns=args.parse_args()
    run(ns.archive, ns.install)
