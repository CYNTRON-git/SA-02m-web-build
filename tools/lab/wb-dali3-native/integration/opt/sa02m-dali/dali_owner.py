"""Local-only SA-02m pilot: one foreground owner of a whole dedicated RTU line.

No socket/UART is opened at import. Production dependency: sa02m_ports from
the same, trusted SA image. This file never creates, substitutes or removes a
coordinator lock. No retry, TCP Modbus, auto-discovery, broadcast or raw CLI.
"""
from __future__ import annotations

import contextlib
import dataclasses
import fcntl
import json
import os
from pathlib import Path
import re
import select
import socket
import stat
import struct
import sys
import termios
import time
import threading

from sa02m_dali_engine import Epoch


_COORDINATOR_UID = 0  # production peer, never configured from input
# Same absolute budget for the entire Home health batch, shorter than the
# Board client's 400 ms snapshot socket timeout. Linux scheduling is not an SLA.
_HOME_HEALTH_BUDGET_S = .26


class Denied(RuntimeError):
    pass


class RegisterException(IOError):
    def __init__(self, fc, code):
        super().__init__(f"unit returned verified exception FC{fc:02X}/{code}")
        self.fc, self.code = fc, code


def exact_int(value, low, high):
    if type(value) is not int or not low <= value <= high:
        raise Denied("invalid integer")
    return value


def keys(obj, required):
    if type(obj) is not dict or set(obj) != set(required.split()):
        raise Denied("unknown or missing configuration keys")


def reject_duplicates(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise Denied("duplicate configuration key")
        result[key] = value
    return result


def root_file(path, *, private, limit=65536):
    """Read from a root-owned chain, not a path checked then reopened."""
    path = Path(path)
    if not path.is_absolute() or ".." in path.parts or path == Path("/"):
        raise Denied("need an absolute non-traversing path")
    dir_flags = os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY | os.O_CLOEXEC
    fd = os.open("/", dir_flags)
    try:
        for i, part in enumerate(path.parts[1:]):
            last = i == len(path.parts) - 2
            nfd = os.open(part, (os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW |
                                os.O_CLOEXEC) if last else dir_flags, dir_fd=fd)
            os.close(fd)
            fd = nfd
            st = os.fstat(fd)
            if st.st_uid or (st.st_mode & (0o077 if last and private else 0o022)):
                raise Denied("file and parents must be root-controlled")
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit or st.st_nlink != 1:
            raise Denied("unexpected configuration file")
        with os.fdopen(os.dup(fd), "rb") as stream:
            data = stream.read(limit + 1)
        if len(data) > limit:
            raise Denied("configuration too large")
        return data.decode("utf-8", "strict")
    finally:
        os.close(fd)


@dataclasses.dataclass(frozen=True)
class Board:
    port: str
    unit: int
    baud: int
    parity: str
    stopbits: int
    model: str
    serial: int
    firmware: str
    signature: str
    lights: tuple
    lease_seconds: int

    @classmethod
    def parse(cls, v):
        keys(v, "port unit baud parity stopbits model serial firmware signature lights lease_seconds")
        if not isinstance(v["port"], str) or not re.fullmatch(r"/dev/COM[1-5]", v["port"]):
            raise Denied("only explicit SA local /dev/COM1..5")
        if (type(v["baud"]) is not int or v["baud"] not in
                (1200, 2400, 4800, 9600, 19200, 38400, 57600, 115200)
                or v["parity"] not in ("N", "E", "O")
                or v["model"] not in ("WB-DALI", "WB-MDALI")):
            raise Denied("unsupported explicit UART parameters/model")
        if (type(v["firmware"]) is not str or not re.fullmatch(r"[0-9]+(?:[.][0-9]+){2,3}", v["firmware"])
                or len(v["firmware"]) > 15 or v["signature"] not in ("dali3G", "dali3G15")):
            raise Denied("expected exact manually inventoried firmware and application signature")
        targets, names = set(), set()
        lights = v["lights"]
        if type(lights) is not list or not 1 <= len(lights) <= 192:
            raise Denied("1..192 explicitly mapped lights required")
        records = []
        for lamp in lights:
            keys(lamp, "id bus address")
            name = lamp["id"]
            point = (exact_int(lamp["bus"], 1, 3), exact_int(lamp["address"], 0, 63))
            if (not isinstance(name, str) or len(name) > 48 or not re.fullmatch(r"[a-z][a-z0-9]*(?:_[a-z0-9]+){0,3}", name)
                    or name == "availability" or name in names or point in targets):
                raise Denied("duplicate target or invalid MQTT ID")
            records.append((name, *point))
            names.add(name)
            targets.add(point)
        return cls(v["port"], exact_int(v["unit"], 1, 247), v["baud"], v["parity"],
                   exact_int(v["stopbits"], 1, 2), v["model"],
                   exact_int(v["serial"], 1, 0xFFFFFFFE), v["firmware"], v["signature"], tuple(records),
                   exact_int(v["lease_seconds"], 10, 900))


def crc16ad(data):
    crc = 65535
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ (0xA001 if crc & 1 else 0)
    return bytes(data) + crc.to_bytes(2, "little")


class Wire:
    """Strict Modbus RTU exchange over ONE already owned Linux fd. No retry."""
    def __init__(self, fd, board, check, clock=time.monotonic):
        self.fd, self.board, self.check, self.clock = fd, board, check, clock
        self.char = (1 + 8 + int(board.parity != "N") + board.stopbits) / board.baud
        self.gap = max(.002, 3.5 * self.char)

    def _idle_input(self, deadline):
        if deadline is not None and deadline - self.clock() < self.gap:
            raise Denied("Home health budget exhausted during RTU idle check")
        return select.select([self.fd], [], [], self.gap)[0]

    def transfer(self, pdu, expected, before_write=None, *, deadline=None):
        self.check()
        unit, fc, fd = self.board.unit, pdu[0], self.fd
        outbound = crc16ad(bytes([unit]) + pdu)
        # Idle before every request. Never flush away evidence of another master
        # or a delayed response, including on the very first exchange.
        if self._idle_input(deadline):
            raise Denied("unexpected UART input before request")
        stop = self.clock() + .6 + (len(outbound) + expected + 5) * self.char
        if deadline is not None:
            stop = min(stop, deadline)
        self.check()
        if deadline is not None and self.clock() >= stop:
            raise Denied("Home health budget exhausted before request")
        # The small RTU request is one write; a partial write is uncertain. No
        # resending of a prefix or the complete command on an ambiguous result.
        if before_write is not None:
            before_write()  # last admission check; the following write is irreversible
        if os.write(fd, outbound) != len(outbound):
            raise Denied("short UART write")
        buf = bytearray()
        want = expected
        while len(buf) < want:
            remaining = stop - self.clock()
            if remaining <= 0 or not select.select([fd], [], [], min(remaining, self.gap) if buf else remaining)[0]:
                raise Denied("UART response timed out")
            chunk = os.read(fd, 256)
            if not chunk:
                raise Denied("UART disconnected")
            buf.extend(chunk)
            if len(buf) >= 2:
                if buf[0] != unit or buf[1] not in (fc, fc | 0x80):
                    raise Denied("foreign unit/function or local echo")
                want = 5 if buf[1] == (fc | 0x80) else expected
        if (len(buf) != want or crc16ad(buf[:-2]) != buf
                or self._idle_input(deadline)):
            raise Denied("bad CRC/length, trailing input or echo")
        self.check()
        if deadline is not None and self.clock() >= deadline:
            raise Denied("Home health reply arrived after budget")
        if buf[1] & 0x80:
            raise RegisterException(fc, buf[2])
        return bytes(buf[2:-2])

    def words(self, fc, reg, n, *, deadline=None):
        if fc not in (3, 4) or not 1 <= n <= 32:
            raise Denied("invalid read")
        data = self.transfer(struct.pack(">BHH", fc, reg, n), 5 + 2 * n, deadline=deadline)
        if data[0] != 2 * n:
            raise Denied("bad word count")
        return list(struct.unpack(f">{n}H", data[1:]))

    def bits(self, reg, n, *, deadline=None):
        if type(n) is not int or not 1 <= n <= 3:
            raise Denied("invalid discrete count")
        data = self.transfer(struct.pack(">BHH", 2, reg, n), 6, deadline=deadline)
        if len(data) != 2 or data[0] != 1 or data[1] >= 1 << n:
            raise Denied("bad FC02 count or reserved bits")
        return [(data[1] >> i) & 1 for i in range(n)]

    def bit(self, reg):
        return self.bits(reg, 1)

    def submit(self, reg, words, before_write):
        # FC16 echo includes starting address and both registers, not the data.
        hdr = struct.pack(">BHH", 16, reg, 2)
        data = self.transfer(hdr + b"\x04" + struct.pack(">HH", *words), 8, before_write)
        if data != hdr[1:]:
            raise Denied("wrong FC16 acknowledgement")


def model_word_string(words, count=20):
    if len(words) != count:
        raise Denied("not a full model string")
    name = bytearray()
    ended = False
    for w in words:
        if w in (0x0000, 0x00FF, 0xFFFF):
            ended = True
        elif ended or not (32 <= w < 127):
            raise Denied("model encoding/padding is not canonical")
        else:
            name.append(w)
    return name.decode("ascii")


def uint32(words):
    if len(words) != 2 or any(type(w) is not int or not 0 <= w <= 65535 for w in words):
        raise Denied("not an unsigned high:low pair")
    return (words[0] << 16) | words[1]


def verify_identity(wire, board):
    """Every available bank must agree; unsupported only on authentic 01/02.
    Malformed data, busy, CRC, a wrong answer or no reply never authorize
    fallback. No trim, substring, word swap, signature-as-model, SN-as-SKU.
    """
    common = {3, 4}
    for reg, n, unpack, wanted in ((200, 20, lambda v: model_word_string(v, 20), board.model),
                                   (270, 2, uint32, board.serial),
                                   (250, 16, lambda v: model_word_string(v, 16), board.firmware),
                                   (290, 12, lambda v: model_word_string(v, 12), board.signature)):
        banks = set()
        for fc in (4, 3):
            try:
                obs = wire.words(fc, reg, n)
            except RegisterException as exc:
                if exc.fc != fc or exc.code not in (1, 2):
                    raise
                continue
            if unpack(obs) != wanted:
                raise Denied("observed identity disagrees with configured model/SN")
            banks.add(fc)
        if not banks:
            raise Denied("identity unavailable in both banks")
        common.intersection_update(banks)
    if not common:
        raise Denied("no single bank proved the complete model, SN, firmware, signature tuple")
    return 4 if 4 in common else 3


def rdev_key(fd):
    s = os.fstat(fd)
    if not stat.S_ISCHR(s.st_mode):
        raise Denied("not a UART character device")
    return f"{os.major(s.st_rdev)}-{os.minor(s.st_rdev)}"


def _board_coordinator():
    # Path supplied by the release, never by JSON, MQTT, device or environment.
    here = Path(__file__).resolve().parent
    known = here.parent / "sa02m-port-coordinator"
    if known != Path("/opt/sa02m-port-coordinator"):
        raise Denied("board mode requires the installed SA image layout")
    sys.path.insert(0, str(known))
    from sa02m_ports.client import Lease, LOCK_DIR, device_key
    from sa02m_ports.locks import verify_descriptor
    return Lease, LOCK_DIR, device_key, verify_descriptor


def configure_uart(fd, board):
    flags = termios.CLOCAL | termios.CREAD | termios.CS8
    if board.stopbits == 2:
        flags |= termios.CSTOPB
    if board.parity != "N":
        flags |= termios.PARENB
        if board.parity == "O":
            flags |= termios.PARODD
    attrs = termios.tcgetattr(fd)
    attrs[:6] = [termios.INPCK if board.parity != "N" else 0, 0, flags, 0,
                 getattr(termios, f"B{board.baud}"), getattr(termios, f"B{board.baud}")]
    attrs[6][termios.VMIN] = 1
    attrs[6][termios.VTIME] = 0
    termios.tcsetattr(fd, termios.TCSANOW, attrs)
    seen = termios.tcgetattr(fd)
    mask = termios.CSIZE | termios.PARENB | termios.PARODD | termios.CSTOPB
    if (seen[2] & mask != flags & mask or seen[4:6] != attrs[4:6]
            or seen[3] & (termios.ICANON | termios.ECHO) or seen[1] & termios.OPOST):
        raise Denied("kernel did not accept exact UART settings")


class BoardSession:
    """Epoch capability bound to a single UART and the coordinator's lease.
    Once latched inactive, session methods never reopen/renew the connection.
    The same instance is both io and lease. Only use it via VerifiedBackend.
    """
    def __init__(self, board, *, coordinator=_board_coordinator, opener=os.open, ledger=None):
        self.b = board
        self._coordinator, self._open = coordinator, opener
        self._mark = ledger
        self._call = threading.local()
        self._operation_lock = threading.Lock()
        self._active = False
        self._ever = False
        self._stack = None
        self.fd = None
        self.wire = None
        self._uptime = None
        self._identity_bank = None
        self._home_fenced = False
        self._dali_faulted = set()
        self._targets = {(bus, addr) for _, bus, addr in board.lights}

    def __enter__(self):
        if self._ever:
            raise Denied("no reacquisition of this session")
        self._ever = True
        Lease, lock_dir, self._keyfn, verify = self._coordinator()
        self._stack = stack = contextlib.ExitStack()
        try:
            self.guard = stack.enter_context(Lease(self.b.port, purpose="operation",
                                            acquire_deadline=time.monotonic() + 40,
                                            release_timeout=10))
            self.uidcheck = struct.unpack("3i", self.guard.sock.getsockopt(
                socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1]
            proof = self.guard.status.get("lease", {})
            key = self._keyfn(self.b.port)
            if (self.uidcheck != _COORDINATOR_UID or proof.get("phase") != "owned"
                    or proof.get("port") != self.b.port or proof.get("key") != key
                    or proof.get("pid") != os.getpid() or proof.get("purpose") != "operation"
                    or not re.fullmatch(r"[a-f0-9]{32}", proof.get("id", ""))):
                raise Denied("unverified coordinator ownership receipt")
            self._lock_file = os.path.join(lock_dir, key + ".lock")
            verify(self.guard.fd, self._lock_file)
            lock_st = os.fstat(self.guard.fd)
            self._lock_id = (lock_st.st_dev, lock_st.st_ino)
            self.key = key
            fd = self.fd = self._open(self.b.port, os.O_RDWR | os.O_CLOEXEC |
                                      os.O_NOCTTY | os.O_NONBLOCK)
            stack.callback(os.close, fd)  # UART ALWAYS closed before guard.close
            if rdev_key(fd) != key:
                raise Denied("UART changed between reservation and open")
            # Refuse non-cooperating normal opens after ours; root can override
            # this Linux flag. Physical master isolation is still a bench gate.
            fcntl.ioctl(fd, termios.TIOCEXCL)
            stack.callback(fcntl.ioctl, fd, termios.TIOCNXCL)
            configure_uart(fd, self.b)
            self._expires = time.monotonic() + self.b.lease_seconds
            route = f"rtu:{key}:{self.b.unit}:{self.b.baud}:8{self.b.parity}{self.b.stopbits}"
            self._epoch = Epoch(route, self.b.serial, proof["id"])
            self._active = True
            if self._mark is None:
                self._mark = Journal(self.key, self.b.unit)
            stack.enter_context(self._mark)
            self.wire = Wire(fd, self.b, self.check)
            self.attest()
            return self
        except BaseException:
            self.close()
            raise

    def close(self):
        self._active = False
        try:
            if self._stack:
                self._stack.close()
        finally:
            self._stack, self.fd = None, None

    def __exit__(self, *_):
        self.close()

    def invalidate(self):
        self._active = False

    def check(self):
        try:
            if not self._active or time.monotonic() >= self._expires:
                raise Denied("inactive or expired owner")
            if self.guard.fd is None or self.guard.sock is None:
                raise Denied("missing coordinator ownership")
            sock = self.guard.sock
            # No reply is expected between successful acquire and release.
            r, _, e = select.select([sock], [], [sock], 0)
            s = os.fstat(self.guard.fd)
            ls = os.stat(self._lock_file, follow_symlinks=False)
            if (r or e or self._lock_id != (s.st_dev, s.st_ino)
                    or self._lock_id != (ls.st_dev, ls.st_ino)
                    or self.key != self._keyfn(self.b.port) or self.key != rdev_key(self.fd)):
                raise Denied("lease/socket/port identity changed")
            return self._epoch
        except BaseException:
            self.invalidate()
            raise

    def _attest_uptime(self, *, deadline=None):
        # I104..105 is seconds since startup, not by itself a generation ID.
        before = time.monotonic()
        opts = {} if deadline is None else {"deadline": deadline}
        up = uint32(self.wire.words(4, 104, 2, **opts))
        after = time.monotonic()
        if up < 15:
            raise Denied("gateway restarted or was just powered on")
        if self._uptime is not None:
            old, lo, hi = self._uptime
            elapsed = up - old
            if elapsed < 0 or not before - hi - 2 <= elapsed <= after - lo + 2:
                raise Denied("gateway uptime discontinuity")
        self._uptime = (up, before, after)

    def home_operation_check(self, bus=None):
        if self._home_fenced or bus in self._dali_faulted:
            raise Denied("new local lease required after a Home health fault")

    def home_bus_health(self, buses):
        """One strictly read-only Modbus witness on the existing owned fd.

        Called under VerifiedBackend.work. Never schedules a DALI frame or
        creates/completes a journal receipt. An ambiguous exchange is fenced
        until the operator explicitly starts a new session; it does not
        silently turn the port over to a different owner. A clean power or
        thermal fault fences only affected mapped buses.
        """
        self.check()
        self.home_operation_check()
        if (type(buses) is not frozenset or not buses
                or any(type(bus) is not int or bus not in (1, 2, 3) for bus in buses)
                or not buses.issubset({bus for bus, _ in self._targets})):
            raise Denied("unmapped bus health request")
        eligible = buses - self._dali_faulted
        if not eligible:
            return frozenset()
        stop = time.monotonic() + _HOME_HEALTH_BUDGET_S
        try:
            if self._identity_bank not in (3, 4) or self._uptime is None:
                raise Denied("no previous coherent gateway identity")
            self._attest_uptime(deadline=stop)
            sn = uint32(self.wire.words(self._identity_bank, 270, 2, deadline=stop))
            if sn != self.b.serial:
                raise Denied("gateway serial disagrees with local lease")
            first = min(eligible)
            count = max(eligible) - first + 1
            power = self.wire.words(4, 1050 + first - 1, count, deadline=stop)
            thermal = self.wire.bits(1010 + first - 1, count, deadline=stop)
            self._attest_uptime(deadline=stop)
            self.check()
            if time.monotonic() >= stop:
                raise Denied("Home health batch exceeded budget")
            if (len(power) != count or len(thermal) != count
                    or any(type(p) is not int or p not in (0, 1, 2, 3) for p in power)
                    or any(type(t) is not int or t not in (0, 1) for t in thermal)):
                raise Denied("malformed DALI health registers")
            normal = frozenset(b for b in eligible if power[b-first] == 1 and thermal[b-first] == 0)
            self._dali_faulted.update(eligible - normal)
            return normal
        except BaseException:
            # Late replies are not flushed, interpreted, or retried. Keep
            # the coordinator fence until explicit session teardown or expiry.
            self._home_fenced = True
            raise

    def attest(self):
        self.check()
        self.home_operation_check()
        try:
            self._identity_bank = verify_identity(self.wire, self.b)
            self._attest_uptime()
            # Single-send is independent of the batch ring. A previous owner
            # might have queued a frame there. H1800/H1802/H1804 are contiguous
            # two-word slots (NOT +1000). Read only. No reset/zero/write.
            for bus in sorted({b for b,_ in self._targets}):
                if self.wire.words(3,1800+2*(bus-1),2) != [0,0]:
                    raise Denied("single-send slot is not empty")
        except BaseException:
            self.invalidate()
            raise

    def _restricted_read(self, op, address, count, allow):
        self.check()
        if (type(address) is not int or type(count) is not int
                or not any(allow(address - 1000 * (bus - 1), count)
                           for bus, _ in self._targets)):
            self.invalidate()
            raise Denied("outside DALI register allowlist")
        try:
            return op(address, count)
        except BaseException:
            self.invalidate()
            raise

    def read_holding(self, address, count):
        return self._restricted_read(lambda a, n: self.wire.words(3, a, n), address,
                                     count, lambda a, n: (a, n) in ((1400, 32), (1432, 1)))

    def read_input(self, address, count):
        self.check()
        if type(count) is int and count == 1 and any(
                type(address) is int and address == 1050 + bus - 1 for bus, _ in self._targets):
            try:
                return self.wire.words(4, address, count)
            except BaseException:
                self.invalidate()
                raise
        return self._restricted_read(lambda a, n: self.wire.words(4, a, n), address,
                                     count, lambda a, n: 1500 <= a < 1516 and n == 1)

    def read_discrete(self, address, count):
        self.check()
        try:
            if not (type(address) is int and type(count) is int and count == 1 and
                    any(address == 1010 + bus - 1 for bus, _ in self._targets)):
                raise Denied("outside DALI thermal status allowlist")
            return self.wire.bit(address)
        except BaseException:
            self.invalidate()
            raise

    def write_holding(self, address, words):
        self.check()
        try:
            if type(address) is not int or type(words) not in (list, tuple) or len(words) != 2:
                raise Denied("only two-word FC16 slots are eligible")
            lo, hi = words
            exact_int(lo, 0, 0x7FFF)
            if type(hi) is not int or hi != 0x2000:
                raise Denied("only addressed 16-bit DAPC/QUERY, priority 1, no repeat")
            bus = (address - 1400) // 1000 + 1
            slot = address - (1400 + 1000 * (bus - 1))
            if not (slot in range(0, 32, 2) and (bus, lo >> 9) in self._targets and
                    ((lo & 0xFF) == 0xA0 if lo & 0x100 else (lo & 0xFF) <= 254)):
                raise Denied("unmapped light/frame or forbidden queue register")
            self.home_operation_check(bus)
            self.attest()
            def at_boundary():
                gate = getattr(self._call, "gate", None)
                if gate is None:
                    raise Denied("no admitted high-level operation")
                self._mark.begin(self._epoch)
                self.check()
                if time.monotonic() >= getattr(self._call, "until", 0):
                    raise Denied("operation expired at actual send boundary")
                if not (lo & 0x100) and gate() is not True:
                    raise Denied("command authority expired before UART handoff")
            self.wire.submit(address, words, at_boundary)
        except BaseException:
            self.invalidate()
            raise



class Journal:
    """Persist uncertainty BEFORE FC16, across process/host restarts.
    Only a completely verified high-level operation clears its own inode.
    Operator must separately investigate any prior marker; no 'force' flag.
    """
    def __init__(self, key, unit, directory="/var/lib/sa02m-dali-stand"):
        self.directory = directory
        self.name = "uncertain-operation.pending"  # global: route/unit may change after a failure
        self.fd = self.inode = None

    def __enter__(self):
        # Root-provisioned 0700 /var/lib directory, no symlink or user writes.
        path = Path(self.directory)
        fd = os.open("/", os.O_DIRECTORY | os.O_CLOEXEC)
        try:
            for part in path.parts[1:]:
                nextfd = os.open(part, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_CLOEXEC,
                                 dir_fd=fd)
                os.close(fd)
                fd = nextfd
                st = os.fstat(fd)
                if st.st_uid or st.st_mode & 0o022:
                    raise Denied("unsafe journal directory")
            if st.st_mode & 0o077:
                raise Denied("journal directory must be private")
            try:
                os.stat(self.name, dir_fd=fd, follow_symlinks=False)
            except FileNotFoundError:
                self.fd = fd
                return self
            raise Denied("previous operation unresolved; inspect durable journal on isolated bench")
        except BaseException:
            os.close(fd)
            raise

    def begin(self, epoch):
        if self.inode is not None:
            return
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_CLOEXEC
        fd = os.open(self.name, flags, 0o600, dir_fd=self.fd)
        try:
            meta = os.fstat(fd)
            self.inode = (meta.st_dev, meta.st_ino)
            text = json.dumps(dataclasses.asdict(epoch)).encode() + b"\n"
            if os.write(fd, text) != len(text):
                raise Denied("short durable receipt")
            os.fsync(fd)
        finally:
            os.close(fd)
        os.fsync(self.fd)

    def complete(self):
        if self.inode is None:
            raise Denied("no durable request receipt for successful result")
        st = os.stat(self.name, dir_fd=self.fd, follow_symlinks=False)
        if self.inode != (st.st_dev, st.st_ino):
            raise Denied("durable receipt changed")
        os.unlink(self.name, dir_fd=self.fd)
        os.fsync(self.fd)
        self.inode = None

    def __exit__(self, *_):
        if self.fd is not None:
            os.close(self.fd)
            self.fd = None


class VerifiedBackend:
    """One local/refreshed MQTT operation at a time; no hardware auto-rearm."""
    def __init__(self, session, engine, lights):
        self.session, self.engine = session, engine
        self.allow = {(bus, address) for _, bus, address in lights}
        # Even two wrappers sharing this owner cannot interleave probe frames
        # with an operation. Standalone pure test adapters may have no lock.
        lock = getattr(session, "_operation_lock", None)
        self.work = lock if lock is not None else threading.Lock()

    def _invoke(self, fn, bus, address, args=(), gate=None):
        from sa02m_dali_engine import Busy, NotAdmitted, ReadbackMismatch, Uncertain
        if not (type(bus) is int and type(address) is int and (bus, address) in self.allow):
            raise NotAdmitted("unmapped_fixture")
        if not self.work.acquire(False):
            raise Busy("operation_in_flight")
        try:
            self.session.check()
            # Simulated/third-party test transports may not expose Home; only
            # the physical BoardSession can own the real port.
            home_check = getattr(self.session, "home_operation_check", None)
            if home_check is not None:
                home_check(bus)
            self.session._call.until = time.monotonic() + self.engine.timeout
            self.session.attest()
            self.session._call.gate = gate or (lambda: False)
            outcome = fn(bus, address, *args)
            self.session.attest()
            self.session._mark.complete()
            return outcome
        except ReadbackMismatch as cause:
            # No completed post-identity/journal receipt: do not expose an
            # otherwise typed observed scalar as verified current telemetry.
            self.session.invalidate()
            raise Uncertain("unverified_final_readback", actuation_possible=True) from cause
        except BaseException:
            if self.session._mark.inode is not None:
                self.session.invalidate()
            raise
        finally:
            self.session._call.gate = None
            self.session._call.until = 0
            self.work.release()

    def home_bus_health(self, buses):
        from sa02m_dali_engine import Busy
        if not self.work.acquire(False):
            raise Busy("operation_in_flight")
        try:
            return self.session.home_bus_health(buses)
        finally:
            self.work.release()

    def requalify(self, bus, address):
        return self._invoke(self.engine.requalify, bus, address)

    def query(self, bus, address):
        return self._invoke(self.engine.query, bus, address)

    def set_level(self, bus, address, level):
        # Unprotected backend entry point MUST NOT fall back to physical actuation.
        from sa02m_dali_engine import NotAdmitted
        raise NotAdmitted("live_authorization_required")

    def set_level_guarded(self, bus, address, level, authorize):
        if not callable(authorize):
            raise Denied("live authorization required")
        return self._invoke(self.engine.set_level_guarded, bus, address,
                            (level, authorize), gate=authorize)

