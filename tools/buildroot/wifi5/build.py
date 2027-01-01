#!/usr/bin/env python3
"""Compile and recheck USB Wi-Fi modules against an exact, unchanged radio2 tree."""
import argparse
from pathlib import Path
import subprocess
import sys
import tarfile
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parent))
from install import HERE, RELEASES, check_profile, manifest, require, sha

IMAGE = "sha256:9af56be350d47f08b71df02abac56118fdc3bfa886adc26c64eb612fb3d50e7a"
VOLUME = "cyntron-sa-bsp-work"
QA_DTB = "272070acd26354312627bc97c6882f7b131d37e64000571c717796ac6e5a21a1"
SOURCE = "e47276bbbc8aa191c5421ff2f6e0da87e25073042bc242e4afb1e53ab4ddcd80"


def verify_kernel(kernel, key):
    pins = manifest(HERE.parent/"radio-lts"/(key+".output.sha256"))
    items = ["zImage","release","build-id.txt","kernel.config","Module.symvers","System.map"]
    for item in items:
        require(sha(kernel/item) == pins[item], f"base kernel {item}")
    require((kernel/"release").read_text().strip() == RELEASES[key], "wrong release")
    return items


def docker(script, stdin, output, *args):
    subprocess.run(["docker","run","--rm","-i","--network","none","--platform","linux/amd64",
                    "--cpus=2", "--memory=2850m","--tmpfs","/trial:size=2540m,exec",
                    "-v", VOLUME+":/work:ro", "-v", str(HERE.parent)+":/inputs:ro",
                    IMAGE,"bash","/inputs/wifi5/"+script,*args],
                   stdin=stdin, stdout=output, check=True)


def compile_driver(key, kernel, source, out):
    items = verify_kernel(kernel,key)
    require(sha(source) == SOURCE, "wrong Linux tar.xz")
    with tempfile.TemporaryFile(dir=out.parent) as src, tempfile.TemporaryFile(dir=out.parent) as built:
        with tarfile.open(fileobj=src, mode="w") as pack:
            pack.add(source, arcname="linux.tar.xz")
            for item in items:
                pack.add(kernel/item, arcname=item)
        src.seek(0)
        docker("compile.sh", src, built, key, "qa")
        built.seek(0)
        with tarfile.open(fileobj=built, mode="r:") as archive:
            archive.extractall(out, filter="data")
    check_profile(out,key,HERE)
    require(sha(out/"qa/mac80211_hwsim.ko") ==
            manifest(HERE/(key+".qa.sha256"))["qa/mac80211_hwsim.ko"], "QA module pin")


def boot_modules(key, kernel, folder, dtb):
    verify_kernel(kernel,key)
    identity = check_profile(folder,key,HERE)
    require(sha(dtb) == QA_DTB, "wrong guest-only DTB")
    with tempfile.TemporaryFile(dir=folder) as source:
        with tarfile.open(fileobj=source,mode="w") as tf:
            for item in [*sorted((folder/"modules").glob("*.ko")), HERE/"guest.c",
                         folder/"qa/mac80211_hwsim.ko"]:
                tf.add(item,arcname=item.name)
        source.seek(0)
        with (folder/"test.cpio.gz").open("xb") as init:
            docker("initramfs.sh",source,init)
    output = subprocess.run(["qemu-system-arm","-machine","bpim2u","-smp","4","-m","1024M",
                             "-nic","none","-display","none","-monitor","none","-serial","stdio",
                             "-no-reboot","-kernel",str(kernel/"zImage"),"-dtb",str(dtb),
                             "-initrd",str(folder/"test.cpio.gz"),"-append",
                             "console=ttyS0,115200 earlyprintk panic=1 rdinit=/init "
                             "loglevel=4 mem=512M maxcpus=1 cma=8M"],
                            timeout=150,stdout=subprocess.PIPE,stderr=subprocess.STDOUT, check=True)
    (folder/"guest.log").write_bytes(output.stdout)
    lines = output.stdout.decode(errors="replace").splitlines()
    require(not any("WIFI5_FAILED" in x or "Kernel panic" in x for x in lines), "kernel guest failure")
    for token in ["KERNEL "+RELEASES[key],"BUILD_ID "+identity,"SIM_WLAN_PAIR_OK","WIFI5_QEMU_OK",
                  *(f"CYCLE {i} LOADED 12 UNLOADED 12" for i in range(1,6))]:
        require(lines.count(token) == 1,token)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("key", choices=tuple(RELEASES))
    parser.add_argument("kernel",type=Path)
    parser.add_argument("source",type=Path)
    parser.add_argument("output",type=Path)
    parser.add_argument("--qa-dtb", type=Path)
    args = parser.parse_args()
    require(not args.output.exists() and not args.output.is_symlink(),"new output directory required")
    subprocess.run(["docker","volume","inspect",VOLUME],check=True,stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(dir=args.output.parent) as tmp:
        stage = Path(tmp)/"kit"
        stage.mkdir()
        compile_driver(args.key, args.kernel, args.source, stage)
        if args.qa_dtb:
            boot_modules(args.key,args.kernel,stage,args.qa_dtb)
        require(not args.output.exists() and not args.output.is_symlink(),"destination changed")
        stage.rename(args.output)
    print("VERIFIED",RELEASES[args.key], "12 ARMv7 modules", "QEMU" if args.qa_dtb else "compile only")


if __name__=="__main__":
    main()
