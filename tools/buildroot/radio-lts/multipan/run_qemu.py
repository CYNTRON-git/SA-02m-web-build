#!/usr/bin/env python3
"""Replay the network and real OpenThread host tests on both pinned ARM kernels."""
import argparse
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import tempfile

HERE=Path(__file__).resolve().parent
sys.path[:0]=[str(HERE),str(HERE.parents[1]/"wifi5")]
from prepare_lab import stage
from build import IMAGE, QA_DTB, verify_kernel
from install import RELEASES, manifest, require, sha

THREAD_LIBS="958472187b6d9718546e9476ec017d52d4a5025bd73af18d7e1b7a3e49795d59"
EXPECTED={"DIRECT_LINK_RECOVERY_OK eth0","DIRECT_LINK_RECOVERY_OK eth1",
          "BRIDGE_DUAL_FIREWALL_OK","COLD_INTENT_RESTORED","BRIDGE_LINK_RECOVERY_OK",
          "FILTER_RECREATED_OK","THREAD_REAL_LEADER br-sa SIM_RCP",
          "THREAD_REAL_ATTACH_PING_BOTH_DIRECTIONS","THREAD_HOTPLUG_PRESERVED_DATASET",
          "ARM_LAN_INTEGRATION_OK","LAB_FULL_PASS"}


def create(options, d):
    require(sha(options.dtb)==QA_DTB,"DTB mismatch")
    for variant in RELEASES:
        verify_kernel(options.inputs/variant,variant)
    stage(d/"lab",options.inputs/"thread",options.rcp)
    frames=manifest(HERE.parents[1]/"wifi5/qa/runtime.sha256")
    frames["thread-libs.tar"]=THREAD_LIBS
    with tempfile.TemporaryFile(dir=d) as stream:
        with tarfile.open(mode="w|",fileobj=stream) as kit:
            for name,pin in frames.items():
                archive=(options.thread_libs if name=="thread-libs.tar" else options.runtime/name)
                require(sha(archive)==pin,"unverified "+name)
                kit.add(archive,arcname=name)
            kit.add(HERE/"lab-init.sh",arcname="init")
            kit.add(d/"lab",arcname="lab")
        stream.seek(0)
        guest=d/"qa.cpio.gz"
        with guest.open("xb") as out:
            subprocess.run(["docker","run","--rm","-i","--network","none","--platform","linux/amd64",
                            "--tmpfs","/trial:size=390m,exec","--memory=540m","--cpus=1.5",IMAGE,"bash","-c",
                            (HERE/"lab-initramfs.sh").read_text()],stdin=stream,stdout=out,check=True)
        return guest


def run(options,d,key,guest):
    dtb=d/(key+".dtb")
    shutil.copyfile(options.dtb,dtb)
    seed=bytes(range(64))
    subprocess.run(["fdtput","-p","-t","bx",str(dtb),"/chosen","rng-seed",*[f"{v:02x}" for v in seed]],check=True)
    blob=dtb.read_bytes()
    require(blob.count(seed)==1,"DTB RNG marker")
    dtb.write_bytes(blob.replace(seed,os.urandom(len(seed))))
    log=options.out/(key+".log")
    with log.open("xb") as stream:
        subprocess.run(["qemu-system-arm","-machine","bpim2u","-smp","4","-m","1024M",
                        "-nic","none","-display","none","-monitor","none","-serial","stdio","-no-reboot",
                        "-kernel",str(options.inputs/key/"zImage"),"-dtb",str(dtb),"-initrd",str(guest),
                        "-append","console=ttyS0,115200 earlyprintk panic=1 rdinit=/init loglevel=3 mem=512M "
                        "maxcpus=1 cma=8M initcall_blacklist=sunxi_sid_driver_init,sun8i_ce_driver_init sa_ot_lan_qa=1"],
                       timeout=350,stdout=stream,stderr=subprocess.STDOUT,check=True)
    lines=log.read_text(errors="replace").splitlines()
    for line in EXPECTED|{"KERNEL "+RELEASES[key]}:
        require(lines.count(line)==1,key+": missing or duplicate "+line)
    require(not any("Traceback" in line or "Kernel panic" in line for line in lines),"guest fault")
    print(key,"PASS",sha(log),flush=True)


def main():
    ap=argparse.ArgumentParser(description=__doc__)
    for field in ("inputs","rcp","runtime","thread_libs","dtb","out"):
        ap.add_argument(field,type=Path)
    options=ap.parse_args()
    options.out.mkdir(mode=0o700)
    with tempfile.TemporaryDirectory(dir=options.out) as tmp:
        base=Path(tmp)
        guest=create(options,base)
        shutil.copyfile(base/"lab/LAB.sha256",options.out/"LAB.sha256")
        for variant in RELEASES:
            run(options,base,variant,guest)


if __name__=="__main__":
    main()
