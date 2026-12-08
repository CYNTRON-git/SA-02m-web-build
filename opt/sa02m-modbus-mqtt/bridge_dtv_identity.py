"""Opt-in local evidence for one admitted native DTV; never MQTT/availability."""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
import re
import stat
import threading
import time

PIN_PATH = Path("/etc/sa02m-dtv-local-serial.json")
REQUEST = {"op": "dtv_local_serial"}
READ_LIMIT_S = .08
MIN_INTERVAL_S = 120
AGE_LIMIT_S = 130
_FIELDS = {"device_id", "port", "address", "baudrate", "stopbits",
           "word_order", "expected_serial"}
active = None
log = logging.getLogger(__name__)


def clock():
    # Linux CLOCK_BOOTTIME includes a period for which the board was suspended.
    return time.clock_gettime(time.CLOCK_BOOTTIME)


def stamp(st):
    return st.st_dev, st.st_ino, st.st_size, st.st_mtime_ns, st.st_ctime_ns


def config_stamp(path):
    try:
        return stamp(path.stat())
    except OSError:
        return None


def port_identity(path):
    try:
        node = os.stat(path)
        if stat.S_ISCHR(node.st_mode):
            return node.st_dev, node.st_ino, node.st_rdev
    except (OSError, ValueError):
        pass
    return None


def load_pin(path):
    flags = os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW
    with os.fdopen(os.open(path, flags), "rb") as f:
        st = os.fstat(f.fileno())
        if not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or st.st_mode & 0o022:
            raise ValueError("the pin must be a regular, root-owned file")
        data = f.read(2049)
        if len(data) > 2048 or stamp(st) != stamp(os.fstat(f.fileno())):
            raise ValueError("invalid or changing pin file")
    pin = json.loads(data)
    if not isinstance(pin, dict) or set(pin) != _FIELDS:
        raise ValueError("invalid pin fields")
    if not isinstance(pin["device_id"], str) or not re.fullmatch(
            r"[A-Za-z0-9][A-Za-z0-9_.-]{0,80}", pin["device_id"]):
        raise ValueError("invalid device id")
    if not isinstance(pin["port"], str) or not re.fullmatch(r"/dev/COM[1-5]", pin["port"]):
        raise ValueError("invalid COM route")
    for key, lo, hi in (("address", 1, 247), ("baudrate", 1200, 115200),
                        ("stopbits", 1, 2), ("expected_serial", 1, 0xfffffffe)):
        if type(pin[key]) is not int or not lo <= pin[key] <= hi:
            raise ValueError("invalid " + key)
    if pin["word_order"] not in ("legacy-low-high", "wb-high-low"):
        raise ValueError("invalid word order")
    return pin, stamp(st)


def route_matches(pin, row, poller):
    return (poller.bus.transport == "rtu" and row.get("type") == "dtv"
            and pin["device_id"] == poller.device_id and pin["port"] == poller.port_path
            and pin["address"] == poller.address and pin["baudrate"] == poller.baudrate
            and pin["stopbits"] == poller.stopbits)


def unique_route(pin, devices, node):
    """Refuse ambiguity even from rows that the main bridge did not admit."""
    import bridge_bus
    ids = addresses = 0
    for row in devices:
        if not isinstance(row, dict):
            continue
        if row.get("id") == pin["device_id"]:
            ids += 1
        try:
            bus = bridge_bus.device_bus(row)
        except (ValueError, TypeError, OverflowError):
            if row.get("port") == pin["port"]:
                return False
            continue
        path = bus.port
        if not isinstance(path, str):
            continue
        other = port_identity(path) if path.startswith("/dev/") else None
        if path != pin["port"] and (other is None or other[2] != node[2]):
            continue
        try:
            if int(row.get("address", 1)) == pin["address"]:
                addresses += 1
            if (bus.transport != bridge_bus.TRANSPORT_RTU or bus.baudrate != pin["baudrate"]
                    or int(row.get("stopbits", 1)) != pin["stopbits"]):
                return False
        except (TypeError, ValueError, OverflowError):
            return False
    return ids == addresses == 1


class Diagnostic:
    def __init__(self, pin, poller, config_path, config_version, pin_path, pin_version, node):
        self.pin, self.poller, self.node = pin, poller, node
        self.config_path, self.config_version = config_path, config_version
        self.pin_path, self.pin_version = pin_path, pin_version
        self._lock = threading.Lock()
        self._lease_epoch = 0
        self._paused = False
        self._next = 0.0
        self._last = None
        self._status = "no_sample"

    def _same_route(self):
        return (config_stamp(self.config_path) == self.config_version
                and config_stamp(self.pin_path) == self.pin_version
                and port_identity(self.pin["port"]) == self.node)

    def pause(self):
        with self._lock:
            self._lease_epoch += 1
            self._paused = True
            self._last = None
            self._status = "scan_hold"
            return self._lease_epoch

    def resume(self, epoch):
        with self._lock:
            if self._lease_epoch == epoch:
                self._paused = False
                self._status = "no_sample"

    def sample(self):
        now = clock()
        with self._lock:
            if self._paused or now < self._next:
                return
            self._next = now + MIN_INTERVAL_S
            self._last = None  # never serve the previous read while revalidating
            self._status = "no_sample"
            epoch = self._lease_epoch
        if (not self._same_route() or self.poller._stop.is_set()
                or self.poller._online is not True):
            return
        from bridge_serial import ScanHold  # the reader CLI needs no Modbus dependencies
        status = "read_failed"
        try:
            # Raw port method shares the existing line lock and scan lease.
            # DevicePoller wrapper would alter availability/backoff.
            port = self.poller.get_port()
            deadline = time.monotonic() + READ_LIMIT_S
            words = port.try_diagnostic_input_registers(self.pin["address"], 270, 2, deadline)
            status = "identity_unverified"
            if time.monotonic() >= deadline:
                raise TimeoutError()
            if (len(words) == 2 and all(type(w) is int and 0 <= w <= 0xffff for w in words)):
                low, high = words if self.pin["word_order"] == "legacy-low-high" else reversed(words)
                if (high << 16 | low) == self.pin["expected_serial"]:
                    status = "verified"
        except ScanHold:
            status = "scan_hold"
        except TimeoutError:
            status = "read_failed"
        except (OSError, ValueError, TypeError):
            pass
        finished = clock()
        if not self._same_route() or self.poller._stop.is_set():
            return
        with self._lock:
            if self._lease_epoch != epoch or self._paused:
                return
            self._last = finished if status == "verified" else None
            self._status = status

    def report(self):
        if not self._same_route():
            return {"ok": False, "error": "route_changed"}
        with self._lock:
            if self.poller._stop.is_set():
                return {"ok": False, "error": "stopped"}
            if self._last is None or self._paused:
                return {"ok": False, "error": self._status}
            if self.poller._online is not True:
                return {"ok": False, "error": "not_online"}
            age = clock() - self._last
            if not 0 <= age < AGE_LIMIT_S:
                return {"ok": False, "error": "stale"}
            return {"ok": True, **self.pin, "serial": self.pin["expected_serial"],
                    "fc": 4, "registers": [270, 271], "age_ms": int(age * 1000)}


def configure(devices, pollers, config_path, config_version, pin_path=PIN_PATH):
    global active
    active = None
    try:
        pin, pin_version = load_pin(pin_path)
    except FileNotFoundError:
        return
    except (OSError, ValueError, UnicodeError):
        log.warning("DTV local identity: invalid opt-in pin")
        return
    node = port_identity(pin["port"])
    if (node is None or config_version is None or config_stamp(config_path) != config_version
            or not unique_route(pin, devices, node)):
        log.warning("DTV local identity: missing or ambiguous configured route")
        return
    by_id = [p for p in pollers if p.device_id == pin["device_id"]]
    row = next(row for row in devices if isinstance(row, dict) and row.get("id") == pin["device_id"])
    if len(by_id) != 1 or not route_matches(pin, row, by_id[0]):
        log.warning("DTV local identity: route is not an admitted DTV")
        return
    active = Diagnostic(pin, by_id[0], config_path, config_version, pin_path, pin_version, node)


def query(path):
    """Ask the live producer for a receipt; this does not schedule an RS-485 read."""
    import socket
    import struct

    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(1.0)
            conn.connect(path)
            _, uid, _ = struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
            if uid != 0:
                return {"ok": False, "error": "untrusted_producer"}
            conn.sendall(json.dumps(REQUEST).encode() + b"\n")
            with conn.makefile("rb") as stream:
                raw = stream.readline(2049)
        result = json.loads(raw)
        if len(raw) > 2048 or not isinstance(result, dict):
            raise ValueError("invalid reply")
        return result
    except (OSError, ValueError):
        return {"ok": False, "error": "local_producer_unavailable"}


if __name__ == "__main__":
    result = query(os.environ.get(
        "SA02M_MQTT_SCAN_LEASE_SOCK", "/run/sa02m-modbus-mqtt/scan-lease.sock"))
    print(json.dumps(result, sort_keys=True))
    raise SystemExit(0 if result.get("ok") is True else 3)
