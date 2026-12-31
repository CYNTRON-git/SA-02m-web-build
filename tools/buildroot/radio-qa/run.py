#!/usr/bin/env python3
"""Build a disposable initramfs and boot one exact SA-02m radio kernel in QEMU."""
import argparse
import hashlib
from pathlib import Path
import re
import shutil
import socket
import subprocess
import tarfile
import tempfile
import threading
from graphlib import TopologicalSorter

HERE = Path(__file__).resolve().parent
IMAGE = "sha256:9af56be350d47f08b71df02abac56118fdc3bfa886adc26c64eb612fb3d50e7a"
MACHINES = {"rt": "6.1.193-rt72-sa02m-radio2", "smp": "6.1.193-sa02m-radio2-smp"}
CONTROL = {k: v.replace("radio2", "radio1") for k, v in MACHINES.items()}
MODULES = {"usbserial.ko", "usb_wwan.ko", "option.ko", "cdc-acm.ko", "cp210x.ko",
           "ch341.ko", "ftdi_sio.ko"}
CHECKS = ("identity", "ikconfig", "limits", "usb-drivers", "usb-serial", "hci", "ip", "mesh", "unload")


def failed_log(text):
    return bool(re.search(r"Kernel panic|Oops:|\bBUG:|Out of memory|DMA timeout", text))


def required_lines(release, build_id, modules, *, no_usb_bus=False, extended=False):
    lines = {
        f"BUILD_ID {build_id}", f"KERNEL {release} armv7l",
        "HCI_SOCKET_OK btusb", "HCI_UART_ROUNDTRIP_OK read-local-version",
        "LINK_LOCAL_OK fe80::135", "MDNS_IPV6_LOOP_OK ff02::fb:5353 _matter._tcp.local",
        "MDNS_IPV4_MEMBERSHIP_OK 224.0.0.251", "bluetooth-meshd [options]",
        "MESH_HELP_OK", "MESH_DBUS_OK org.bluez.mesh.Network1 io=unit",
        "CGROUP_READBACK /cg/qa/pids.max=16",
    }
    if no_usb_bus:
        lines.update({"SKIP usb-serial reason=no-emulated-usb-bus", "RADIO_QEMU_NO_USB_BUS_OK"})
    else:
        lines.add("RADIO_QEMU_OK")
    lines.update(f"PASS {name}" for name in CHECKS if not (no_usb_bus and name == "usb-serial"))
    if release in MACHINES.values():
        lines.update({"CGROUP2_LIMITS_OK", "CGROUP_READBACK /cg/qa/memory.max=33554432",
                      "CGROUP_READBACK /cg/qa/cpu.max=50000 100000"})
    elif release in CONTROL.values():
        lines.add("CGROUP2_NO_LIMITS_CONTROL")
    else:
        raise ValueError("unsupported guest release")
    for name in modules:
        lines.update({f"LOAD_OK {name}", f"UNLOAD_OK {name.replace('-', '_')}"})
    if extended:
        lines.update({
            "MESH_CFGTEST result_exit=1 total=5 passed=5 failed=0 not_run=0", "MESH_CFGTEST_OK",
            "THREAD_VERSIONS_OK wpan0 OPENTHREAD/48b630210ceb POSIX SIMULATION",
            "THREAD_VERSIONS_OK wpan1 OPENTHREAD/48b630210ceb POSIX SIMULATION",
            "THREAD_RNG_READY", "THREAD_SPINEL_READY wpan0", "THREAD_LEADER_OK wpan0 channel=15",
            "THREAD_DISCOVERY_OK wpan1 received SA-QA on channel 15",
            "THREAD_ATTACHED_OK wpan1 to wpan0", "THREAD_ICMPV6_OK wpan1 to wpan0 link-local",
            "THREAD_ICMPV6_OK wpan0 to wpan1 link-local", "THREAD_PAIR_STOPPED", "PASS openthread",
        })
    return lines


def missing_results(text, *args, **kwargs):
    lines = {line.strip() for line in text.splitlines()}
    missing = required_lines(*args, **kwargs) - lines
    if re.search(r"RADIO_QEMU_FAILED|Mesh Crypto functions unavailable|^FAIL |^ERROR ", text, re.MULTILINE):
        missing.add("no guest failures")
    return sorted(missing)


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def checked_copy(src, dst, expected):
    if not src.is_file() or digest(src) != expected:
        raise ValueError(f"missing or mismatched {src}")
    shutil.copyfile(src, dst / src.name)


def checked_runtime(root, inputs, package_name):
    """Only regular armhf runtime files explicitly covered by the capture list."""
    for suffix in (".tar", ".sha256"):
        path = root / (package_name + suffix)
        if not path.is_file() or path.stat().st_size > 16 * 1024 * 1024:
            raise ValueError("invalid runtime archive size")
        shutil.copyfile(path, inputs / path.name)
    expected = {}
    for line in (inputs / (package_name + ".sha256")).read_text().splitlines():
        digest_string, name = line.split()
        if not re.fullmatch("[0-9a-f]{64}", digest_string) or name in expected:
            raise ValueError("invalid runtime manifest")
        expected[name] = digest_string
    if not 0 < len(expected) <= 64:
        raise ValueError("unexpected runtime entry count")
    with tarfile.open(inputs / (package_name + ".tar"), "r:") as archive:
        for entry in archive:
            if (not entry.isfile() or entry.name not in expected or
                    not 0 < entry.size <= 6 * 1024 * 1024 or
                    not re.fullmatch(r"usr/bin/dbus-(?:daemon|send)|lib/ld-linux-armhf[.]so[.]3|"
                                     r"lib/arm-linux-gnueabihf/lib[a-zA-Z0-9.+_-]+[.]so[.][0-9]+", entry.name)):
                raise ValueError(f"unexpected runtime entry {entry.name}")
            if hashlib.sha256(archive.extractfile(entry).read()).hexdigest() != expected.pop(entry.name):
                raise ValueError(f"corrupt runtime entry {entry.name}")
    if expected:
        raise ValueError("missing runtime entries")


def docker(*args):
    return subprocess.run(["docker", *args], check=True, stdout=subprocess.PIPE, text=True).stdout.strip()


def add_openthread(inputs, runtime, host, simulation):
    for src, programs, lock in (
            (host, ("ot-daemon", "ot-ctl"), HERE.parent / "radio-lts/thread/output.sha256"),
            (simulation, ("ot-rcp",), HERE / "rcp.sha256")):
        if (src / "SHA256SUMS").read_bytes() != lock.read_bytes():
            raise ValueError(f"unexpected Thread build manifest {src}")
        sums = {name: h for h, name in (line.split() for line in
                                       (src / "SHA256SUMS").read_text().splitlines())}
        for name in programs:
            checked_copy(src / name, inputs, sums[name])
    checked_runtime(runtime, inputs, "thread-libs")


def modules_for_guest(path, release, inputs, all_usb):
    # The guest has no modprobe. Follow the packaged dependency graph, including
    # dependencies of USB modules outside drivers/usb (e.g. ALSA PCM helpers).
    prefix = f"lib/modules/{release}/"
    with tarfile.open(path, "r:gz") as archive:
        index = {}
        for entry in archive:
            if not entry.name.endswith((".ko", "/modules.dep")):
                continue
            name = entry.name.removeprefix(prefix)
            if (entry.name == name or name in index or not entry.isfile() or ".." in Path(name).parts
                    or not 0 < entry.size <= 4*1024*1024):
                raise ValueError(f"bad module archive entry {entry.name}")
            index[name] = entry
        graph = {}
        for line in archive.extractfile(index["modules.dep"]).read().decode().splitlines():
            item, deps = line.split(":", 1)
            if item in graph:
                raise ValueError(f"duplicate module {item}")
            graph[item] = deps.split()
        candidates = {name for name in index if name.endswith(".ko") and "/usb/" in name}
        if not all_usb:
            candidates = {name for name in candidates if Path(name).name in MODULES
                          and name.startswith("kernel/drivers/usb/")}
        if MODULES - {Path(item).name for item in candidates}:
            raise ValueError("missing serial or modem modules")
        selected = set()
        pending = list(candidates)
        while pending:
            node = pending.pop()
            if node not in selected:
                selected.add(node)
                pending.extend(graph[node])
        order = TopologicalSorter({node: graph[node] for node in sorted(selected)})
        if len(selected) > 64:
            raise ValueError("guest module budget exceeded")
        names = []
        for item in order.static_order():
            base = Path(item).stem
            if base in names or not re.fullmatch("[a-zA-Z0-9_-]{1,62}", base):
                raise ValueError("ambiguous or invalid module name")
            names.append(base)
            (inputs / (base + ".ko")).write_bytes(archive.extractfile(index[item]).read())
        (inputs / "modules.h").write_text("".join(f'"{name}",\n' for name in names))
        return names


def package(profile, kernel, bluez, runtime, output, thread_host=None, thread_rcp=None, control=False, all_usb=False):
    release = (CONTROL if control else MACHINES)[profile]
    image = kernel / "zImage"
    modules = kernel / f"modules-{release}.tar.gz"
    hashes = {name: h for h, name in (line.split() for line in
                                     (kernel / "SHA256SUMS").read_text().splitlines())}
    for item in ("release", "kernel.config", "build-id.txt", image.name, modules.name):
        if digest(kernel / item) != hashes[item]:
            raise ValueError(f"kernel artifact mismatch: {item}")
    if (kernel / "release").read_text().strip() != release:
        raise ValueError("kernel release mismatch")
    build_id = (kernel / "build-id.txt").read_text().split()[-1]
    if not re.fullmatch("[0-9a-f]{40}", build_id):
        raise ValueError("missing build ID")

    lock = HERE.parents[2] / "opt/sa02m-radio/linux-armhf.lock"
    with tempfile.TemporaryDirectory(dir=output) as temp:
        inputs = Path(temp)
        checked_copy(kernel / "kernel.config", inputs, hashes["kernel.config"])
        for entry in lock.read_text().splitlines():
            h, url = entry.split()
            name = url.split("/")[-1]
            if name.startswith(("bluez-meshd_", "libell0_")) and name.endswith("_armhf.deb"):
                checked_copy(bluez / name, inputs, h)
        checked_runtime(runtime, inputs, "runtime")
        if thread_host and thread_rcp:
            add_openthread(inputs, runtime, thread_host, thread_rcp)
        names = modules_for_guest(modules, release, inputs, all_usb)
        (output / "modules.txt").write_text("\n".join(names) + "\n")
        (output / "inputs.sha256").write_text("".join(
            f"{digest(p)}  {p.name}\n" for p in sorted(inputs.iterdir())))
        docker("volume", "inspect", "cyntron-sa-bsp-work")
        cid = docker("create", "--platform", "linux/amd64", "--network", "none",
                     "--cpus", "1", "--memory", "512m",
                     "-v", "cyntron-sa-bsp-work:/work:ro", IMAGE,
                     "bash", "/scripts/initramfs.sh", profile, release, build_id)
        try:
            docker("cp", str(inputs), f"{cid}:/inputs")
            docker("cp", str(HERE), f"{cid}:/scripts")
            (output / "build.log").write_text(docker("start", "-a", cid))
            if docker("inspect", "--format", "{{.State.ExitCode}}", cid) != "0":
                raise RuntimeError("initramfs failed")
            docker("cp", f"{cid}:/test.cpio.gz", str(output / "test.cpio.gz"))
        finally:
            docker("rm", "-f", cid)
    return build_id


def echo(server, stop, evidence):
    server.settimeout(.25)
    while not stop.is_set():
        try:
            client, _ = server.accept()
            break
        except socket.timeout:
            continue
    else:
        return
    with client:
        client.settimeout(.25)
        payload = b""
        while not stop.is_set():
            try:
                more = client.recv(128)
            except socket.timeout:
                continue
            if not more:
                return
            payload += more
            if payload == b"SA-USB-TX\n":
                evidence.append(payload.decode().strip())
                client.sendall(b"SA-USB-RX\n")
            elif not b"SA-USB-TX\n".startswith(payload):
                return


def cli_transcript(text):
    allowed = {"version", "rcp version", "ifconfig", "state", "networkname", "channel",
               "neighbor table", "discover", "dataset active -ns"}
    body = bytearray()
    seen = set()
    for record in text.splitlines():
        if not record.startswith("THREAD_TRACE "):
            continue
        frame = re.fullmatch(r"THREAD_TRACE (wpan[01]) ([a-z0-9 -]+) hex=([a-f0-9]{2,8190})", record)
        if not frame or frame[2] not in allowed:
            raise ValueError("unrecognized Thread trace")
        device, command = frame[1], frame[2]
        data = bytes.fromhex(frame[3])
        if not data.endswith(b"Done\r\n"):
            raise ValueError("incomplete Thread trace")
        fields = [row for row in data.splitlines() if row.startswith((b"Network Key:", b"PSKc:"))]
        expected = [b"Network Key: [Redacted]", b"PSKc: [Redacted]"] if command == "dataset active -ns" else []
        if sorted(fields) != expected:
            raise ValueError("invalid Thread redaction")
        seen.add((device, command))
        body += f"--- ot-ctl -I {device} {command} ---\n".encode() + data + b"\n"
    if not {("wpan0", "version"), ("wpan1", "version"), ("wpan1", "discover"),
            ("wpan0", "dataset active -ns"), ("wpan1", "dataset active -ns")} <= seen:
        raise ValueError("missing CLI transcript")
    return bytes(body)


def boot(kernel, dtb, output, release, build_id, thread_qa=False, trace=False):
    log = output / "qemu.log"
    evidence = []
    extra = (["-accel", "tcg,tb-size=32,thread=single", "-icount", "shift=1,align=off,sleep=off"]
             if thread_qa else [])
    bootargs = "console=ttyS0,115200 earlyprintk panic=1 rdinit=/init loglevel=4"
    if thread_qa:
        bootargs += " mem=88M mem=8M@0x48000000 cma=8M maxcpus=1 initcall_blacklist=sunxi_sid_driver_init,sun8i_ce_driver_init"
    if trace:
        bootargs += " SA_QA_TRACE_CLI=1"
    with tempfile.TemporaryDirectory(dir="/tmp", prefix="sa-usb-") as tmp, \
            socket.socket(socket.AF_UNIX) as server, log.open("wb") as stream:
        link = str(Path(tmp) / "uart")
        server.bind(link)
        server.listen(1)
        stop = threading.Event()
        thread = threading.Thread(target=echo, args=(server, stop, evidence))
        thread.start()
        try:
            run = subprocess.run([
                "qemu-system-arm", "-machine", "bpim2u", "-smp", "4", "-m", "256M" if thread_qa else "1024M", *extra,
                "-nic", "none", "-display", "none", "-monitor", "none", "-serial", "stdio",
                "-chardev", f"socket,id=uart,path={link}", "-device",
                "usb-serial,bus=usb-bus.0,chardev=uart,serial=QEMU-SA02M,always-plugged=on",
                "-no-reboot", "-kernel", str(kernel / "zImage"), "-dtb", str(dtb),
                "-initrd", str(output / "test.cpio.gz"), "-append",
                bootargs],
                stdout=stream, stderr=subprocess.STDOUT, timeout=100)
        finally:
            stop.set()
            thread.join(timeout=2)
    text = log.read_text(errors="replace")
    if trace:
        (output / "thread-transcript.txt").write_bytes(cli_transcript(text))
    absent = missing_results(text, release, build_id, (output / "modules.txt").read_text().splitlines(),
                             extended=thread_qa)
    if run.returncode != 0 or absent or evidence != ["SA-USB-TX"] or failed_log(text):
        raise RuntimeError(f"QEMU {run.returncode}, missing: {absent}, FTDI: {evidence}; see {log}")
    print(f"PASS {release} {build_id} USB/HCI, multicast, BlueZ Mesh")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("profile", choices=MACHINES)
    for key in ("kernel", "dtb", "bluez", "runtime", "output"):
        parser.add_argument(key, type=Path)
    parser.add_argument("--control", action="store_true", help="expect radio1 without memory.max and cpu.max")
    parser.add_argument("--all-usb", action="store_true", help="include USB network and audio drivers")
    parser.add_argument("--thread-transcript", action="store_true", help="capture allowlisted CLI output")
    parser.add_argument("--thread-host", type=Path)
    parser.add_argument("--thread-rcp", type=Path)
    args = parser.parse_args()
    if args.thread_transcript and not args.thread_host:
        parser.error("--thread-transcript needs a Thread trial")
    if bool(args.thread_host) != bool(args.thread_rcp):
        parser.error("pass both Thread directories or neither")
    args.output.mkdir(parents=True, exist_ok=False)
    identity = package(args.profile, args.kernel, args.bluez, args.runtime, args.output,
                       args.thread_host, args.thread_rcp, args.control, args.all_usb)
    target = CONTROL if args.control else MACHINES
    boot(args.kernel, args.dtb, args.output, target[args.profile], identity, bool(args.thread_host), args.thread_transcript)
    files = [args.dtb, args.kernel / "zImage", args.kernel / "SHA256SUMS",
             args.output / "test.cpio.gz", args.output / "qemu.log", args.output / "inputs.sha256", args.output / "modules.txt"]
    if args.thread_transcript:
        files.append(args.output / "thread-transcript.txt")
    (args.output / "evidence.sha256").write_text("".join(
        f"{digest(p)}  {p.name}\n" for p in files))


if __name__ == "__main__":
    main()
