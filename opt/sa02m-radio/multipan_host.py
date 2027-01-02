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
import tempfile
import time
import tty

from multipan import (AGENT, BUS_ERRORS, INSTANCE, OT_URL, PROFILE, READY, RUNTIME,
                      ZB_URL, document, require, validate, validate_lan)
from multipan_bundle import LAYERS

ROOT = Path(AGENT).parent
OT_SOCKET = Path("/run/openthread-wpan0.sock")
CPC_SOCKET = Path("/dev/shm/cpcd") / INSTANCE / "ctrl.cpcd.sock"
MDNS_SOCKET = Path("/var/run/mdnsd")
SOCKET_OWNER = RUNTIME / "socket-owner.json"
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


def owns_tun(pid, name):
    # Linux TUN exposes the bound interface in this descriptor's fdinfo.
    # No reliance on default interface names or command-line substrings.
    for fd in (Path("/proc")/str(pid)/"fdinfo").iterdir():
        try:
            if any(line.split()==["iff:",name] for line in fd.read_text().splitlines()):
                return True
        except FileNotFoundError:
            continue
    return False


def tunnel_ipv6(proc, name="wpan0"):
    require(name in ("wpan0","wpan1") and proc.poll() is None, "identity")
    idx = socket.if_nametoindex(name)
    def verify():
        require(proc.poll() is None and owns_tun(proc.pid,name) and
                socket.if_nametoindex(name)==idx,"identity")
    verify()
    root=Path("/proc/sys/net/ipv6/conf")/name
    if (root/"disable_ipv6").read_text().strip()=="1":
        # Never touch all/default. Only our daemon's new, ephemeral TUN.
        directory=os.open(root,os.O_DIRECTORY|os.O_NOFOLLOW|os.O_RDONLY)
        try:
            for setting,value in (("accept_ra","0"),("accept_redirects","0"),
                                  ("autoconf","0"),("router_solicitations","0"),("disable_ipv6","0")):
                verify()
                with os.fdopen(os.open(setting,os.O_WRONLY|os.O_NOFOLLOW,dir_fd=directory),"w") as stream:
                    stream.write(value+"\n")
                verify()
                require((root/setting).read_text().strip()==value,"conflict")
        finally:
            os.close(directory)
    return idx


def owned_socket(path, pid):
    st=path.lstat()
    require(stat.S_ISSOCK(st.st_mode) and st.st_uid==0,"identity")
    # Confirm the exact UNIX listener belongs to the launched process.
    rows = (line.split() for line in Path("/proc/net/unix").read_text(errors="replace").splitlines())
    owners={row[6] for row in rows if len(row)==8 and row[7]==str(path) and row[3]=="00010000"}
    require(len(owners)==1,"identity")
    expected="socket:["+next(iter(owners))+"]"
    for fd in (Path("/proc")/str(pid)/"fd").iterdir():
        try:
            if os.readlink(fd)==expected:
                return st.st_dev,st.st_ino
        except FileNotFoundError:
            continue
    raise ValueError("identity")


def cleanup_sockets(owned):
    for path,identity in owned.items():
        try:
            st=path.lstat()
            if (stat.S_ISSOCK(st.st_mode) and not st.st_uid and
                    (st.st_dev,st.st_ino)==identity and not any(
                    line.split()[-1]==str(path) for line in Path("/proc/net/unix").read_text(errors="replace").splitlines()
                    if line.strip())):
                path.unlink()
        except FileNotFoundError:
            pass


def register_socket(owned, path, child, pump):
    # bind(2) publishes the inode before listen(2), and an accepted client
    # adds another socket with the same name. Match the actual listener.
    deadline = time.monotonic()+2
    while True:
        require(child.poll() is None, "dependencies")
        try:
            owned[path] = owned_socket(path,child.pid)
            break
        except (FileNotFoundError,ValueError):
            if time.monotonic() >= deadline:
                raise
            pump(.05)
    stage = SOCKET_OWNER.with_suffix(".new")
    with stage.open("x") as file:
        os.fchmod(file.fileno(),0o600)
        json.dump({str(path):identity for path,identity in owned.items()},file)
    stage.replace(SOCKET_OWNER)


def cleanup_after_kill():
    # systemd invokes this only after the service's process group has exited.
    try:
        saved=document(SOCKET_OWNER)
    except FileNotFoundError:
        return
    require(saved and set(saved)<={str(OT_SOCKET),str(MDNS_SOCKET)}, "identity")
    require(all(type(v) is list and len(v)==2 and all(type(n) is int and n>=0 for n in v)
                for v in saved.values()),"identity")
    cleanup_sockets({Path(path):tuple(identity) for path,identity in saved.items()})
    SOCKET_OWNER.unlink(missing_ok=True)


def publish_tunnel(index, group, folder=RUNTIME):
    require(type(index) is int and index>0, "identity")
    target=folder/"tunnel-ready"
    with tempfile.NamedTemporaryFile(dir=folder, delete=False, prefix=".tunnel.") as f:
        part=Path(f.name)
        try:
            f.write(str(index).encode("ascii"))
            f.flush()
            # The service starts as root:sa02m-radio with a private umask.
            # Never expose partially written or world-readable readiness.
            if os.fstat(f.fileno()).st_gid != group:
                os.fchown(f.fileno(),-1,group)
            os.fchmod(f.fileno(),0o640)
            os.fsync(f.fileno())
            part.replace(target)
        finally:
            part.unlink(missing_ok=True)
    return target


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
        sockets = {}
        stack.callback(SOCKET_OWNER.unlink,missing_ok=True)
        stack.callback(cleanup_sockets,sockets)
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
            if endpoint in (OT_SOCKET,MDNS_SOCKET):
                register_socket(sockets,endpoint,children[-1],pump)
        tunnel_index=tunnel_ipv6(children[-1])
        if combined:
            os.chown(OT_SOCKET, 0, group, follow_symlinks=False)
            os.chmod(OT_SOCKET, 0o660)
            publish(profile, radio, children[-1], relay.names[1])
            stack.callback(READY.unlink, missing_ok=True)
        started=publish_tunnel(tunnel_index,grp.getgrnam("sa02m-radio").gr_gid)
        stack.callback(started.unlink,missing_ok=True)
        while not stopping:
            check()
            require(all(p.poll() is None for p in children), "dependencies")
            require(socket.if_nametoindex("wpan0")==tunnel_index, "identity")
            pump(.25)
