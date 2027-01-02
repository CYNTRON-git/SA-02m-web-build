"""Run a single explicitly bound RCP. CPC IPC never leaves the private mount namespace."""
from contextlib import ExitStack
import grp
import hashlib
import json
import os
from pathlib import Path
import pty
import selectors
import signal
import socket
import stat
import subprocess
import time
import tty

from multipan import (AGENT, BUS_ERRORS, INSTANCE, OT_URL, PROFILE, READY, RUNTIME,
                      ZB_URL, document, require, validate, validate_lan)
from multipan_bundle import LAYERS

ROOT = Path(AGENT).parent
OT_SOCKET = Path("/run/openthread-wpan0.sock")
CPC_SOCKET = Path("/dev/shm/cpcd") / INSTANCE / "ctrl.cpcd.sock"
MDNS_SOCKET = Path("/run/mdnsd")
DATA = Path("/var/lib/thread")
FILES = {name: sha for _, _, layer in LAYERS for _, name, sha in layer}
PROGRAMS = {"otbr-agent", "mdnsd", "zigbeed", "cpcd"}


def verified(root=ROOT):
    try:
        if root.resolve() != root or set(p.name for p in root.iterdir()) != FILES.keys():
            return False
        for name in ("", *FILES):
            path = root / name
            info = path.lstat()
            require(not info.st_uid and not info.st_mode & 0o022)
            if not name:
                continue
            require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and
                    info.st_size <= 8 * 1024 * 1024 and
                    (name not in PROGRAMS or info.st_mode & stat.S_IXUSR))
            with path.open("rb") as f:
                require(hashlib.file_digest(f, "sha256").hexdigest() == FILES[name])
        return True
    except BUS_ERRORS:
        return False


def config(template, profile):
    validate(profile)
    require(profile["mode"] == "multipan")
    for key, value in dict(device=profile["serial"], baudrate=str(profile["baud"]),
                           flow_control="false", cpcd_trace="false").items():
        token = "{{ ." + key + " }}"
        require(template.count(token) == 1)
        template = template.replace(token, value)
    require("{{" not in template)
    return template


def programs(lan, interface):
    return [
        ([str(ROOT / "cpcd"), "-c", str(RUNTIME / "cpcd.conf")], CPC_SOCKET),
        ([str(ROOT / "mdnsd"), "-debug"], MDNS_SOCKET),
        ([str(ROOT / "zigbeed"), "--radio-url", ZB_URL, "--ezsp-interface", interface], None),
        ([AGENT, "-I", "wpan0", "-B", lan, "--auto-attach=0",
          "--rest-listen-address", "::1", "--rest-listen-port", "0", OT_URL], OT_SOCKET),
    ]


def terminate(child):
    if child.poll() is None:
        child.terminate()
        try:
            child.wait(timeout=2)
        except subprocess.TimeoutExpired:
            child.kill()
            child.wait(timeout=2)


def spawn(stack, argv, state, combined):
    env = {"LANG":"C", "PATH":"/usr/sbin:/usr/bin:/sbin:/bin"}
    if combined:
        env["LD_LIBRARY_PATH"] = str(ROOT)
    child = subprocess.Popen(argv, cwd=state, env=env, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                             close_fds=True, umask=0o117)
    stack.callback(terminate, child)
    return child


class Relay:
    """Two raw PTYs, bounded buffers, no listener or third-party serial broker."""
    def __init__(self, stack, group):
        self.names = []
        self.io = stack.enter_context(selectors.DefaultSelector())
        self.send = {}
        for i in range(2):
            master, slave = pty.openpty()
            for fd in (master, slave):
                stack.callback(os.close, fd)
            tty.setraw(slave)
            os.set_blocking(master, False)
            self.names.append(os.ttyname(slave))
            if i == 1:
                os.fchown(slave, os.geteuid(), group)
            os.fchmod(slave, 0o660 if i else 0o600)
            self.send[master] = bytearray()
            self.io.register(master, selectors.EVENT_READ)
        a,b = self.send
        self.peer = {a:b,b:a}

    def update(self, fd):
        events = selectors.EVENT_READ
        if self.send[fd]:
            events |= selectors.EVENT_WRITE
        self.io.modify(fd, events)

    def pump(self, seconds):
        for key, events in self.io.select(seconds):
            fd = key.fd
            if events & selectors.EVENT_READ:
                data = os.read(fd, 4096)
                dst = self.peer[fd]
                require(data and len(self.send[dst]) + len(data) <= 65536, "busy")
                self.send[dst].extend(data)
                self.update(dst)
            if events & selectors.EVENT_WRITE:
                try:
                    sent = os.write(fd, self.send[fd])
                except BlockingIOError:
                    continue
                require(sent > 0, "unavailable")
                del self.send[fd][:sent]
                self.update(fd)


def wait_socket(target, children, pump, check, timeout=24):
    deadline = time.monotonic() + timeout
    while True:
        require(all(proc.poll() is None for proc in children), "dependencies")
        if target is None:
            return
        if target.is_socket():
            st = target.lstat()
            require(stat.S_ISSOCK(st.st_mode) and st.st_uid == 0, "conflict")
            return
        require(time.monotonic() < deadline, "unavailable")
        check()
        pump(.25)


def bind_state(location, uid):
    # The iHost OTBR binary stores its data under a fixed path. Refuse to
    # merge a second adapter's keys or reuse an existing foreign directory.
    st = location.lstat()
    require(stat.S_ISDIR(st.st_mode) and not st.st_uid and not st.st_mode & 0o077, "permission")
    marker = location / ".owner"
    if not marker.exists():
        require(not any(location.iterdir()), "conflict")
        with marker.open("x", encoding="ascii") as f:
            f.write(uid)
            f.flush()
            os.fsync(f.fileno())
    require(not marker.is_symlink() and marker.read_text() == uid, "conflict")


def publish(profile, radio, agent, endpoint):
    proof = dict(id=profile["id"], serial=profile["serial"], generation=radio["generation"],
                 pid=agent.pid, pty=endpoint)
    part = READY.with_suffix(".part")
    with part.open("x") as f:
        os.fchmod(f.fileno(), 0o640)
        json.dump(proof, f)
    part.replace(READY)


def supervise(profile, radio, argv, scanner):
    from network import stable_port
    state = Path(argv[-2])
    combined = profile.get("mode") == "multipan"
    stopping = False

    def stop(*_):
        nonlocal stopping
        stopping = True

    signal.signal(signal.SIGTERM, stop)
    signal.signal(signal.SIGINT, stop)
    last_check = -10.
    index = socket.if_nametoindex(profile["lan"])

    def check():
        nonlocal last_check
        require(not stopping, "unavailable")
        now = time.monotonic()
        if now - last_check < 1:
            return
        last_check = now
        require(document(PROFILE) == profile and radio in scanner() and
                stable_port(radio) == profile["serial"], "identity")
        require(socket.if_nametoindex(profile["lan"]) == index, "conflict")
        validate_lan(profile["lan"])

    with ExitStack() as stack:
        children = []
        check()
        require(not OT_SOCKET.exists() and not OT_SOCKET.is_symlink() and
                not Path("/sys/class/net/wpan0").exists(), "busy")
        if combined:
            require(verified(), "dependencies")
            require(not MDNS_SOCKET.exists() and not CPC_SOCKET.exists(), "busy")
            require(Path("/usr/local/etc/zigbeed.conf").is_file() and
                    os.path.samefile(ROOT/"zigbeed.conf", "/usr/local/etc/zigbeed.conf") and
                    os.path.samefile(DATA, "/var/lib/sa02m-thread-cpc"), "dependencies")
            bind_state(DATA, profile["id"])
            text = config((ROOT/"cpcd.conf.in").read_text(), profile)
            with (RUNTIME / "cpcd.conf").open("x") as f:
                f.write(text)
            group = grp.getgrnam("sa02m-radio").gr_gid
            relay = Relay(stack, group)
            pipeline, pump = programs(profile["lan"], relay.names[0]), relay.pump
        else:
            pipeline, pump = [(argv, OT_SOCKET)], time.sleep
        for args, endpoint in pipeline:
            check()
            children.append(spawn(stack, args, state, combined))
            wait_socket(endpoint, children, pump, check)
        if combined:
            os.chown(OT_SOCKET, 0, group, follow_symlinks=False)
            os.chmod(OT_SOCKET, 0o660)
            publish(profile, radio, children[-1], relay.names[1])
            stack.callback(READY.unlink, missing_ok=True)
        while not stopping:
            check()
            require(all(p.poll() is None for p in children), "dependencies")
            pump(.25)
