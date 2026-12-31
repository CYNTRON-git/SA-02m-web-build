#!/usr/bin/env python3
"""Build only the isolated SA-02m radio candidates. Never install or select an image."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import subprocess
import tarfile
import tempfile

HERE = Path(__file__).resolve().parent
TRIAL = HERE.parent / "lts-trial"
IMAGE = "sha256:9af56be350d47f08b71df02abac56118fdc3bfa886adc26c64eb612fb3d50e7a"
VOLUME = "cyntron-sa-bsp-work"
RELEASE = {"smp": "6.1.193-sa02m-radio2-smp", "rt": "6.1.193-rt72-sa02m-radio2"}
BOARD = ("ARCH_SUNXI CPU_V7 SMP MMC_BLOCK MMC_SUNXI EXT4_FS ARM_ARCH_TIMER "
         "SUNXI_WATCHDOG DEVTMPFS ICPLUS_PHY STMMAC_ETH DWMAC_SUN8I SERIAL_8250_DW "
         "SERIAL_8250_CONSOLE SND_SUN4I_CODEC PHY_SUN4I_USB USB_EHCI_HCD_PLATFORM "
         "USB_OHCI_HCD_PLATFORM USB_MUSB_SUNXI USB_G_SERIAL CONFIGFS_FS")
EXPECTED_MODULES = {"cdc-acm.ko", "usbserial.ko", "usb_wwan.ko", "option.ko", "ftdi_sio.ko",
                    "cp210x.ko", "ch341.ko", "wireguard.ko", "snd-usb-audio.ko"}


def digest(path):
    with path.open("rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def require(ok, message):
    if not ok:
        raise ValueError(message)


def sums(path):
    result = {}
    for line in path.read_text().splitlines():
        h, name = line.split()
        require(re.fullmatch("[0-9a-f]{64}", h) and name not in result, "bad manifest")
        result[name] = h
    return result


def verify_thread(folder):
    pins = sums(HERE / "thread/output.sha256")
    require(sums(folder / "SHA256SUMS") == pins, "Thread pins")
    for name, value in pins.items():
        path = folder / name
        require(path.is_file() and not path.is_symlink() and digest(path) == value, name)
        if name.startswith("ot-"):
            require(path.stat().st_mode & 0o111, "Thread binary permissions")
    require(b"OPENTHREAD/48b630210ceb; POSIX;" in (folder / "ot-daemon").read_bytes(),
            "CLI version missing from host")
    print("PASS Thread: two pinned host binaries and licenses")


def verify(profile, folder):
    """Check build output without executing the candidate or extracting the module tar."""
    release = RELEASE[profile]
    modules = f"modules-{release}.tar.gz"
    manifest = sums(folder / "SHA256SUMS")
    expected = {"zImage", "build-id.txt", "release", "kernel.config", "Module.symvers", "System.map",
                "source-evidence.sha256", "passive.cpio.gz", modules}
    require(set(manifest) == expected, "incomplete or unexpected payload")
    require(manifest == sums(HERE / f"{profile}.output.sha256"), "image set differs from pinned release")
    for name, value in manifest.items():
        path = folder / name
        require(not path.is_symlink() and path.is_file() and digest(path) == value, name)
    require((folder / "release").read_text().strip() == release, "wrong release")
    require(sums(folder / "source-evidence.sha256") == sums(HERE / "files.sha256"), "source files")
    require(sums(HERE / f"{profile}.config.sha256")["kernel.config"] == manifest["kernel.config"], "config pin")
    require(re.fullmatch(r"Build ID: [a-f0-9]{40}", (folder / "build-id.txt").read_text().strip()), "build ID")
    config = (folder / "kernel.config").read_text().splitlines()
    for key in BOARD.split():
        require("CONFIG_" + key + "=y" in config, key)
    require("CONFIG_SERIAL_8250_NR_UARTS=8" in config, "UART lines")
    subprocess.run(["bash", str(HERE / "check.sh"), profile, str((folder / "kernel.config").resolve())], check=True)
    image = (folder / "zImage").read_bytes()
    require(5_000_000 <= len(image) <= 12_000_000 and image[36:40] == bytes.fromhex("18286f01"),
            "ARM zImage header")
    present, names = set(), set()
    prefix = Path("lib/modules") / release
    with tarfile.open(folder / modules, "r:gz") as archive:
        for member in archive:
            path = Path(member.name)
            require(not path.is_absolute() and ".." not in path.parts and path.is_relative_to(prefix)
                    and path not in names and (member.isfile() or member.isdir()), "unexpected module member")
            names.add(path)
            if path.suffix != ".ko":
                continue
            require(member.isfile() and 52 <= member.size < 16_777_216, path.name)
            data = archive.extractfile(member).read()
            require(data[:6] == b"\x7fELF\x01\x01" and data[18:20] == b"\x28\x00", "expected ARM32 ELF")
            require(b"vermagic=" + release.encode() + b" " in data, "vermagic " + path.name)
            present.add(path.name)
            if path.name == "cp210x.ko":
                for pair in (b"v10C4pEA60", b"v10C4pEA70"):
                    require(pair in data, "missing USB alias")
    require(len(present) == 55, "module count")
    require(EXPECTED_MODULES <= present, f"missing {EXPECTED_MODULES - present}")
    print(f"PASS {profile}: {release}, {len(present)} ARM modules and {len(BOARD.split())} board options")


def run_container(command, inputs, stage, mode):
    # The SSD need not be a Docker Desktop shared volume. Only the small
    # output directory is shared. The source tree and build objects live in RAM.
    with tempfile.TemporaryDirectory(dir=Path.home(), prefix=".sa-radio-build-") as work:
        out = Path(work)
        marker = out / ".shared"
        marker.touch()
        with inputs.open("rb") as src:
            subprocess.run(["docker", "run", "--rm", "-i", "--network", "none",
                            "--platform", "linux/amd64", "--cpus", "3" if mode != "thread" else "1.4",
                            "--memory", "3600m" if mode != "thread" else "850m",
                            "--tmpfs", "/trial:size=3000m,exec" if mode != "thread" else "/trial:size=390m,exec",
                            "-v", VOLUME + ":/work:ro", "-v", f"{HERE.parent}:/inputs:ro",
                            "-v", f"{out}:/out", IMAGE, "bash", "-ec",
                            'test -f /out/.shared && exec bash "$@"', "radio", *command], stdin=src, check=True)
        marker.unlink()
        shutil.copytree(out, stage)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=(*RELEASE, "thread"))
    parser.add_argument("source", type=Path, help="Linux 6.1.193 tar.xz or folder of pinned Thread tarballs")
    parser.add_argument("output", type=Path, help="new output directory")
    parser.add_argument("--check", action="store_true", help="only verify the existing kernel output")
    args = parser.parse_args()
    if args.check:
        if args.profile == "thread":
            verify_thread(args.output)
        else:
            verify(args.profile, args.output)
        return
    out = args.output.absolute()
    require(not out.exists() and not out.is_symlink(), "output exists")
    out.parent.mkdir(parents=True, exist_ok=True)
    subprocess.run(["docker", "volume", "inspect", VOLUME], check=True, stdout=subprocess.DEVNULL)
    with tempfile.TemporaryDirectory(dir=out.parent, prefix=".radio-lts-") as tmp:
        stage = Path(tmp) / "output"
        if args.profile == "thread":
            payload = Path(tmp) / "input.tar"
            with tarfile.open(payload, "w") as tar:
                for name, value in sums(HERE / "thread/source.sha256").items():
                    path = args.source / name
                    require(path.is_file() and not path.is_symlink() and digest(path) == value, name)
                    tar.add(path, arcname=name, recursive=False)
            run_container(["/inputs/radio-lts/thread/compile.sh"], payload, stage, "thread")
            verify_thread(stage)
        else:
            require(digest(args.source) == sums(TRIAL / "source.sha256")["/linux.tar.xz"], "Linux pin")
            run_container(["/inputs/radio-lts/compile.sh", args.profile], args.source, stage, args.profile)
            verify(args.profile, stage)
        require(not out.exists() and not out.is_symlink(), "destination changed")
        stage.rename(out)


if __name__ == "__main__":
    main()
