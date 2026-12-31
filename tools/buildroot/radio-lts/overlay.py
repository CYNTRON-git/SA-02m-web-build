#!/usr/bin/env python3
"""Prepare a new optional ARM rootfs overlay, never operate on a live root or boot volume."""
import argparse
import hashlib
import io
import subprocess
from pathlib import Path
import shutil
import tarfile
import tempfile

from build import HERE, RELEASE, digest, require, sums, verify, verify_thread

PIN = {
    "matter": "120587a933975c500fbabd6bc2890e7603e8e4563813fb9aca46e933aa09ea51",
    "zjs": "51c31fe53f589e257b5496360cb22ae1d1244ff99bb75858ac0e67bb762cd420",
}


def copy(src, folder, name=None):
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / (name or src.name)
    require(not path.exists(), "overlay collision")
    shutil.copyfile(src, path)
    path.chmod(0o644)


ATOMIC_DEB = "libatomic1_14.2.0-4ubuntu2~24.04.2_armhf.deb"
ATOMIC_PIN = "126892a39240b4c09fa32b99d6a47288c601f0b65fc72445e85156e7e51e896c"


def arm_runtime(source, root):
    # Ubuntu Noble armhf does not always have the optional libatomic1.
    # Extract just the dependency. No maintainer scripts or OS-wide changes.
    deb = source / "node" / ATOMIC_DEB
    require(not deb.is_symlink() and digest(deb) == ATOMIC_PIN, "libatomic1 package checksum")
    compressed = subprocess.check_output(["ar", "p", str(deb), "data.tar.zst"])
    data = subprocess.check_output(["zstd", "-dq", "-c"], input=compressed)
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:") as archive:
        payload = archive.extractfile("./usr/lib/arm-linux-gnueabihf/libatomic.so.1.2.0").read()
    require(hashlib.sha256(payload).hexdigest() ==
            "01022663449d58939bcbc6ffdc7fac45f06186409bdf206008740d35808067ef", "libatomic1 ABI")
    dest = root / "opt/sa02m-lts/lib"
    dest.mkdir(parents=True)
    target = dest / "libatomic.so.1"
    target.write_bytes(payload)
    target.chmod(0o644)
    (dest / "SOURCE").write_text(
        "Ubuntu Noble, gcc-14, /usr/share/doc/gcc-14-base/copyright, GPL with GCC Runtime Library Exception\n"
        "https://ports.ubuntu.com/ubuntu-ports/pool/main/g/gcc-14/" + ATOMIC_DEB + "\n" + ATOMIC_PIN + "\n")


def service(name, package, root, units):
    with package.open("rb") as f:
        require(hashlib.file_digest(f, "sha256").hexdigest() == PIN[name], name + " package checksum")
        f.seek(0)
        with tempfile.TemporaryDirectory(dir=root.parent) as tmp:
            stage = Path(tmp)
            with tarfile.open(fileobj=f, mode="r:gz") as archive:
                archive.extractall(stage, filter="data")
            target = root / "opt" / ("sa02m-" + name)
            target.parent.mkdir(exist_ok=True, parents=True)
            if name == "matter":
                (stage / "opt/sa02m-matter").rename(target)
                services = sorted((stage / "units").glob("sa02m-matter*"))
                require(len(services) == 3, "Matter units")
                unit = "sa02m-matter.service"
            else:
                target.mkdir()
                for file in stage.iterdir():
                    file.rename(target / file.name)
                unit = "sa02m-zjs@.service"
                services = [target / unit]
            for file in services:
                copy(file, units)
    if name == "matter":
        # The proxy is socket activated. Releasing this socket must release
        # the private server too, including when a USB Thread adapter is lost.
        for service_name in ("sa02m-matter", "sa02m-matter-proxy"):
            folder = units / (service_name + ".service.d")
            folder.mkdir(exist_ok=True)
            (folder / "20-demand.conf").write_text(
                "[Unit]\nPartOf=sa02m-matter-proxy.socket\n")
    drop = units / (unit + ".d")
    drop.mkdir(exist_ok=True)
    (drop / "10-memory.conf").write_text(
        "[Service]\nRestart=no\nRuntimeDirectory=sa02m-budget-%n\nRuntimeDirectoryMode=0700\n"
        "Environment=LD_LIBRARY_PATH=/opt/sa02m-lts/lib\n"
        "ExecCondition=/usr/bin/python3.12 -IB /opt/sa02m-lts/admit.py " + name + " %n\n")


def prepare(inputs, root, thread=False, matter=None, zjs=None):
    units = root / "etc/systemd/system"
    for key, version in RELEASE.items():
        folder = inputs / key
        verify(key, folder)
        with tarfile.open(folder / ("modules-" + version + ".tar.gz")) as modules:
            modules.extractall(root, filter="data")
    if thread:
        folder = inputs / "thread"
        verify_thread(folder)
        dest = root / "opt/sa02m-thread"
        for name in sums(HERE / "thread/output.sha256"):
            copy(folder / name, dest)
            if name.startswith("ot-"):
                (dest / name).chmod(0o755)
        copy(HERE / "thread/host.py", dest)
        copy(HERE / "thread/sa02m-thread.service", units)
    if matter or zjs:
        arm_runtime(inputs, root)
        copy(HERE / "admit.py", root / "opt/sa02m-lts")
        for key, archive in (("matter", matter), ("zjs", zjs)):
            if archive:
                service(key, archive, root, units)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("inputs", type=Path, help="verified rt, smp and optional thread folders")
    parser.add_argument("output", type=Path, help="a NEW directory outside any live rootfs")
    parser.add_argument("--thread", action="store_true")
    parser.add_argument("--matter", type=Path)
    parser.add_argument("--zjs", type=Path)
    args = parser.parse_args()
    out = args.output.absolute()
    require(not out.exists() and not out.is_symlink(), "output exists")
    with tempfile.TemporaryDirectory(dir=out.parent) as temp:
        root = Path(temp) / "overlay"
        root.mkdir()
        prepare(args.inputs, root, args.thread, args.matter, args.zjs)
        require(not out.exists() and not out.is_symlink(), "destination changed")
        root.rename(out)
    print("Prepared disabled services and versioned modules. No boot files or keys installed.")


if __name__ == "__main__":
    main()
