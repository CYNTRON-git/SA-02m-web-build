"""Thread via a dedicated OpenThread CLI FTD or a local, bound OTBR daemon."""
import asyncio
import contextlib
import errno
import fcntl
import math
import os
from pathlib import Path
import re
import socket
import stat
import struct
import termios
import time
import tty

from network import Refusal, stable_port

DAEMON_SOCKET = Path("/run/openthread-wpan0.sock")
TUNNEL = Path("/run/sa02m-thread")
COMMANDS = frozenset(("version", "state", "networkname", "channel", "panid",
                      "neighbor table", "discover", "ifconfig", "ifconfig up", "ifconfig down",
                      "dataset active -ns", "thread start", "thread stop"))
ATTACHED = {"leader", "router", "child"}
ROLES = ATTACHED | {"disabled", "detached"}
MAX_ROWS = 128
BOUND = 64 * 1024
SCAN_TIMEOUT = 10
WATCH_INTERVAL = 30


def _number(text, minimum, maximum):
    if not re.fullmatch(r"-?[0-9]{1,5}", text):
        raise ValueError
    value = int(text)
    if not minimum <= value <= maximum:
        raise ValueError
    return value


def _hex(text, digits):
    if len(text) != digits or not re.fullmatch("[0-9a-fA-F]+", text):
        raise ValueError
    return text.lower()


def _name(text):
    if not text or len(text.encode("utf-8")) > 16 or not text.isprintable():
        raise ValueError
    return text


def _rows(lines, networks):
    """Parse MLE Discovery replies and neighbor table entries; ignore other CLI output."""
    result = {}
    for line in lines:
        if not line.startswith("|") or not line.endswith("|"):
            continue
        parts = [column.strip() for column in line[1:-1].split("|")]
        try:
            if networks:
                # The current CLI dropped the legacy "J" (joinable) column.
                if len(parts) == 8 and parts[0] in ("0", "1"):
                    parts = parts[1:]
                if len(parts) != 7:
                    continue
                name, extended, pan, address, channel, rssi, lqi = parts
                key = "th_p_" + _hex(extended, 16)
                _hex(address, 16)
                channel = _number(channel, 11, 26)
                rssi = _number(rssi, -128, 20)
                lqi = _number(lqi, 0, 255)
                item = dict(id=key, name=_name(name), model="Thread", channel=channel, rssi=rssi,
                            online=True, details=f"PAN {_hex(pan, 4)} · XPAN {extended} · LQI {lqi}")
                if key in result and result[key]["rssi"] >= rssi:
                    continue
            else:
                if len(parts) not in (10, 11) or parts[0] not in ("C", "R"):
                    continue
                address = _hex(parts[9], 16)
                if not re.fullmatch(r"0x[0-9a-fA-F]{4}", parts[1]):
                    continue
                key = "th_n_" + address
                lqi = _number(parts[5], 0, 3)
                item = dict(id=key, name=address, model="Router" if parts[0] == "R" else "Child",
                            online=True, details=f"RLOC16 {parts[1]} · LQ {lqi}")
                if parts[4] not in ("-", "127"):
                    item["rssi"] = _number(parts[4], -128, 20)
        except ValueError:
            continue
        result[key] = item
        if len(result) >= MAX_ROWS:
            break
    return list(result.values())


def _verify_agent(args, path, exclusive=False):
    # A generic wpan0 daemon can belong to a second border router. Require the
    # persistent path in the command line of the actual UNIX socket peer.
    if not args or Path(args[0]).name not in {"otbr-agent", "ot-daemon"}:
        raise Refusal("mismatch")
    radios = [arg.partition("?") for arg in args[1:] if arg.startswith("spinel+")]
    if (len(radios) != 1 or radios[0][0] != "spinel+hdlc+uart://" + path
            or exclusive and "uart-exclusive" not in radios[0][2].split("&")):
        raise Refusal("mismatch")


def _ticket(path, owner=0):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    except OSError:
        raise Refusal('denied') from None
    with os.fdopen(fd,'rb') as f:
        info = os.fstat(fd)
        if (not stat.S_ISREG(info.st_mode) or info.st_uid!=owner or info.st_nlink!=1
                or info.st_mode & 0o022 or info.st_size>32):
            raise Refusal('denied')
        return f.read(33)


def _tunnel_ready(adapter, owner=0):
    """Externally managed agents use the existing peer check without a local claim."""
    root = TUNNEL
    if not root.exists():
        return None
    claim = _ticket(root/'claim',owner)
    if claim is None:
        return None
    if claim != adapter['id'].encode('ascii'):
        raise Refusal('busy')
    index = _ticket(root/'tunnel-ready',owner)
    if index is None:
        raise Refusal('dependencies')
    if not re.fullmatch(rb'[1-9][0-9]{0,9}',index):
        raise Refusal('identity')
    try:
        if socket.if_nametoindex('wpan0') == int(index):
            return int(index)
    except OSError:
        pass
    raise Refusal('dependencies')


def _peer(sock, path, exclusive):
    if not hasattr(socket, "SO_PEERCRED"):
        raise Refusal("dependencies")
    pid, uid, _ = struct.unpack("3i", sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    if uid != 0 or pid <= 1:
        raise Refusal("denied")
    args = (Path("/proc") / str(pid) / "cmdline").read_bytes().decode(errors="replace").split("\0")
    if any(arg.startswith('spinel+cpc://') for arg in args):
        from multipan import verify_peer
        if not verify_peer(pid, args, path):
            raise Refusal("mismatch")
        return
    _verify_agent(args, path, exclusive)


async def _read(fd):
    loop = asyncio.get_running_loop()
    ready = loop.create_future()

    def readable():
        if not ready.done():
            ready.set_result(None)

    loop.add_reader(fd, readable)
    try:
        while True:
            await ready
            try:
                data = os.read(fd, 4096)
            except BlockingIOError:
                ready = loop.create_future()
                continue
            if not data:
                raise ConnectionError
            return data
    finally:
        loop.remove_reader(fd)


class Channel:
    """One bounded transaction at a time. No CLI strings originate in user input."""
    def __init__(self):
        self.fd = None
        self.sock = None
        self.previous = None
        self.adapter = None
        self.path = None

    async def open(self, adapter):
        self.adapter = adapter
        if adapter["stack"] not in ("otcli", "otrcp"):
            raise Refusal("unsupported")
        path = self.path = str(stable_port(adapter))
        if adapter["stack"] == "otrcp":
            if not DAEMON_SOCKET.exists():
                raise Refusal("dependencies")
            tunnel = _tunnel_ready(adapter)
            info = DAEMON_SOCKET.lstat()
            if not stat.S_ISSOCK(info.st_mode) or info.st_uid or info.st_mode & 2:
                raise Refusal("denied")
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.setblocking(False)
            await asyncio.wait_for(asyncio.get_running_loop().sock_connect(
                self.sock, str(DAEMON_SOCKET)), 2)
            _peer(self.sock, path, adapter["variant"] in ("station", "sonoff"))
            if _tunnel_ready(adapter) != tunnel:
                raise Refusal('dependencies')
            self.fd = self.sock.fileno()
            return
        if adapter["variant"] != "nordic":
            raise Refusal("mismatch")
        self.fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
        fcntl.flock(self.fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        info = os.fstat(self.fd)
        if not stat.S_ISCHR(info.st_mode) or not os.path.samestat(info, os.stat(path)):
            raise Refusal("mismatch")
        if str(stable_port(adapter)) != path:
            raise Refusal("mismatch")
        self.previous = termios.tcgetattr(self.fd)
        tty.setraw(self.fd, termios.TCSANOW)
        settings = termios.tcgetattr(self.fd)
        settings[2] |= termios.CLOCAL | termios.CREAD
        settings[2] &= ~getattr(termios, "CRTSCTS", 0)
        settings[4] = settings[5] = termios.B115200
        termios.tcsetattr(self.fd, termios.TCSANOW, settings)
        # The Nordic CDC driver needs DTR and ignores the first 10 ms.
        try:
            fcntl.ioctl(self.fd, termios.TIOCMBIS, struct.pack("I", termios.TIOCM_DTR))
        except OSError as exc:
            if exc.errno != errno.ENOTTY:
                raise
        await asyncio.sleep(0.05)
        termios.tcflush(self.fd, termios.TCIFLUSH)

    def close(self):
        if self.sock:
            self.sock.close()
        elif self.fd is not None:
            if self.previous:
                with contextlib.suppress(OSError, termios.error):
                    termios.tcsetattr(self.fd, termios.TCSANOW, self.previous)
            os.close(self.fd)
        self.fd = self.sock = self.previous = None

    async def query(self, command):
        if self.fd is None or command not in COMMANDS:
            raise Refusal("denied")
        if command in ("thread start", "thread stop", "ifconfig up", "ifconfig down"):
            if str(stable_port(self.adapter)) != self.path:
                raise Refusal("mismatch")
        line = command.encode("ascii") + (b"\n" if self.sock else b"\r")
        if os.write(self.fd, line) != len(line):
            raise ConnectionError
        pending, result, total = b"", [], 0
        async with asyncio.timeout(SCAN_TIMEOUT if command == "discover" else 2):
            while True:
                block = await _read(self.fd)
                total += len(block)
                if total > BOUND:
                    raise ConnectionError
                pending += block
                while b"\n" in pending:
                    record, pending = pending.split(b"\n", 1)
                    row = record.decode("utf-8", errors="replace").strip().removeprefix("> ").strip()
                    if not row or row in (command, ">"):
                        continue
                    if row == "Done":
                        return result
                    if row.startswith(("Error ", "Error:")):
                        code = row.rpartition(":")[2].strip()
                        if code == "Busy":
                            raise Refusal("busy")
                        if code == "NotFound":
                            raise Refusal("not_formed")
                        if code in ("InvalidCommand", "NotImplemented", "InvalidArgs"):
                            raise Refusal("unsupported")
                        raise Refusal("failed")
                    result.append(row)


class Driver:
    def __init__(self, changed, lost):
        self.changed, self.lost = changed, lost
        self.link = Channel()
        self.lock = asyncio.Lock()
        self.watcher = None
        self.ready = False
        self.deadline = self.scan_time = 0
        self.neighbors, self.networks = [], []
        self.version = self.info = self.role = ""

    def status(self):
        now = time.monotonic()
        visible = self.networks if now - self.scan_time < 120 else []
        return dict(info=self.info, devices=self.neighbors + visible, mode="scan" if self.deadline else "",
                    seconds=max(0, math.ceil(self.deadline - now)))

    async def _one(self, command):
        values = await self.link.query(command)
        if len(values) != 1:
            raise Refusal("mismatch")
        return values[0]

    async def _refresh(self):
        role = await self._one("state")
        if role not in ROLES:
            raise Refusal("mismatch")
        info = [self.version, role]
        neighbors = []
        if role in ATTACHED:
            try:
                channel = _number(await self._one("channel"), 11, 26)
                name = _name(await self._one("networkname"))
            except ValueError:
                raise Refusal("mismatch") from None
            info.extend([name, f"CH {channel}"])
            neighbors = _rows(await self.link.query("neighbor table"), False)
            for row in neighbors:
                row["channel"] = channel
        self.role, self.neighbors, self.info = role, neighbors, " · ".join(info)
        self.changed()

    async def open(self, adapter, directory):
        try:
            await self.link.open(adapter)
            version = (await self._one("version")).partition(";")[0]
            if not re.fullmatch(r"OPENTHREAD/[A-Za-z0-9._+/-]{1,64}", version, flags=re.I):
                raise Refusal("mismatch")
            self.version = version
            await self._refresh()
        except BaseException as exc:
            self.link.close()
            if isinstance(exc, PermissionError):
                raise Refusal("denied") from None
            if isinstance(exc, BlockingIOError) or getattr(exc, "errno", None) == errno.EBUSY:
                raise Refusal("busy") from None
            if isinstance(exc, TimeoutError):
                raise Refusal("timeout") from None
            if isinstance(exc, (OSError, termios.error)):
                raise Refusal("connection") from None
            raise
        self.ready = True
        self.watcher = asyncio.create_task(self._watch())

    async def _watch(self):
        while self.ready:
            await asyncio.sleep(WATCH_INTERVAL)
            if self.lock.locked():
                continue
            try:
                await self.command({"action": "refresh"})
            except Refusal:
                if self.ready:
                    self.ready = False
                    self.lost()
                return

    async def close(self):
        self.ready = False
        if self.watcher:
            self.watcher.cancel()
            await asyncio.gather(self.watcher, return_exceptions=True)
            self.watcher = None
        self.link.close()
        self.networks, self.neighbors, self.deadline = [], [], 0

    async def _interface(self):
        state = await self._one("ifconfig")
        if state not in ("down", "up"):
            raise Refusal("mismatch")
        if state == "down":
            await self.link.query("ifconfig up")
        return state == "down"

    async def _discover(self):
        raised = await self._interface()
        self.deadline = time.monotonic() + SCAN_TIMEOUT
        self.changed()
        try:
            self.networks = _rows(await self.link.query("discover"), True)
            self.scan_time = time.monotonic()
        finally:
            self.deadline = 0
            self.changed()
            if raised:
                await self.link.query("ifconfig down")

    async def _attach(self):
        if await self._one("state") == "disabled":
            # Ask only for the explicitly redacted operational dataset.
            fields = {line.partition(":")[0] for line in await self.link.query("dataset active -ns")}
            if not {"Active Timestamp", "Channel", "PAN ID"} <= fields:
                raise Refusal("not_formed")
            raised = await self._interface()
            try:
                await self.link.query("thread start")
            except Refusal:
                if raised:
                    await self.link.query("ifconfig down")
                raise
        async with asyncio.timeout(8):
            while await self._one("state") not in ATTACHED:
                await asyncio.sleep(0.4)
        await self._refresh()

    async def command(self, req):
        if not isinstance(req, dict) or set(req) != {"action"} or req["action"] not in (
                "scan", "attach", "detach", "refresh"):
            raise Refusal("invalid")
        if not self.ready:
            raise Refusal("offline")
        if self.lock.locked():
            raise Refusal("busy")
        async with self.lock:
            try:
                if req["action"] == "scan":
                    await self._discover()
                elif req["action"] == "attach":
                    await self._attach()
                else:
                    if req["action"] == "detach" and await self._one("state") != "disabled":
                        await self.link.query("thread stop")
                    await self._refresh()
                    if req["action"] == "detach" and self.role != "disabled":
                        raise Refusal("failed")
            except (OSError, asyncio.CancelledError) as exc:
                # Never reuse a byte stream after a timeout: a delayed reply can
                # otherwise be mistaken for the next command's acknowledgement.
                self.link.close()
                if self.ready:
                    self.ready = False
                    self.lost()
                if isinstance(exc, asyncio.CancelledError):
                    raise
                raise Refusal("timeout" if isinstance(exc, TimeoutError) else "connection") from None
