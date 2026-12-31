#!/usr/bin/env python3
"""Run a low-RSS, diskless QEMU guest as a non-root user. No host hardware access."""
import argparse
import contextlib
import os
from pathlib import Path
import re
import resource
import socket
import subprocess
import sys
import tempfile
import threading
import time

sys.path.insert(0, str(Path(__file__).resolve().parent))
from run import CONTROL, MACHINES, MODULES, digest, echo, failed_log, missing_results

FLOOR_KIB = 55 * 1024
LEGACY = "6.1.0-rc6-rt4"


def mem_available():
    if sys.platform == "darwin":
        return None
    for line in Path("/proc/meminfo").read_text().splitlines():
        if line.startswith("MemAvailable:") and line.endswith(" kB"):
            return int(line.split()[1])
    raise RuntimeError("MemAvailable unavailable")


def launch(cmd, environment, deadline=240):
    start = time.monotonic()
    low = mem_available()
    if low is not None and low < FLOOR_KIB:
        raise RuntimeError(f"insufficient host memory before launch: {low} KiB")
    reason = "exit"
    with tempfile.TemporaryFile() as out:
        with subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=out,
                              stderr=subprocess.STDOUT, env=environment) as child:
            try:
                while child.poll() is None:
                    available = mem_available()
                    if available is not None:
                        low = min(low, available)
                        if low < FLOOR_KIB:
                            reason = "memory"
                            break
                    if time.monotonic() - start > deadline:
                        reason = "deadline"
                        break
                    time.sleep(.05)
            finally:
                if child.poll() is None:
                    child.terminate()
                    try:
                        child.wait(timeout=1)
                    except subprocess.TimeoutExpired:
                        child.kill()
                        child.wait()
        out.seek(0)
        text = out.read(1024 * 1024).decode(errors="replace")
    print(text, end="")
    rss = resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss
    if sys.platform == "darwin":
        rss //= 1024
    print(f"QEMU_HOST_MEM min_available_KiB={low} max_rss_KiB={rss} "
          f"status={child.returncode} reason={reason} elapsed_s={time.monotonic()-start:.2f}")
    if reason != "exit" or child.returncode:
        raise RuntimeError(reason)
    return text


def main():
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("guest", type=Path, help="directory containing zImage, build-id.txt, release, test.cpio.gz")
    cli.add_argument("dtb", type=Path, help="guest-only QEMU DTB")
    cli.add_argument("--host", type=Path, default=Path.cwd(), help="directory with bin/qemu-system-arm and qlib")
    cli.add_argument("--no-usb-bus", action="store_true",
                     help="skip FTDI echo only on QEMU machines without a USB bus")
    cli.add_argument("--file-ram", type=Path, metavar="DIRECTORY",
                     help="use a private disk-backed QEMU RAM file and a 660 s timeout")
    args = cli.parse_args()
    if os.geteuid() == 0:
        raise RuntimeError("run as a dedicated unprivileged user")
    if os.getpriority(os.PRIO_PROCESS, 0) < 15:
        os.setpriority(os.PRIO_PROCESS, 0, 15)
    resource.setrlimit(resource.RLIMIT_CORE, (0, 0))
    guest = args.guest.resolve(strict=True)
    version = (guest / "release").read_text().strip()
    identity = (guest / "build-id.txt").read_text().split()[-1]
    if version not in (*MACHINES.values(), *CONTROL.values(), LEGACY) or not re.fullmatch("[0-9a-f]{40}", identity):
        raise ValueError("unexpected guest kernel")
    kernel, init = guest / "zImage", guest / "test.cpio.gz"
    if init.stat().st_size > 5 * 1024 * 1024:
        raise ValueError("initrd exceeds guest placement limit")
    for p in (kernel, init, args.dtb):
        print(f"SHA256 {digest(p)} {p.name}", flush=True)
    environment = {"PATH": "/usr/bin:/bin", "LANG": "C", "LC_ALL": "C", "MALLOC_ARENA_MAX": "2"}
    if sys.platform == "darwin":
        qemu = "/opt/homebrew/bin/qemu-system-arm"
    else:
        qemu = str((args.host / "bin/qemu-system-arm").resolve(strict=True))
        environment["LD_LIBRARY_PATH"] = str((args.host / "qlib").resolve(strict=True))
    with contextlib.ExitStack() as stack, \
            tempfile.TemporaryDirectory(prefix="sa-guest-", dir="/tmp") as temp, \
            socket.socket(socket.AF_UNIX) as server:
        machine = ["-machine", "bpim2u"]
        if args.file_ram:
            parent = args.file_ram.resolve(strict=True)
            if "," in str(parent):
                raise ValueError("unsupported backing path")
            ramdir = stack.enter_context(tempfile.TemporaryDirectory(prefix="guest-ram-", dir=parent))
            machine = ["-object", "memory-backend-file,id=ram,size=256M,share=on,mem-path=" + ramdir + "/ram",
                       "-machine", "bpim2u,memory-backend=ram"]
        path = str(Path(temp) / "uart")
        server.bind(path)
        server.listen(1)
        evidence, stop = [], threading.Event()
        thread = threading.Thread(target=echo, args=(server, stop, evidence))
        usb = ["-chardev", f"socket,id=uart,path={path}", "-device",
               "usb-serial,bus=usb-bus.0,chardev=uart,serial=QEMU-SA02M,always-plugged=on"]
        if not args.no_usb_bus:
            thread.start()
        try:
            text = launch([qemu, *machine, "-smp", "4", "-m", "256M",
                "-accel", "tcg,tb-size=4,thread=single", "-nic", "none", "-display", "none",
                "-monitor", "none", "-serial", "stdio", "-no-reboot",
                *(["-icount", "shift=3,align=off,sleep=off"] if args.no_usb_bus else usb),
                "-kernel", str(kernel), "-dtb", str(args.dtb), "-initrd", str(init),
                "-append", "console=ttyS0,115200 earlyprintk panic=1 rdinit=/init "
                + ("mem=40M cma=2M " if args.no_usb_bus else "mem=48M cma=8M ")
                # With loglevel 7 driver registration printks can split PID 1
                # verdict lines on PREEMPT_RT. Keep exact line comparisons.
                + "mem=6M@0x48000000 maxcpus=1 loglevel=4 initcall_blacklist=sunxi_sid_driver_init" +
                (" SA_QA_SKIP_SERIAL=1" if args.no_usb_bus else "")], environment,
                deadline=660 if args.file_ram else 240)
        finally:
            stop.set()
            if not args.no_usb_bus:
                thread.join(timeout=2)
    lines = {line.strip() for line in text.splitlines()}
    if args.no_usb_bus:
        if "SKIP usb-serial reason=no-emulated-usb-bus" not in lines:
            raise RuntimeError("guest did not acknowledge unavailable USB bus")
    elif evidence != ["SA-USB-TX"] or "PASS usb-serial" not in lines:
        raise RuntimeError("missing USB round trip")
    if (f"BUILD_ID {identity}" not in lines or
            f"KERNEL {version} armv7l" not in lines or
            failed_log(text)):
        raise RuntimeError("guest identity, USB or runtime failed")
    if version == LEGACY:
        if ("RADIO_QEMU_FAILED" not in lines or "Mesh Crypto functions unavailable" not in text or
                any(f"PASS {name}" not in lines for name in ("identity", "usb-drivers", "unload")) or
                any(f"FAIL {name} status=" not in text for name in ("ikconfig", "hci", "ip", "mesh"))):
            raise RuntimeError("negative control differed")
        print("NEGATIVE_CONTROL_CONFIRMED")
        return
    absent = missing_results(text, version, identity, (Path(name).stem for name in MODULES),
                             no_usb_bus=args.no_usb_bus)
    if absent:
        raise RuntimeError(f"incomplete guest: {absent}")
    print("RADIO_LOW_RAM_NO_USB_BUS_OK" if args.no_usb_bus else "RADIO_LOW_RAM_GUEST_OK")


if __name__ == "__main__":
    main()
