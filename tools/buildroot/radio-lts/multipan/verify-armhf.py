#!/usr/bin/python3.12 -IB
"""Read-only preflight of a licensed, private OCI overlay on ARMv7. No radio operations."""
from pathlib import Path
import os
import platform
import re
import subprocess
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from multipan_bundle import MANIFEST
from multipan_host import FILES, PROGRAMS, verified
from multipan import require


def check(folder):
    require(platform.machine() == "armv7l" and os.getuid() == os.geteuid() == 0)
    require(folder.is_absolute() and folder.resolve(strict=True) == folder)
    require(verified(folder), "component digest, ownership, mode or type mismatch")
    loader = "/lib/ld-linux-armhf.so.3"
    for name in sorted(PROGRAMS):
        path = str(folder/name)
        proc = subprocess.run([loader, "--library-path", str(folder), "--list", path],
                              env={"LC_ALL":"C","PATH":"/usr/bin:/bin"}, timeout=10,
                              capture_output=True,text=True)
        require(not proc.returncode and "not found" not in proc.stdout+proc.stderr, "dependency: "+name)
        libs = re.findall(r"^\s*([^\s]+) => (/[^\s]+)",proc.stdout,re.M)
        require(libs and any(lib=="libc.so.6" for lib,_ in libs),"incomplete loader report")
        for module, target in libs:
            if module in FILES:
                require(Path(target).resolve(strict=True) == folder/module,"wrong library")
            else:
                require(Path(target).resolve(strict=True).is_relative_to(Path("/usr/lib")) or
                        Path(target).resolve(strict=True).is_relative_to(Path("/lib")),"unknown system library")
        print("ARM_LOADER_OK",name,",".join(sorted(k for k,_ in libs)))
    print("OCI_ARMV7_VERIFIED",MANIFEST,len(FILES),"files")


if __name__=="__main__":
    require(len(sys.argv)==2)
    check(Path(sys.argv[1]))
