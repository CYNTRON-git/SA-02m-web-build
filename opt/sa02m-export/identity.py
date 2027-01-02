#!/usr/bin/python3.12 -IB
"""Local manufacturer provisioning. The web service has no credential upload API."""
import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import pwd
import re
import resource
import stat
import subprocess
import sys
import tempfile

CONFIG = Path('/etc/sa02m-matter-identity')
STATE = Path('/var/lib/sa02m-export')
ACTIVE = Path('/run/sa02m-export/active')
ENGINE = Path('/opt/sa02m-matter-bridge')
ACCOUNT = 'sa02m-export'
UID = 0
GID = 0
LIMIT = 16384
NODE_FLAGS = ['--max-old-space-size=70','--max-semi-space-size=2']


class Invalid(Exception):
    pass


def ensure(ok):
    if not ok:
        raise Invalid('attestation')


def private_dir(path, mode):
    st = path.lstat()
    ensure(stat.S_ISDIR(st.st_mode) and st.st_uid == UID and st.st_gid == GID
           and stat.S_IMODE(st.st_mode)==mode and path.resolve(strict=True)==path)


@contextlib.contextmanager
def protected(path):
    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_CLOEXEC | os.O_NONBLOCK
    with os.fdopen(os.open(path,flags),'rb') as stream:
        st = os.fstat(stream.fileno())
        ensure(stat.S_ISREG(st.st_mode) and st.st_uid==UID and st.st_gid==GID and st.st_nlink==1
               and stat.S_IMODE(st.st_mode)==0o600 and 0<st.st_size<=LIMIT)
        data = stream.read(LIMIT+1)
        ensure(len(data)==st.st_size)
        os.lseek(stream.fileno(),0,os.SEEK_SET)
        yield stream.fileno(),data


def pin(data):
    return hashlib.sha256(data).hexdigest().encode('ascii')


def exists(path):
    try:
        path.lstat()
        return True
    except FileNotFoundError:
        return False


@contextlib.contextmanager
def credentials():
    """Presence of either provisioning root forbids the development fallback."""
    marker=STATE/'production.lock'
    if not exists(CONFIG) and not exists(marker):
        yield 'test',()
        return
    private_dir(CONFIG,0o700)
    private_dir(STATE,0o711)
    with protected(marker) as (_,binding), protected(CONFIG/'credential.json') as (fd,data):
        ensure(binding==pin(data))
        yield 'production',(fd,)


def status():
    try:
        with credentials() as (mode,_):
            return mode
    except (OSError,Invalid,ValueError):
        return 'invalid'


def sdk_check(package):
    account=pwd.getpwnam(ACCOUNT)
    ensure(account.pw_uid>0 and account.pw_gid>0)
    with protected(package) as (fd,data), tempfile.TemporaryDirectory(prefix='matter-check-') as d:
        os.chown(d,account.pw_uid,account.pw_gid)
        result=subprocess.run([str(ENGINE/'bin/node'),*NODE_FLAGS,str(ENGINE/'bridge.mjs'),
                               '--check-attestation','--attestation','production','--credential-fd',str(fd)],
                              user=account.pw_uid,group=account.pw_gid,extra_groups=[],
                              pass_fds=(fd,),cwd=d,env={'PATH':'/usr/bin:/bin','HOME':d,
                              'LD_LIBRARY_PATH':'/opt/sa02m-lts/lib'},
                              stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                              timeout=210,check=False,umask=0o077)
    ensure(result.returncode==0 and len(result.stdout)<1024)
    proof=json.loads(result.stdout)
    ensure(type(proof) is dict and proof.get('ok') is True and proof.get('attestation')=='production')
    ensure(type(proof.get('vendorId')) is int and 1<=proof['vendorId']<=0xffef and
           type(proof.get('productId')) is int and 1<=proof['productId']<=65535 and
           isinstance(proof.get('serialNumber'),str) and re.fullmatch('[A-Za-z0-9_.-]{1,32}',proof['serialNumber']))
    return data


def atomic(path,data):
    stage=None
    try:
        with tempfile.NamedTemporaryFile(dir=path.parent,delete=False) as dest:
            stage=Path(dest.name)
            os.fchmod(dest.fileno(),0o600)
            dest.write(data)
            dest.flush()
            os.fsync(dest.fileno())
        os.replace(stage,path)
        fd=os.open(path.parent,os.O_DIRECTORY | os.O_RDONLY | os.O_NOFOLLOW)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
    finally:
        if stage is not None:
            stage.unlink(missing_ok=True)


def retain(data):
    """Install only after an explicit reset. Interrupted first use may resume with the same data."""
    ensure(not exists(ACTIVE))
    if not exists(STATE):
        STATE.mkdir(mode=0o711)
        STATE.chmod(0o711)
    private_dir(STATE,0o711)
    if exists(STATE/'config.json'):
        with protected(STATE/'config.json') as (_,cfg):
            ensure(json.loads(cfg)['enabled'] is False)
    marker=STATE/'production.lock'
    if exists(marker):
        with protected(marker) as (_,pinned):
            ensure(pinned==pin(data))
    else:
        ensure(not exists(STATE/'fabric'))
    if not exists(CONFIG):
        CONFIG.mkdir(mode=0o700)
    private_dir(CONFIG,0o700)
    if exists(CONFIG/'credential.json'):
        with protected(CONFIG/'credential.json') as (_,old):
            ensure(old==data)
    # Write the independent policy first. Loss of either file cannot reactivate a test DAC.
    atomic(marker,pin(data))
    atomic(CONFIG/'credential.json',data)
    ensure(status()=='production')


def main():
    if os.geteuid()!=0 or os.getuid()!=0:
        raise SystemExit('Root required')
    os.umask(0o077)
    resource.setrlimit(resource.RLIMIT_CORE,(0,0))
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action',choices=('check','install','status'))
    parser.add_argument('file',type=Path,nargs='?')
    args=parser.parse_args()
    if args.action=='status':
        print(status())
        return
    ensure(args.file and args.file.is_absolute())
    sys.path.insert(0,str(Path(__file__).resolve().parent.parent/'sa02m-radio'))
    from multipan import guard
    with guard():
        ensure(not exists(ACTIVE))
        data=sdk_check(args.file)
        if args.action=='install':
            retain(data)
    print('VALIDATED' if args.action=='check' else 'INSTALLED')


if __name__=='__main__':
    try:
        main()
    except (OSError,Invalid,ValueError,TypeError,KeyError,RuntimeError,subprocess.SubprocessError):
        sys.exit('Matter identity not admitted. Check the package, ownership and bridge state.')
