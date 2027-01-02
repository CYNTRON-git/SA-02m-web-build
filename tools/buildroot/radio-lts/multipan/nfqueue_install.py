#!/usr/bin/python3.12 -IB
"""Installer for an authenticated private kit. No change to zImage or loaded modules."""
import argparse
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))
from module_checks import (RELEASES, check_running, indexes, manifest, require,
                           secure_target, select_changes, sha, verify_module)

MODULES = ("nfnetlink_queue","nft_queue","xt_NFQUEUE")


def check_package(key):
    release = RELEASES[key]
    folder = HERE/key
    files = manifest(HERE/(key+".sha256"))
    require(set(files)=={f"{n}.ko" for n in MODULES}|{"metadata.txt","release","build-id.txt"},
            "unexpected module set")
    for name, digest in files.items():
        require(sha(folder/name)==digest, name)
    require((folder/"release").read_text().strip()==release, "wrong kernel release")
    for name in MODULES:
        verify_module(folder/(name+".ko"), release, name)
    ident = (folder/"build-id.txt").read_text().strip().removeprefix("Build ID: ")
    require(re.fullmatch("[0-9a-f]{40}",ident),"invalid build id")
    pins = manifest(HERE/(key+".kernel.sha256"))
    require(files["build-id.txt"]==pins["build-id.txt"],"mismatched build identity")
    return ident,pins


def preflight(keys, active):
    root = Path("/lib/modules").resolve(strict=True)
    entries = []
    for key in keys:
        release = RELEASES[key]
        ident,pins = check_package(key)
        if key==active:
            check_running(key,ident,pins)
        else:
            folder = Path("/usr/local/share/sa02m/radio2")/key
            for f in ("kernel.config","build-id.txt","zImage"):
                require(sha(folder/f)==pins[f],"inactive kernel does not match")
        tree = root/release
        require((tree/"modules.builtin").is_file(),"missing module tree")
        for name in MODULES:
            module = name+".ko"
            dest = tree/"extra/sa02m-nfqueue"/module
            secure_target(dest)
            require(not any(p!=dest for p in tree.rglob(module+"*")), "duplicate "+module)
            if key==active and not dest.exists():
                require(not (Path("/sys/module")/name).exists(), "already loaded "+name)
            source = HERE/key/module
            entries.append((source,dest,sha(source)))
        print("VERIFIED",release,ident)
    return select_changes(entries)


def install(changes,keys):
    added = []
    try:
        for src,dst,digest in changes:
            dst.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
            secure_target(dst)
            with tempfile.NamedTemporaryFile(dir=dst.parent) as part:
                part.write(src.read_bytes())
                part.flush()
                os.fchmod(part.fileno(),0o644)
                os.fsync(part.fileno())
                require(sha(Path(part.name))==digest,"copy mismatch")
                os.link(part.name,dst)
                added.append((dst,digest))
        if changes:
            indexes(keys)
        for key in keys:
            version = RELEASES[key]
            for name in MODULES:
                found = subprocess.check_output(["/usr/sbin/modinfo","-k",version,"-n",name],
                                                text=True,timeout=10).strip()
                expect = Path("/lib/modules")/version/"extra/sa02m-nfqueue"/(name+".ko")
                require(Path(found).resolve(strict=True)==expect.resolve(strict=True),"module lookup conflict")
    except BaseException:
        for dst,digest in reversed(added):
            if not dst.is_symlink() and dst.is_file() and sha(dst)==digest:
                dst.unlink()
        if added:
            indexes(keys)
        raise


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--both",action="store_true")
    parser.add_argument("--install",action="store_true")
    options = parser.parse_args()
    os.umask(0o022)
    require(os.geteuid()==0 and not HERE.stat().st_uid and not HERE.stat().st_mode & 0o022,
            "use a root-owned private kit")
    for name,digest in manifest(HERE/"SHA256SUMS").items():
        require(sha(HERE/name)==digest,"bad kit checksum")
    selected = next((k for k,v in RELEASES.items() if os.uname().release==v),None)
    require(selected,"only the exact radio2 ARMv7 kernel is supported")
    keys = list(RELEASES) if options.both else [selected]
    changes = preflight(keys,selected)
    if options.install:
        install(changes,keys)
    print("ADDED" if options.install else "WOULD_ADD",len(changes),"files. No boot change or forced loading.")
