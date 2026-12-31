"""Native single-slot DALI on one explicitly commissioned WB-DALI3.

The roster and UI may import the binding and level helpers without serial or
MQTT libraries. Only TemplatePoller owns I/O. No scan, address assignment,
bulk queue writes, lease, separate UART handle or fallback broadcast.
"""
from __future__ import annotations

import json
import os
from pathlib import Path
import re
import stat
import threading
import time


PORT = "/dev/COM1"
UNIT = 146
SERIAL = 486846
MARK = Path("/run/sa02m-wb-ui/armed.json")
BOOT_ID = Path("/proc/sys/kernel/random/boot_id")
_BINDING = dict(type="template", template="wb-dali", port=PORT, address=UNIT,
                baudrate=9600, stopbits=2, wb_serial=SERIAL, wb_dali_gears=True)
# (DA bus, short address, pinned RANDOM). FF96 cannot count responders:
# DA3 requires independent physical isolation for the lifetime of the permit.
_GEAR = {"dali_da1_0": (1, 0, 0xB49789), "dali_da1_1": (1, 1, 0xD07E34),
         "dali_da3_u": (3, None, None)}
GEARS = tuple(_GEAR)
MAX_AGE = 90
_CONTROLS = {"power": "switch", "level": "range", "code": "value", "observed_at": "value"}
_COM1_DALI = threading.Lock()


def configured(dev):
    return (isinstance(dev, dict) and dev.get("transport", "rtu") == "rtu"
            and dev.get("enabled", True) is True and not dev.get("identity_error")
            and dev.get("host") is None and dev.get("parity", "N") == "N"
            and dev.get("databits", 8) == 8 and dev.get("data_bits", 8) == 8
            and dev.get("fast_modbus", False) is False
            and all(type(dev.get(k)) is type(v) and dev[k] == v for k, v in _BINDING.items()))


def level_code(payload: str) -> int:
    """Tenths of a percent of the arc code. Never round a positive choice to OFF."""
    if not isinstance(payload, str) or not re.fullmatch(r"[0-9]{1,3}(?:\.[0-9])?", payload):
        raise ValueError("invalid DALI level")
    whole, _, digit = payload.partition(".")
    tenths = int(whole) * 10 + int(digit or 0)
    if tenths > 1000:
        raise ValueError("DALI level exceeds 100%")
    return max(1, (tenths * 254 + 500) // 1000) if tenths else 0


def level_percent(code: int) -> str:
    if type(code) is not int or not 0 <= code <= 254:
        raise ValueError("invalid DALI code")
    whole, digit = divmod((code * 1000 + 127) // 254, 10)
    return f"{whole}.{digit}" if digit else str(whole)


def _check(ok, reason):
    if not ok:
        raise ValueError(reason)


def _unique(pairs):
    data = dict(pairs)
    _check(len(data) == len(pairs), "duplicate permit key")
    return data


def _permission(single):
    fd = os.open(MARK, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK | os.O_CLOEXEC)
    with os.fdopen(fd, "rb") as stream:
        info = os.fstat(fd)
        _check(stat.S_ISREG(info.st_mode) and info.st_uid == 0 and info.st_nlink == 1
               and stat.S_IMODE(info.st_mode) == 0o600 and info.st_size <= 1024, "unsafe DALI permit")
        raw = stream.read(1025)
    _check(len(raw) <= 1024, "oversize DALI permit")
    data = json.loads(raw, object_pairs_hook=_unique)
    boot = BOOT_ID.read_text(encoding="ascii").strip()
    _check(isinstance(data, dict)
           and set(data) == {"boot_id", "serial", "port", "wb_disconnected", "da3_single", "expires"}
           and re.fullmatch(r"[a-f0-9]{8}(?:-[a-f0-9]{4}){3}-[a-f0-9]{12}", boot)
           and data["boot_id"] == boot and data["port"] == PORT
           and type(data["serial"]) is int and data["serial"] == SERIAL
           and data["wb_disconnected"] is True and type(data["da3_single"]) is bool
           and (not single or data["da3_single"]) and type(data["expires"]) is int
           and 0 < data["expires"] - time.time() <= 43200, "not armed")
    uart = os.stat(PORT)
    _check(os.path.realpath(PORT) == "/dev/ttyS0" and stat.S_ISCHR(uart.st_mode)
           and uart.st_rdev == os.makedev(4, 64), "COM1 mapping changed")
    return data["expires"], info.st_ino, info.st_mtime_ns, raw


def armed(single=False):
    try:
        _permission(single)
        return True
    except (OSError, ValueError, RecursionError):
        return False


class _Session:
    """Serialised sequence on the poller's pooled port. No retries of a failed frame."""

    def __init__(self, owner, gear, permit, deadline):
        self.owner = owner
        bus, short, self.random = _GEAR[gear]
        self.single = short is None
        self.index = bus - 1
        self.tx = 1800 + self.index * 2
        self.rx = 1600 + self.index * 1000
        self.prefix = (0xFD if self.single else short * 2 + 1) << 8
        self.marker = 0xFF96 if self.single else self.prefix | 0x91
        self.permit = permit
        self.deadline = deadline
        self.port = owner.get_port()
        self.queue = None
        self.attempted = False
        self.frames = 0
        self.start = time.monotonic()
        self.check()
        _check(self.read(3, 128) == [UNIT] and self.read(3, 110, 3) == [96, 0, 2],
               "gateway address or framing changed")
        for reg, count, text in ((200, 20, "WB-DALI"), (290, 12, "dali3G15"), (250, 16, "1.3.0")):
            _check(self.read(3, reg, count) == list(text.encode("ascii").ljust(count, b"\0")),
                   f"gateway identity mismatch H{reg}")
        self.guard()
        self.last = self.reply()

    def check(self, reserve=0):
        from bridge_serial import ScanHold, com_held
        if com_held(PORT):
            raise ScanHold()
        _check(not self.owner._stop.is_set() and time.monotonic() + reserve < self.deadline
               and self.permit == _permission(self.single)
               and self.permit[0] - time.time() > reserve, "DALI permit changed or deadline reached")

    def read(self, fc, reg, count=1):
        method = {2: self.port.read_discrete_inputs, 3: self.port.read_holding_registers,
                  4: self.port.read_input_registers}[fc]
        values = method(UNIT, reg, count)
        _check(isinstance(values, list) and len(values) == count
               and all(type(n) is int and 0 <= n <= (1 if fc == 2 else 65535) for n in values),
               f"invalid FC{fc} reply at {reg}")
        return values

    def guard(self):
        """Bracket each observation, and revalidate immediately before DAPC."""
        self.check()
        base = self.rx - 200
        pointer = self.read(3, base + 32)[0]
        queue = self.read(3, base, 32)
        _check(pointer < 16 and not any(n & 0xE000 for n in queue[1::2])
               and self.read(3, self.tx, 2) == [0, 0], "DALI queue busy")
        high, low = self.read(4, 104, 2)
        uptime = high << 16 | low
        _check(uptime > 120, "gateway recently restarted")
        if self.queue is None:
            self.queue = pointer, queue
            self.base_uptime = self.uptime = uptime
        else:
            _check(self.queue == (pointer, queue), "DALI queue changed")
            _check(uptime >= self.uptime and
                   abs(uptime - self.base_uptime - (time.monotonic() - self.start)) < 3,
                   "gateway uptime drift")
            self.uptime = uptime
        _check([self.read(2, reg + self.index)[0] for reg in (1000, 1010, 1020)] == [1, 0, 1],
               "DALI busy, overheat or power fault")
        _check(self.read(4, 270, 2) == [SERIAL >> 16, SERIAL & 65535], "gateway serial changed")
        self.check()

    def reply(self):
        words = self.read(4, self.rx, 6)
        if not any(words):
            return None
        _check(words[0] < 256 and words[1:] == [0, 8, 1, 0, 0], "damaged DALI response")
        return words[0]

    def _frame(self, frame, *, command=False):
        # There is no transaction ID. Refuse a result changed by another
        # source between two queries, particularly before a physical write.
        if self.frames:
            _check(self.reply() == self.last, "unowned DALI response")
        self.check(20 if command else 0)
        if command:
            _check(not self.attempted, "repeated DAPC")
            self.attempted = True
        self.frames += 1
        # ModbusSerial validates CRC, receiver, FC16 and the exact start/count echo.
        self.port.write_registers(UNIT, self.tx, [frame, 0x2000])
        time.sleep(0.1)
        _check(self.read(3, self.tx, 2) == [0, 0], "DALI slot not consumed")
        value = self.reply()
        _check(value == self.reply(), "unstable DALI reply")
        _check(value != self.last or (self.frames == 1 and frame == self.marker),
               "unchanged DALI reply")
        self.last = value
        return value

    def yes(self):
        _check(self._frame(self.marker) == 255, "DALI YES missing")

    def byte(self, opcode):
        value = self._frame(self.prefix | opcode)
        _check(value not in (None, 255), f"missing DALI byte {opcode:02X}")
        return value

    def bounds(self):
        self.yes()
        minimum = self.byte(0xA2)
        self.yes()
        maximum = self.byte(0xA1)
        _check(1 <= minimum <= maximum <= 254, "invalid DALI limits")
        return minimum, maximum

    def sample(self):
        if self.random is not None:
            self.yes()
            for i, value in enumerate(self.random.to_bytes(3, "big")):
                _check(self.byte(0xC2 + i) == value, "DA1 RANDOM mismatch")
        until = time.monotonic() + 15
        while True:
            self.yes()
            status = self.byte(0x90)
            _check(not status & 0x8B and bool(status & 0x40) == self.single,
                   f"DALI fault or wrong addressing {status:02X}")
            if not status & 0x10:
                break
            _check(self.attempted and time.monotonic() < until, "DALI fade active")
            self.guard()
        self.yes()
        return self.byte(0xA0)

    def set_once(self, old, target):
        _check(type(target) is int and 0 <= target <= 254 and old != target, "invalid DAPC")
        self.guard()
        _check(self.last == old, "DALI level witness changed")
        # 00xx or 02xx on DA1, FCxx on the isolated DA3. No FE broadcast.
        try:
            reply = self._frame((self.prefix - 0x100) | target, command=True)
            _check(reply is None, "unexpected DAPC backward frame")
        finally:
            if self.attempted:
                # A lost FC16 echo may mean the command reached the lamp.
                # Observe it independently but propagate the original error.
                self.guard()
                self.last = self.reply()
                self.observed = self.sample()
                self.guard()
        _check(self.observed == target, f"DAPC readback mismatch {self.observed} != {target}")
        return self.observed


class DaliGears:
    """One gear per scheduled visit. COM1 writes run on its existing writeback worker."""

    def __init__(self, owner):
        self.owner = owner
        self.pub = owner.pub
        self.device = owner.device_id
        self.next_poll = 0
        self.index = 0
        self.confirmed = {}
        self.last_on = {}
        self.permit = None

    def setup(self):
        for gear in GEARS:
            for key, kind in _CONTROLS.items():
                name = f"{gear}_{key}"
                writable = key in ("power", "level")
                self.pub.pub_control_meta(self.device, name, "type", kind)
                self.pub.pub_control_meta(self.device, name, "readonly", "0" if writable else "1")
                if key == "level":
                    self.pub.pub_control_units(self.device, name, "%")
                    for prop, value in (("min", "0"), ("max", "100"), ("step", "0.1")):
                        self.pub.pub_control_meta(self.device, name, prop, value)
                self.pub.pub_error(self.device, name, "r")
                if writable:
                    self.pub.subscribe_writeback(self.device, name, self.callback(gear, key))

    def stale(self, gear, failed=None):
        self.confirmed.pop(gear, None)
        for key in _CONTROLS:
            self.pub.pub_error(self.device, f"{gear}_{key}", "w" if failed == key else "r")

    def publish(self, gear, code, permit, *, command=False):
        from bridge_mqtt import DeviceLiveCache
        if code:
            self.last_on[gear] = code
        values = {gear + "_power": str(int(bool(code))), gear + "_level": level_percent(code),
                  gear + "_code": str(code), gear + "_observed_at": f"{time.time():.3f}"}
        # Cache readers awakened by the first MQTT event need the same complete
        # observation as readers of the last event. Device time alone is not
        # evidence that this gear has been sampled.
        for name, value in values.items():
            DeviceLiveCache.set_control(self.device, name, value)
            DeviceLiveCache.set_error(self.device, name, "")
        DeviceLiveCache.flush_file(self.device)
        self.confirmed[gear] = (time.monotonic(), permit)
        for name, value in values.items():
            self.pub.pub_error(self.device, name, "")
            self.pub.pub_control(self.device, name, value, force=command)

    def poll(self, diagnostics):
        from bridge_serial import ScanHold
        # Do not stall this port's other pollers on a pending operator action.
        if not _COM1_DALI.acquire(blocking=False):
            return
        try:
            diagnostics()
            if not self.ready():
                for gear in GEARS:
                    self.stale(gear)
                return
            start = time.monotonic()
            if start < self.next_poll:
                return
            gear = GEARS[self.index]
            self.index = (self.index + 1) % len(GEARS)
            self.next_poll = start + 6
            try:
                permit = _permission(False)
            except (OSError, ValueError, RecursionError):
                permit = None
            if permit != self.permit:
                self.permit = permit
                self.last_on.clear()
                for name in GEARS:
                    self.stale(name)
            if permit is None:
                return
            try:
                session = _Session(self.owner, gear, permit, start + 15)
                code = session.sample()
                session.guard()
                self.publish(gear, code, permit)
                self.owner.log.debug("%s code=%d frames=%d elapsed=%.3fs", gear, code,
                                     session.frames, time.monotonic() - start)
            except ScanHold:
                self.stale(gear)
                raise
            except Exception as error:
                if gear in self.confirmed:
                    self.owner.log.warning("%s feedback unavailable: %s", gear, error)
                self.stale(gear)
        finally:
            _COM1_DALI.release()

    def ready(self):
        return (self.owner._online is True and self.owner._wb.active
                and not self.owner._stop.is_set() and configured(self.owner.cfg))

    def callback(self, gear, key):
        name = f"{gear}_{key}"

        def submit(client, userdata, msg):
            if msg.retain or getattr(msg, "dup", False):
                return
            pending = self.confirmed.get(gear)
            queued = time.monotonic()
            payload = msg.payload if len(msg.payload) <= 5 else b""
            self.owner._wb_submit(name, lambda: self.write(gear, key, payload, pending, queued))
        return submit

    def write(self, gear, key, payload, pending, queued):
        from bridge_mqtt import DeviceLiveCache
        with _COM1_DALI, DeviceLiveCache.flush_changes():
            start = time.monotonic()
            session = None
            try:
                value = payload.decode("ascii")
                if key == "power":
                    _check(value in ("0", "1"), "invalid DALI power")
                    target = None if value == "1" else 0
                else:
                    target = level_code(value)
                current = self.confirmed.get(gear)
                _check(self.ready() and start - queued <= 15 and pending and current
                       and queued - pending[0] <= MAX_AGE and start - current[0] <= MAX_AGE
                       and pending[1] == current[1], "stale or unavailable DALI gear")
                session = _Session(self.owner, gear, current[1], start + 40)
                minimum, maximum = session.bounds()
                actual = session.sample()
                _check(actual == 0 or minimum <= actual <= maximum, "inconsistent DALI level")
                if actual:
                    self.last_on[gear] = actual
                if target is None:
                    target = actual or self.last_on.get(gear, minimum)
                _check(target == 0 or minimum <= target <= maximum, "outside DALI driver limits")
                if target != actual:
                    actual = session.set_once(actual, target)
                else:
                    session.guard()
                self.publish(gear, actual, current[1], command=True)
                self.owner.log.info("%s confirmed code=%d dapc=%s frames=%d queue=%.3fs elapsed=%.3fs",
                                    gear, actual, session.attempted, session.frames,
                                    start - queued, time.monotonic() - start)
            except Exception as error:
                self.owner.log.warning("%s %s failed dapc=%s observed=%s elapsed=%.3fs: %s",
                                       gear, key, getattr(session, "attempted", False),
                                       getattr(session, "observed", None), time.monotonic() - start, error)
                self.stale(gear, key)
