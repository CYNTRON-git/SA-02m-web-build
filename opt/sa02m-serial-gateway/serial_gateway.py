#!/usr/bin/env python3
"""SA-02m RS-485 → Ethernet gateway daemon v1.0.

Modes per port:
  modbus_tcp   — Modbus TCP server (MBAP↔RTU). One request at a time.
  rtu_over_tcp — Raw RTU bytes over TCP (no MBAP stripping). Queue-based.
  transparent  — Raw serial bytes ↔ TCP. Multi-client fan-out from RS-485.

Per-port network access (1.0.6.24, both optional, both default to today's
behaviour — see "Network access control" below):
  bind         — listening address, default 0.0.0.0 (all interfaces).
  allow_from   — IP/CIDR allow-list; absent or empty = no filtering.

Config:  /etc/sa02m-gateway.yaml  (env SA02M_GATEWAY_CONFIG to override)
Status:  /run/sa02m-gateway/status.json  (updated every 5 s)
Lock:    shared physical-UART lease from sa02m-port-coordinator
Systemd: sd_notify READY=1 / WATCHDOG=1
"""

import argparse
import asyncio
import errno
import fcntl
import ipaddress
import json
import logging
import os
import signal
import socket
import struct
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

try:
    import yaml
except ImportError:
    sys.exit("pyyaml not installed: pip3 install pyyaml")

try:
    import serial
except ImportError:
    sys.exit("pyserial not installed: pip3 install pyserial")

# ── Logging ───────────────────────────────────────────────────────────────────
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s [%(name)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("gateway")

# ── Paths ─────────────────────────────────────────────────────────────────────
CONFIG_PATH = Path(os.environ.get("SA02M_GATEWAY_CONFIG", "/etc/sa02m-gateway.yaml"))
STATUS_DIR  = Path("/run/sa02m-gateway")
STATUS_FILE = STATUS_DIR / "status.json"
LOCK_DIR    = Path("/var/lock")

# ── Network access control ────────────────────────────────────────────────────
#
# An enabled port publishes Modbus process control on the network with NO
# authentication — Modbus TCP has none by protocol (2026-08-28 audit, H3). Two
# optional per-port keys let the operator narrow that: `bind` (which address the
# listener takes) and `allow_from` (which peers may connect).
#
# THE DEFAULT DOES NOT MOVE. Absent or empty = bind 0.0.0.0, no filtering —
# byte-identical to every release before 1.0.6.24. A deployed SCADA client must
# not lose its connection to an update (Operator decision D, 2026-08-28); a
# silent field outage would be worse than the exposure it fixes. In particular a
# PRESENT BUT EMPTY list means "no restriction", never "deny all": the web UI
# writes `allow_from: []` for every port the operator leaves unrestricted, and
# reading that as deny-all would black-hole all five ports on the next save.
#
# THE FAILURE DIRECTION IS CLOSED. A malformed entry refuses the port (the mode
# never starts, the panel shows why) instead of falling back to the open default
# or dropping the bad entry and keeping the rest. An allow-list that fails open
# is worse than no allow-list: the operator believes access is narrowed and it is
# not. `opt/sa02m-mqtt-opcua/sa02m-mqtt-opcua.py` holds the same rule for the
# OPC UA northbound server; the two packages deploy independently and share no
# library, so the code is separate and the SEMANTICS are pinned by the tests on
# both sides (tests/test_access_control.py here).

DEFAULT_BIND = '0.0.0.0'


class AccessConfigError(ValueError):
    """A bind/allow_from value the daemon refuses to guess about."""


def _parse_bind(raw) -> str:
    """Listening address from config. Absent/empty → 0.0.0.0; junk → refused.

    Only IP literals are accepted. A hostname would make the bound address
    depend on DNS at daemon start, so "which interfaces is this port on" would
    stop being answerable from the config alone.
    """
    if raw is None:
        return DEFAULT_BIND
    if not isinstance(raw, str):
        raise AccessConfigError(f"bind must be an IP address string, got {raw!r}")
    value = raw.strip()
    if not value:
        return DEFAULT_BIND
    try:
        ipaddress.ip_address(value)
    except ValueError:
        raise AccessConfigError(
            f"bind {value!r} is not an IP address (use 0.0.0.0 for all interfaces)"
        ) from None
    return value


def _parse_allow_from(raw):
    """Allow-list from config → list of networks, or None for "no filtering".

    Accepts a YAML list of IP/CIDR strings, or one string with comma- or
    whitespace-separated entries (the form a hand-edited config produces).
    """
    if raw is None:
        return None
    if isinstance(raw, str):
        items = [p for p in raw.replace(',', ' ').split() if p]
    elif isinstance(raw, (list, tuple)):
        items = list(raw)
    else:
        raise AccessConfigError(
            f"allow_from must be a list of IP/CIDR strings, got {raw!r}")
    if not items:
        return None
    nets = []
    for item in items:
        if not isinstance(item, str):
            raise AccessConfigError(
                f"allow_from entry must be a string, got {item!r}")
        entry = item.strip()
        try:
            nets.append(ipaddress.ip_network(entry, strict=False))
        except ValueError:
            raise AccessConfigError(
                f"allow_from entry {entry!r} is not an IP address or CIDR range"
            ) from None
    return nets


def _peer_allowed(nets, host) -> bool:
    """True when `host` may connect. `nets is None` = filtering off."""
    if nets is None:
        return True
    if not isinstance(host, str) or not host:
        return False
    try:
        addr = ipaddress.ip_address(host)
    except ValueError:
        return False
    # A dual-stack listener reports an IPv4 client as ::ffff:a.b.c.d; without
    # this the operator's own 192.168.1.0/24 rule would refuse that client.
    if getattr(addr, 'ipv4_mapped', None) is not None:
        addr = addr.ipv4_mapped
    return any(addr in net for net in nets)


def _peer_host(peername) -> str | None:
    """Host part of an asyncio peername tuple ((host, port[, flow, scope]))."""
    if isinstance(peername, (tuple, list)) and peername:
        return peername[0]
    return None


def _refuse_peer(port_name: str, nets, stats, writer) -> bool:
    """True when this peer is outside allow_from — then the socket is closed.

    Called as the FIRST statement of every mode's client handler, so a refused
    peer never reaches the RS-485 bus: not one byte read, not one request
    forwarded, and (transparent mode) never registered for the serial fan-out.
    """
    if nets is None:
        return False
    peer = writer.get_extra_info('peername')
    if _peer_allowed(nets, _peer_host(peer)):
        return False
    stats.refused += 1
    log.warning("[%s] refused TCP connection from %s - not in allow_from",
                port_name, peer)
    try:
        writer.close()
    except Exception:
        pass
    return True


def _access_summary(bind: str, nets) -> str:
    if nets is not None:
        return f"bind {bind}, allow_from {', '.join(str(n) for n in nets)}"
    if bind in ('0.0.0.0', '::'):
        return (f"bind {bind} and NO allow_from — any host on the network can "
                f"control the connected equipment, there is no password on this "
                f"port (set bind/allow_from in the web UI to narrow it)")
    return f"bind {bind}, no allow_from"

# ── Modbus RTU helpers ────────────────────────────────────────────────────────

def _crc16(data: bytes) -> int:
    crc = 0xFFFF
    for b in data:
        crc ^= b
        for _ in range(8):
            crc = (crc >> 1) ^ 0xA001 if crc & 1 else crc >> 1
    return crc

def _append_crc(data: bytes) -> bytes:
    return data + struct.pack('<H', _crc16(data))

def _check_crc(data: bytes) -> bool:
    return len(data) >= 4 and _crc16(data[:-2]) == struct.unpack('<H', data[-2:])[0]


class RtuFramingError(ValueError):
    """A TCP byte stream cannot safely be forwarded as an RTU request."""


def _request_pdu_length(data: bytes) -> int:
    """Deterministic request PDU length; zero means more header bytes needed."""
    if not data:
        return 0
    fc = data[0]
    if fc in (1, 2, 3, 4, 5, 6):
        return 5
    if fc in (7, 11, 12, 17):
        return 1
    if fc == 22:
        return 7
    if fc == 24:
        return 3
    if fc in (15, 16):
        if len(data) < 6:
            return 0
        count = int.from_bytes(data[3:5], "big")
        expected = (count + 7) // 8 if fc == 15 else count * 2
        if not 1 <= count <= (1968 if fc == 15 else 123) or data[5] != expected:
            raise RtuFramingError("Invalid RTU write quantity/byte count")
        return 6 + data[5]
    if fc in (20, 21):
        if len(data) < 2:
            return 0
        if not 7 <= data[1] <= (245 if fc == 20 else 251):
            raise RtuFramingError("Invalid RTU file-record byte count")
        return 2 + data[1]
    if fc == 23:
        if len(data) < 10:
            return 0
        count = int.from_bytes(data[7:9], "big")
        if not 1 <= count <= 121 or data[9] != count * 2:
            raise RtuFramingError("Invalid RTU read/write byte count")
        return 10 + data[9]
    if fc == 43:
        if len(data) < 2:
            return 0
        if data[1] == 14:
            return 4
    # Diagnostics includes variable-length return-query-data; its boundary
    # cannot be inferred from TCP packet boundaries or an inter-byte delay.
    raise RtuFramingError(f"Unsupported or ambiguous RTU function 0x{fc:02x}; use transparent mode")


def _is_fast_scan_request(request: bytes) -> bool:
    return len(request) == 5 and request[0] == 0xFD and request[1] in (0x46, 0x60) and request[2] in (1, 2)


def _rtu_request_length(data: bytes) -> int:
    if not data:
        return 0
    offset = 1
    if data[0] == 0xFD:
        if len(data) < 3:
            return 0
        outer = data[1]
        if outer not in (0x46, 0x60):
            raise RtuFramingError("Unsupported FastModbus function")
        if data[2] in (1, 2) or (outer == 0x46 and data[2] == 4):
            return 5
        if data[2] != 8:
            raise RtuFramingError("Unsupported FastModbus command; use transparent mode")
        offset = 7
        if outer == 0x60:
            if len(data) <= offset:
                return 0
            if data[offset] not in (1, 2, 3, 4):
                raise RtuFramingError("Legacy FastModbus permits serial-addressed reads only")
    elif data[0] > 247:
        raise RtuFramingError("Invalid RTU unit address")
    length = _request_pdu_length(data[offset:])
    return offset + length + 2 if length else 0


async def _read_rtu_request(reader):
    # readexactly leaves subsequent requests in StreamReader; no TCP read or
    # silence boundary becomes an accidental UART transaction.
    data = await asyncio.wait_for(reader.readexactly(1), timeout=30.0)
    try:
        async with asyncio.timeout(5.0):
            while not (length := _rtu_request_length(data)):
                data += await reader.readexactly(1)
            if length > 262:
                raise RtuFramingError("RTU request exceeds maximum frame size")
            data += await reader.readexactly(length - len(data))
    except asyncio.IncompleteReadError as exc:
        raise RtuFramingError("Incomplete RTU request") from exc
    if not _check_crc(data):
        raise RtuFramingError("Invalid RTU request CRC")
    return data


async def _drain_on_cancel(future):
    """Cancellation must not outlive an executor operation or teardown task."""
    cancelled = False
    while True:
        try:
            result = await asyncio.shield(future)
            break
        except asyncio.CancelledError:
            if future.cancelled():
                raise
            cancelled = True
        except BaseException:
            if cancelled:
                raise asyncio.CancelledError from None
            raise
    if cancelled:
        raise asyncio.CancelledError
    return result


def _enable_peer_keepalive(sock):
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_KEEPALIVE, 1)
    for name, value in (("TCP_KEEPIDLE", 60), ("TCP_KEEPINTVL", 10), ("TCP_KEEPCNT", 3)):
        option = getattr(socket, name, None)
        if option is not None:
            try:
                sock.setsockopt(socket.IPPROTO_TCP, option, value)
            except OSError as exc:
                if exc.errno not in (errno.ENOPROTOOPT, errno.EOPNOTSUPP):
                    raise
                log.debug("%s unavailable, using kernel default: %s", name, exc)


class _GatewayLifecycle:
    def _init_lifecycle(self):
        self._handlers = {}
        self._stopping = False
        self._stop_task = None
        self._rx_task = None

    def _accept_client(self, reader, writer):
        if self._stopping:
            writer.close()
            return
        try:
            _enable_peer_keepalive(writer.get_extra_info('socket'))
        except OSError as exc:
            self._stats.errors += 1
            self._stats.last_error = f"Cannot configure TCP keepalive: {exc}"
            log.warning("[%s] %s", self.port_name, self._stats.last_error)
            writer.close()
            return
        task = asyncio.create_task(self._handle_client(reader, writer))
        self._handlers[task] = writer
        task.add_done_callback(lambda done: self._handlers.pop(done, None))

    async def _io(self, function, *args):
        future = asyncio.get_running_loop().run_in_executor(self._executor, function, *args)
        return await _drain_on_cancel(future)

    async def stop(self):
        if self._stop_task is None:
            self._stopping = True
            self._stop_task = asyncio.create_task(self._stop_all())
        await _drain_on_cancel(self._stop_task)

    async def _stop_all(self):
        # close() prevents new accepts before taking the handler snapshot.
        server, self._server = self._server, None
        if server:
            server.close()
        tasks = list(self._handlers)
        for writer in list(self._handlers.values()):
            writer.close()
        if self._rx_task is not None:
            tasks.append(self._rx_task)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self._handlers.clear()
        self._rx_task = None
        if server:
            try:
                await server.wait_closed()
            except Exception as exc:
                self._stats.errors += 1
                self._stats.last_error = str(exc)

# ── MBAP helpers ──────────────────────────────────────────────────────────────

MBAP_LEN = 6  # bytes in Modbus TCP header

# Wiren Board Fast Modbus probe identifiers
_FM_PROBE_PAYLOAD = b"WB-FAST-MODBUS?"
_FM_PROBE_RESP    = b"WB-FAST-MODBUS-OK"

def _parse_mbap_header(raw: bytes):
    """Return (transaction_id, protocol_id, length) or None if too short."""
    if len(raw) < MBAP_LEN:
        return None
    return struct.unpack('>HHH', raw[:MBAP_LEN])

def _build_mbap_response(tid: int, unit_id: int, pdu: bytes) -> bytes:
    length = 1 + len(pdu)
    return struct.pack('>HHH', tid, 0, length) + bytes([unit_id]) + pdu

# ── Inter-frame gap ───────────────────────────────────────────────────────────

def _inter_frame_sec(baudrate: int) -> float:
    """3.5 character times at given baud + 1 ms margin."""
    char_time = 11.0 / max(baudrate, 1)       # 8 data + start + stop + parity
    return max(3.5 * char_time, 0.00175) + 0.001

def _default_serial(port_name: str) -> tuple[int, int]:
    """Factory defaults: (baudrate, stopbits) per COM port."""
    if port_name in ('COM4', 'COM5'):
        return 115200, 1
    return 19200, 1

def _rtu_char_time_s(baudrate: int) -> float:
    return 10.0 / max(baudrate, 300)

def _modbus_read_frame_len(data: bytes) -> int:
    """Expected RTU response length once header bytes are present."""
    if len(data) < 3:
        return 0
    func = data[1]
    if func & 0x80:
        return 5
    if func in (0x01, 0x02, 0x03, 0x04):
        return 3 + int(data[2]) + 2
    if func in (0x06, 0x10):
        return 8
    return 0

def _fast_modbus_frame_len(rem: bytes) -> int:
    """Deterministic length of a Fast Modbus frame, 0 if unknown/partial.

    Legacy outer FC 0x60 uses the same scan layout and serial-addressed reads.
    Do not confuse it with FC 0x46 / subcommand 0x60, which is not discovery.

    Silence-based framing races two-burst replies (arbitration FFs, then the
    frame) under sustained load — the flasher's 601-block by-serial firmware
    flash over modbus_tcp mode lost random blocks to truncated replies.
    Response formats (WB fast modbus):
      FD 46 09 SN4 <inner-pdu> CRC2  — by-serial response; inner: fc + per-fc body
      FD 46 03 SN4 <addr>      CRC2  — scan reply (10 bytes total)
      FD 46 01/02/04           CRC2  — scan cmds / scan end (5 bytes total)
    """
    if len(rem) < 3 or rem[0] != 0xFD or rem[1] not in (0x46, 0x60):
        return 0
    sub = rem[2]
    if sub in (0x01, 0x02, 0x04):
        return 5
    if sub == 0x03:
        return 10
    if sub in (0x08, 0x09):
        if len(rem) < 8:
            return 0
        fc = rem[7]
        if fc & 0x80:
            inner = 2
        elif fc in (0x01, 0x02, 0x03, 0x04):
            if len(rem) < 9:
                return 0
            inner = 2 + rem[8]
        elif rem[1] == 0x46 and fc in (0x06, 0x10):
            inner = 5
        else:
            return 0
        return 3 + 4 + inner + 2
    return 0

def _strip_leading_echo(request: bytes, buf: bytes) -> bytes:
    """Drop a leading full TX echo (== request) from the RX buffer if present.

    Length-based, NOT the old strict-`>` heuristic: a buffer that lands EXACTLY
    on the echo (len == len(request), e.g. an absent device echoing our own TX
    on half-duplex RS-485) is also stripped, yielding b'' → a clean timeout
    instead of a phantom framed echo. Conscious trade (plan Option A): a no-echo
    adapter whose FC06 reply equals the request byte-for-byte is treated as an
    echo — a case that cannot occur on the always-echoing A40i on-board RS-485.
    """
    if len(request) > 0 and buf[:len(request)] == request:
        return buf[len(request):]
    return buf

def _extract_rtu_response(request: bytes, buf: bytes) -> bytes | None:
    """Return the complete RTU response frame from the RX buffer, else None.

    Half-duplex RS-485 prepends the TX echo, so buf == [echo][response]. While
    buf is still a prefix of the outgoing request the echo is in flight — NEVER
    frame it (this closes the exact-8-byte-echo boundary where the old loop
    framed echo[:5], failed CRC, and hid the device). Once buf diverges from or
    exceeds the request, the echo (== len(request) leading bytes) is consumed by
    its known length and the remainder framed by _modbus_read_frame_len.
    """
    if len(request) > 0 and request.startswith(buf):
        return None  # buf is still a (partial or exactly-full) echo in flight
    rem = _strip_leading_echo(request, buf)
    # Fast Modbus / Wiren Board replies prefix the frame with 0xFF arbitration
    # padding; strip it before framing. A valid RTU reply starts with the slave
    # address (1..247), never 0xFF — so leading 0xFF is always padding. Without
    # this, _modbus_read_frame_len reads the second 0xFF as a function code
    # (0xFF & 0x80 set) → returns 5 → the reply is truncated to 5 bytes, hiding
    # the real frame (1.0.5.69 reworked this echo/framing path). Raw-RTU device
    # scan / fast-scan through the gateway therefore needs transparent or
    # rtu_over_tcp mode.
    rem = rem.lstrip(b'\xff')
    if _is_fast_scan_request(request):
        if len(rem) < 3 or rem[:2] != request[:2] or rem[2] not in (3, 4):
            return None
        length = 10 if rem[2] == 3 else 5
        if len(rem) >= length and _check_crc(rem[:length]):
            return rem[:length]
        return None
    if not rem or not (1 <= rem[0] <= 247):
        # Fast-modbus FD 46 frames: frame deterministically by structure — the
        # silence heuristic truncated two-burst replies under sustained load
        # (by-serial firmware flash over modbus_tcp mode).
        flen46 = _fast_modbus_frame_len(rem)
        if flen46 and len(rem) >= flen46:
            return rem[:flen46]
        # empty, partial FD 46, or unknown marker: let the exchange loop's
        # silence/deadline path return the whole 0xFF-stripped remainder.
        return None
    flen = _modbus_read_frame_len(rem)
    if flen and len(rem) >= flen:
        return rem[:flen]
    return None

# ── Serial worker (blocking, thread-safe) ─────────────────────────────────────

class SerialWorker:
    """Synchronous serial port wrapper; use with run_in_executor from asyncio."""

    def __init__(self, port_name: str, cfg: dict):
        self.port_name = port_name
        self.dev       = f"/dev/{port_name}"
        self._cfg      = cfg
        self._ser: serial.Serial | None = None
        self._lock     = threading.Lock()
        def_baud, def_stop = _default_serial(port_name)
        self._def_baud = def_baud
        self._def_stop = def_stop
        self._gap      = _inter_frame_sec(cfg.get('baudrate', def_baud))
        self._pending_rx: bytes = b''   # for transparent read_pending()

    # ── serial.Serial attribute maps ──────────────────────────────────────────
    _PARITY_MAP = {
        'none': serial.PARITY_NONE,
        'even': serial.PARITY_EVEN,
        'odd':  serial.PARITY_ODD,
    }
    _STOPBITS_MAP = {
        1:   serial.STOPBITS_ONE,
        1.5: serial.STOPBITS_ONE_POINT_FIVE,
        2:   serial.STOPBITS_TWO,
    }

    def open(self):
        baudrate = int(self._cfg.get('baudrate', self._def_baud))
        parity   = self._PARITY_MAP.get(
            str(self._cfg.get('parity', 'none')).lower(), serial.PARITY_NONE
        )
        stopbits = self._STOPBITS_MAP.get(
            self._cfg.get('stopbits', self._def_stop), serial.STOPBITS_ONE
        )
        databits = int(self._cfg.get('databits', 8))
        self._gap = _inter_frame_sec(baudrate)

        self._ser = serial.Serial(
            port=self.dev,
            baudrate=baudrate,
            bytesize=databits,
            parity=parity,
            stopbits=stopbits,
            timeout=0.05,
            write_timeout=1.0,
            exclusive=True,
        )
        log.info("Opened %s at %d baud %s%s%s",
                 self.dev, baudrate,
                 self._cfg.get('databits', 8),
                 {'none': 'N', 'even': 'E', 'odd': 'O'}.get(
                     str(self._cfg.get('parity', 'none')).lower(), 'N'),
                 self._cfg.get('stopbits', self._def_stop))

    def close(self):
        if self._ser and self._ser.is_open:
            self._ser.close()

    # 2.5 s, not 1.0: bootloader flash-write ACKs on long by-serial FC16 frames
    # can exceed 1 s; the MBAP client's own deadline still governs overall.
    def exchange(self, request: bytes, response_timeout: float = 1.0) -> bytes:
        """Send bytes on RS-485, receive Modbus RTU response. Blocking, thread-safe."""
        with self._lock:
            if not self._ser or not self._ser.is_open:
                raise RuntimeError("Port not open")
            try:
                time.sleep(self._gap)
                self._ser.reset_input_buffer()
                self._ser.write(request)
                self._ser.flush()
            except serial.SerialException as exc:
                raise RuntimeError(f"Write error: {exc}") from exc

            baudrate = int(self._cfg.get('baudrate', self._def_baud))
            char_time = _rtu_char_time_s(baudrate)
            post_send = max(0.001, min(0.02, char_time * 3.5 + 0.002))
            time.sleep(post_send)

            deadline = time.monotonic() + response_timeout
            buf = b""
            last_recv = time.monotonic()
            fast_scan = _is_fast_scan_request(request)
            silence = max(0.02, char_time * 3.5)

            while time.monotonic() < deadline:
                waiting = self._ser.in_waiting
                if waiting:
                    buf += self._ser.read(max(waiting, 1))
                    last_recv = time.monotonic()
                    frame = _extract_rtu_response(request, buf)
                    if frame is not None:
                        time.sleep(self._gap)
                        return frame
                elif buf and not fast_scan and (time.monotonic() - last_recv) >= silence:
                    # RX went quiet — frame whatever complete response we have
                    frame = _extract_rtu_response(request, buf)
                    if frame is not None:
                        time.sleep(self._gap)
                        return frame
                    break
                else:
                    time.sleep(0.001)

            # deadline / silence break: consume the echo and the fast-modbus
            # 0xFF arbitration padding, return the remainder
            # (b'' ⇒ handler emits a clean Modbus exception 11, never a phantom)
            rem = _strip_leading_echo(request, buf).lstrip(b'\xff')
            time.sleep(self._gap)
            # Arbitration can leave a long gap; never forward a partial scan
            # identity or a foreign response as the result of this request.
            return b'' if fast_scan else rem

    def write_raw(self, data: bytes):
        """Write raw bytes without awaiting a response (transparent TX)."""
        with self._lock:
            if self._ser and self._ser.is_open:
                self._ser.reset_input_buffer()
                self._ser.write(data)
                self._ser.flush()

    def read_pending(self) -> bytes:
        """Return any bytes waiting in RX buffer (non-blocking). Used by transparent mode."""
        if not self._ser or not self._ser.is_open:
            return b''
        try:
            waiting = self._ser.in_waiting
            if waiting:
                return self._ser.read(waiting)
        except Exception:
            pass
        return b''

# ── Port statistics ────────────────────────────────────────────────────────────

class PortStats:
    __slots__ = ('bytes_tx', 'bytes_rx', 'requests', 'errors',
                 'tcp_clients', 'started_at', 'last_error', 'refused', 'last_downstream_identity')

    def __init__(self):
        self.bytes_tx    = 0
        self.bytes_rx    = 0
        self.requests    = 0
        self.errors      = 0
        self.tcp_clients = 0
        self.started_at  = time.time()
        self.last_error  = ""
        # Connections turned away by allow_from. Published so the restriction is
        # visible in the panel and to any status.json reader, not only in the
        # journal — an allow-list nobody can see working is one nobody trusts.
        self.refused     = 0
        self.last_downstream_identity = None

    def observe_downstream_identity(self, request: bytes, response: bytes) -> None:
        """Record one checked scan response, never a guess from holding words."""
        if not _is_fast_scan_request(request) or not _check_crc(request):
            return
        frame = response.lstrip(b'\xff')
        if len(frame) != 10 or frame[:2] != request[:2] or frame[2] != 3 or not _check_crc(frame):
            return
        serial_number = int.from_bytes(frame[3:7], "big")
        unit = frame[7]
        if serial_number in (0, 0xFFFFFFFF) or not 1 <= unit <= 248:
            return
        self.last_downstream_identity = {
            "unit": unit,
            "serial": serial_number,
            "serial_decimal": str(serial_number),
            "serial_hex": f"0x{serial_number:08X}",
            "outer_fc": frame[1],
            "observed_at": time.time(),
        }

    def to_dict(self) -> dict:
        summary = {
            "bytes_tx":    self.bytes_tx,
            "bytes_rx":    self.bytes_rx,
            "requests":    self.requests,
            "errors":      self.errors,
            "tcp_clients": self.tcp_clients,
            "uptime_s":    int(time.time() - self.started_at),
            "last_error":  self.last_error,
            "refused":     self.refused,
        }
        if self.last_downstream_identity is not None:
            summary["last_downstream_identity"] = self.last_downstream_identity.copy()
        return summary

# ── Lock file ─────────────────────────────────────────────────────────────────

class PortLock:
    """Broker-owned scope plus a transferred kernel lock descriptor.

    At boot `After=sa02m-port-coordinator.service` orders us behind the broker,
    but a lease is only answerable once its control socket listens, so an
    outage (socket absent / refused / silent) is retried for a bounded window
    before the port is declared failed. The daemon retries MQTT startup
    separately from lease conflicts, which require operator action.
    """

    RETRIES = 10
    RETRY_DELAY = 0.5

    def __init__(self, port_name: str, socket_path: str | None = None):
        self.port_name = port_name
        self.socket_path = socket_path
        self._lease = None
        self._pending_retry = None
        self.error = ""

    def acquire(self, cancel=None):
        package = str(Path(__file__).resolve().parent.parent / "sa02m-port-coordinator")
        if package not in sys.path:
            sys.path.insert(0, package)
        from sa02m_ports import CoordinatorUnavailable, Lease
        for attempt in range(self.RETRIES + 1):
            device = "/dev/" + self.port_name
            opts = {} if cancel is None else {"cancel_acquire": cancel}
            if self.socket_path is not None:
                opts["socket_path"] = self.socket_path
            lease = Lease(device, "gateway", **opts)
            if cancel is not None:
                self._pending_retry = lease
            try:
                lease.__enter__()
            except CoordinatorUnavailable as exc:
                self.error = str(exc)
                if cancel is not None or attempt >= self.RETRIES:
                    return False
                time.sleep(self.RETRY_DELAY)
            except Exception as exc:
                self.error = str(exc)
                return False
            else:
                self._lease = lease
                self.error = ""
                return True
            finally:
                self._pending_retry = None
        return False

    def interrupt_retry(self):
        lease = self._pending_retry
        if lease is not None:
            lease.interrupt_acquire()

    def release(self):
        if self._lease is not None:
            lease, self._lease = self._lease, None
            cancel = getattr(lease, "cancel_acquire", None)
            if cancel is not None and cancel.is_set():
                lease.close(deadline=time.monotonic() + 3)
            else:
                lease.close()

    @staticmethod
    def mqtt_ready_for_retry():
        from sa02m_ports.broker import MQTT_PAUSE_SOCKET, MQTT_UNIT, System
        # Probing without a request changes no pause or lease state. This avoids
        # rewriting the broker's durable journal while MQTT is still starting.
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as probe:
            probe.setblocking(False)
            try:
                probe.connect(MQTT_PAUSE_SOCKET)
                return True
            except (FileNotFoundError, ConnectionRefusedError, BlockingIOError):
                pass
        return not System().active(MQTT_UNIT)

# ── Modbus TCP gateway ────────────────────────────────────────────────────────

class ModbusTcpGateway(_GatewayLifecycle):
    """Modbus TCP server: MBAP ↔ RTU, one in-flight request per port."""

    def __init__(self, port_name: str, cfg: dict,
                 worker: SerialWorker, stats: PortStats,
                 executor: ThreadPoolExecutor):
        self.port_name    = port_name
        self._worker      = worker
        self._stats       = stats
        self._executor    = executor
        self._tcp_port    = int(cfg.get('tcp_port', 502))
        self._fm_probe    = bool(cfg.get('fast_modbus_probe', True))
        self._bind        = _parse_bind(cfg.get('bind'))
        self._allow       = _parse_allow_from(cfg.get('allow_from'))
        self._server      = None
        self._init_lifecycle()
        self._req_lock    = asyncio.Lock()  # one RTU exchange at a time

    async def start(self):
        self._server = await asyncio.start_server(
            self._accept_client, self._bind, self._tcp_port,
            limit=1024,
            reuse_address=True,
        )
        log.info("[%s] Modbus TCP server on %s:%d (%s)", self.port_name,
                 self._bind, self._tcp_port,
                 _access_summary(self._bind, self._allow))

    async def _handle_client(self,
                              reader: asyncio.StreamReader,
                              writer: asyncio.StreamWriter):
        if _refuse_peer(self.port_name, self._allow, self._stats, writer):
            return
        peer = writer.get_extra_info('peername')
        log.info("[%s] Modbus TCP connect from %s", self.port_name, peer)
        self._stats.tcp_clients += 1
        try:
            await self._client_loop(reader, writer)
        except (asyncio.IncompleteReadError, ConnectionResetError, BrokenPipeError):
            pass
        except Exception as exc:
            log.warning("[%s] client error: %s", self.port_name, exc)
            self._stats.errors += 1
            self._stats.last_error = str(exc)
        finally:
            self._stats.tcp_clients -= 1
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass
            log.info("[%s] Modbus TCP disconnect %s", self.port_name, peer)

    async def _client_loop(self, reader, writer):
        while True:
            # Read MBAP header (6 bytes)
            try:
                header = await asyncio.wait_for(
                    reader.readexactly(MBAP_LEN), timeout=30.0
                )
            except asyncio.TimeoutError:
                break

            parsed = _parse_mbap_header(header)
            if parsed is None:
                break
            tid, pid, length = parsed

            # 260, not the spec-strict 253: a Fast-Modbus by-serial data block
            # (FD 46 08 + SN4 wrapping an FC16 123-reg write) arrives as a
            # 259-byte MBAP body — the flasher's by-serial firmware flash over
            # modbus_tcp mode was impossible at 253 (the connection dropped
            # here on every data block). Standard Modbus PDUs stay ≤ 253.
            if length < 1 or length > 260:
                log.warning("[%s] invalid MBAP length %d", self.port_name, length)
                break

            body = await asyncio.wait_for(
                reader.readexactly(length), timeout=5.0
            )
            unit_id = body[0]
            pdu     = body[1:]
            if not pdu:
                continue
            fc = pdu[0]

            # Fast Modbus probe: FC=0x47, unit_id=0x00, payload="WB-FAST-MODBUS?"
            if (self._fm_probe
                    and fc == 0x47
                    and unit_id == 0x00
                    and pdu[1:1+len(_FM_PROBE_PAYLOAD)] == _FM_PROBE_PAYLOAD):
                resp_pdu = bytes([0x47]) + _FM_PROBE_RESP
                writer.write(_build_mbap_response(tid, unit_id, resp_pdu))
                await writer.drain()
                continue

            # Build RTU frame and exchange with serial port
            async with self._req_lock:
                rtu_req = _append_crc(bytes([unit_id]) + pdu)
                self._stats.bytes_tx += len(rtu_req)

                try:
                    rtu_resp = await asyncio.wait_for(
                        self._io(
                            self._worker.exchange, rtu_req,
                            2.5 if len(rtu_req) > 200 else 1.0,
                        ),
                        timeout=3.5,
                    )
                except asyncio.TimeoutError:
                    rtu_resp = b''

            if not rtu_resp:
                # Modbus exception: gateway target device failed to respond (11)
                writer.write(_build_mbap_response(
                    tid, unit_id, bytes([fc | 0x80, 0x0B])
                ))
                await writer.drain()
                self._stats.errors += 1
                self._stats.last_error = f"RTU timeout ({self.port_name})"
                continue

            # Strip Fast Modbus arbitration prefix byte 0xFF (now also
            # stripped in _extract_rtu_response; kept here as a harmless
            # belt-and-braces for the framed reply). Note: raw-RTU clients
            # (e.g. the PC flasher's serial-over-TCP, fast-scan) must use the
            # transparent or rtu_over_tcp mode — modbus_tcp needs an MBAP
            # header and cannot carry a raw FD 46 fast-modbus frame.
            while rtu_resp and rtu_resp[0] == 0xFF:
                rtu_resp = rtu_resp[1:]

            if not _check_crc(rtu_resp):
                log.debug("[%s] bad CRC in RTU response", self.port_name)
                writer.write(_build_mbap_response(
                    tid, unit_id, bytes([fc | 0x80, 0x0A])  # exception 10
                ))
                await writer.drain()
                self._stats.errors += 1
                continue

            self._stats.bytes_rx += len(rtu_resp)
            self._stats.requests += 1
            self._stats.observe_downstream_identity(rtu_req, rtu_resp)

            # RTU response → MBAP (strip 2-byte CRC)
            resp_unit = rtu_resp[0]
            resp_pdu  = rtu_resp[1:-2]
            writer.write(_build_mbap_response(tid, resp_unit, resp_pdu))
            await writer.drain()

# ── RTU over TCP gateway ──────────────────────────────────────────────────────

class RtuOverTcpGateway(_GatewayLifecycle):
    """Raw RTU bytes over TCP (no MBAP header). Queue-based serialisation."""

    def __init__(self, port_name: str, cfg: dict,
                 worker: SerialWorker, stats: PortStats,
                 executor: ThreadPoolExecutor):
        self.port_name = port_name
        self._worker   = worker
        self._stats    = stats
        self._executor = executor
        self._tcp_port = int(cfg.get('tcp_port', 8502))
        self._bind     = _parse_bind(cfg.get('bind'))
        self._allow    = _parse_allow_from(cfg.get('allow_from'))
        self._server   = None
        self._init_lifecycle()
        self._lock     = asyncio.Lock()

    async def start(self):
        self._server = await asyncio.start_server(
            self._accept_client, self._bind, self._tcp_port,
            limit=1024,
            reuse_address=True,
        )
        log.info("[%s] RTU-over-TCP server on %s:%d (%s)", self.port_name,
                 self._bind, self._tcp_port,
                 _access_summary(self._bind, self._allow))

    async def _handle_client(self, reader, writer):
        if _refuse_peer(self.port_name, self._allow, self._stats, writer):
            return
        peer = writer.get_extra_info('peername')
        log.info("[%s] RTU-over-TCP connect from %s", self.port_name, peer)
        self._stats.tcp_clients += 1
        try:
            while True:
                try:
                    data = await _read_rtu_request(reader)
                except asyncio.TimeoutError:
                    self._stats.errors += 1
                    self._stats.last_error = "RTU request read timeout"
                    break
                if not data:
                    break

                async with self._lock:
                    self._stats.bytes_tx += len(data)
                    try:
                        resp = await asyncio.wait_for(
                            self._io(
                                self._worker.exchange, data,
                                2.5 if len(data) > 200 else 1.0,
                            ),
                            timeout=3.0,
                        )
                    except asyncio.TimeoutError:
                        resp = b''

                if resp:
                    self._stats.bytes_rx += len(resp)
                    self._stats.requests += 1
                    self._stats.observe_downstream_identity(data, resp)
                    writer.write(resp)
                    await writer.drain()
        except (ConnectionResetError, asyncio.IncompleteReadError, BrokenPipeError):
            pass
        except Exception as exc:
            self._stats.errors += 1
            self._stats.last_error = str(exc)
        finally:
            self._stats.tcp_clients -= 1
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass

# ── Transparent gateway ───────────────────────────────────────────────────────

class TransparentGateway(_GatewayLifecycle):
    """Raw bytes bidirectional bridge; RS-485 RX fan-out to all TCP clients."""

    def __init__(self, port_name: str, cfg: dict,
                 worker: SerialWorker, stats: PortStats,
                 executor: ThreadPoolExecutor):
        self.port_name  = port_name
        self._worker    = worker
        self._stats     = stats
        self._executor  = executor
        self._tcp_port  = int(cfg.get('tcp_port', 9502))
        self._bind      = _parse_bind(cfg.get('bind'))
        self._allow     = _parse_allow_from(cfg.get('allow_from'))
        self._server    = None
        self._init_lifecycle()
        self._clients: set[asyncio.StreamWriter] = set()
        self._stop_evt  = asyncio.Event()

    async def start(self):
        self._stop_evt.clear()
        self._server = await asyncio.start_server(
            self._accept_client, self._bind, self._tcp_port,
            limit=1024,
            reuse_address=True,
        )
        self._rx_task = asyncio.create_task(self._serial_read_loop(), name=f"ser-rx-{self.port_name}")
        log.info("[%s] Transparent server on %s:%d (%s)", self.port_name,
                 self._bind, self._tcp_port,
                 _access_summary(self._bind, self._allow))

    async def _handle_client(self, reader, writer):
        if _refuse_peer(self.port_name, self._allow, self._stats, writer):
            return
        peer = writer.get_extra_info('peername')
        log.info("[%s] Transparent connect from %s", self.port_name, peer)
        self._clients.add(writer)
        self._stats.tcp_clients += 1
        try:
            while not self._stop_evt.is_set():
                data = await reader.read(1024)
                if not data:
                    break
                self._stats.bytes_tx += len(data)
                await self._io(self._worker.write_raw, data)
        except (ConnectionResetError, asyncio.IncompleteReadError, BrokenPipeError):
            pass
        except Exception as exc:
            self._stats.errors += 1
            self._stats.last_error = str(exc)
        finally:
            self._clients.discard(writer)
            self._stats.tcp_clients -= 1
            try:
                writer.close()
                await asyncio.wait_for(writer.wait_closed(), timeout=1.0)
            except Exception:
                pass

    async def _serial_read_loop(self):
        """Poll serial RX and fan-out to all connected TCP clients."""
        while not self._stop_evt.is_set():
            try:
                data = await self._io(self._worker.read_pending)
                if data:
                    self._stats.bytes_rx += len(data)
                    # Each socket has its own backlog. Waiting for one to drain
                    # would stop the UART reader and every other subscriber.
                    for writer in tuple(self._clients):
                        try:
                            writer.write(data)
                            if writer.transport.get_write_buffer_size() <= 64 * 1024:
                                continue
                            self._stats.last_error = "Transparent client write backlog exceeded 64 KiB"
                        except (OSError, RuntimeError) as exc:
                            self._stats.last_error = str(exc)
                        self._stats.errors += 1
                        self._clients.discard(writer)
                        writer.transport.abort()
                else:
                    await asyncio.sleep(0.01)
            except Exception as exc:
                log.debug("[%s] serial read loop: %s", self.port_name, exc)
                await asyncio.sleep(0.1)

# ── Per-port coordinator ──────────────────────────────────────────────────────

class PortGateway:
    """Owns the serial worker, lock file and selected gateway type for one port."""

    _GATEWAY_CLASSES = {
        'modbus_tcp':   ModbusTcpGateway,
        'rtu_over_tcp': RtuOverTcpGateway,
        'transparent':  TransparentGateway,
    }

    def __init__(self, port_name: str, cfg: dict, executor: ThreadPoolExecutor):
        self.port_name = port_name
        self.mode      = str(cfg.get('mode', 'disabled'))
        self.enabled   = bool(cfg.get('enabled', False))
        self._cfg      = cfg
        self._executor = executor
        self._lock     = PortLock(port_name)
        self._worker: SerialWorker | None = None
        self._gw = None
        self._state_lock = asyncio.Lock()
        self._stop_task = None
        self._mqtt_retry_task = None
        self._cancel_mqtt_retry = None
        self.stats     = PortStats()

    async def _io(self, function, *args):
        return await _drain_on_cancel(
            asyncio.get_running_loop().run_in_executor(self._executor, function, *args))

    async def start(self, cancel=None) -> bool:
        async with self._state_lock:
            if self._gw is not None:
                return True
            if self._worker is not None:
                raise RuntimeError("Previous UART teardown is incomplete")
            self._stop_task = None
            if not self.enabled or self.mode not in self._GATEWAY_CLASSES:
                return False
            # Invalid access policy must never acquire a physical UART lease.
            try:
                _parse_bind(self._cfg.get('bind'))
                _parse_allow_from(self._cfg.get('allow_from'))
            except AccessConfigError as exc:
                self._record_error(exc)
                return False

            gateway = None
            try:
                args = () if cancel is None else (cancel,)
                if not await self._io(self._lock.acquire, *args):
                    self._record_error(self._lock.error or "Port is busy")
                    return False
                self._worker = SerialWorker(self.port_name, self._cfg)
                await self._io(self._worker.open)
                cls = self._GATEWAY_CLASSES[self.mode]
                gateway = cls(self.port_name, self._cfg,
                              self._worker, self.stats, self._executor)
                await gateway.start()
                self._gw = gateway
                self.stats.last_error = ""
                return True
            except BaseException as exc:
                self._gw = None
                if not (isinstance(exc, asyncio.CancelledError) and cancel is not None and cancel.is_set()):
                    self._record_error(exc)
                # Includes cancellation while acquiring/opening: those threads
                # are drained by _io before cleanup can release the lease.
                await _drain_on_cancel(asyncio.create_task(self._cleanup(gateway)))
                if isinstance(exc, asyncio.CancelledError):
                    raise
                if not isinstance(exc, Exception):
                    raise
                return False

    def _record_error(self, exc):
        self.stats.errors += 1
        self.stats.last_error = str(exc) or "Gateway operation cancelled"
        log.error("[%s] %s", self.port_name, self.stats.last_error)

    def retry_mqtt_startup(self):
        if self._mqtt_retry_task is not None:
            if not self._mqtt_retry_task.done():
                return
            try:
                if not self._mqtt_retry_task.cancelled():
                    self._mqtt_retry_task.result()
            except Exception as exc:
                self._record_error(exc)
            self._mqtt_retry_task = None
        # These two replies from the coordinator denote MQTT startup. Retrying
        # a lease conflict could take a port back from its operator later.
        if self._worker is None and self.stats.last_error in (
            "MQTT pause socket is not ready", "Service is changing state: sa02m-modbus-mqtt.service",
        ):
            self._cancel_mqtt_retry = threading.Event()
            self._mqtt_retry_task = asyncio.create_task(self._retry_when_mqtt_ready())

    async def _retry_when_mqtt_ready(self):
        try:
            ready = await self._io(self._lock.mqtt_ready_for_retry)
        except Exception as exc:
            log.debug("[%s] MQTT readiness unavailable: %s", self.port_name, exc)
            return
        if ready:
            await self.start(self._cancel_mqtt_retry)

    async def _cleanup(self, gateway):
        if gateway is not None:
            await gateway.stop()
        if self._worker is not None:
            # A close failure retains the worker and lease: transferring UART
            # ownership while the descriptor is still open is unsafe.
            await self._io(self._worker.close)
            self._worker = None
        await self._io(self._lock.release)

    async def stop(self):
        if self._stop_task is None:
            self._stop_task = asyncio.create_task(self._stop())
        try:
            await _drain_on_cancel(self._stop_task)
        except Exception:
            self._stop_task = None
            raise

    async def _stop(self):
        if self._mqtt_retry_task is not None:
            if not self._mqtt_retry_task.done():
                self._cancel_mqtt_retry.set()
                self._lock.interrupt_retry()
                self._mqtt_retry_task.cancel()
            await asyncio.gather(self._mqtt_retry_task, return_exceptions=True)
            self._mqtt_retry_task = None
        async with self._state_lock:
            gateway, self._gw = self._gw, None
            try:
                await self._cleanup(gateway)
            except Exception as exc:
                self._record_error(exc)
                raise

    def is_running(self) -> bool:
        return self._gw is not None

# ── Status helpers ────────────────────────────────────────────────────────────

def _write_status(ports: dict[str, 'PortGateway']):
    STATUS_DIR.mkdir(parents=True, exist_ok=True)
    payload = {
        "daemon":    "sa02m-serial-gateway",
        "timestamp": time.time(),
        "ports":     {},
    }
    for name, pg in ports.items():
        payload["ports"][name] = {
            "enabled": pg.enabled,
            "mode":    pg.mode,
            "running": pg.is_running(),
            **pg.stats.to_dict(),
        }
    try:
        tmp = STATUS_FILE.with_suffix('.tmp')
        tmp.write_text(json.dumps(payload, ensure_ascii=False))
        tmp.rename(STATUS_FILE)
    except Exception as exc:
        log.debug("Status write: %s", exc)

# ── sd_notify ─────────────────────────────────────────────────────────────────

def _sd_notify(msg: str):
    sock_path = os.environ.get("NOTIFY_SOCKET", "")
    if not sock_path:
        return
    abstract = sock_path.startswith('@')
    addr = ('\0' + sock_path[1:]) if abstract else sock_path
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as s:
            s.sendto(msg.encode(), addr)
    except Exception:
        pass

# ── Main daemon ────────────────────────────────────────────────────────────────

class GatewayDaemon:
    def __init__(self, config_path: Path):
        self._config_path = config_path
        self._ports: dict[str, PortGateway] = {}
        self._executor    = ThreadPoolExecutor(
            max_workers=12, thread_name_prefix="gw-serial"
        )
        self._reload_flag = False
        self._stop_flag   = False

    def _load_config(self) -> dict:
        with open(self._config_path, encoding='utf-8') as fh:
            return yaml.safe_load(fh) or {}

    async def _start_ports(self, cfg: dict):
        ports_cfg = cfg.get('ports', {}) or {}
        for port_name, port_cfg in ports_cfg.items():
            if not isinstance(port_cfg, dict):
                continue
            pg = PortGateway(port_name, port_cfg, self._executor)
            self._ports[port_name] = pg
            ok = await pg.start()
            if ok:
                log.info("[%s] mode=%s  tcp_port=%s",
                         port_name,
                         port_cfg.get('mode'),
                         port_cfg.get('tcp_port'))

    async def _stop_ports(self):
        results = await asyncio.gather(
            *(pg.stop() for pg in self._ports.values()), return_exceptions=True)
        errors = [result for result in results if isinstance(result, Exception)]
        if errors:
            raise ExceptionGroup("Gateway ports failed to stop", errors)
        self._ports.clear()

    async def run(self):
        try:
            cfg = self._load_config()
        except Exception as exc:
            log.error("Cannot load config %s: %s", self._config_path, exc)
            sys.exit(1)

        try:
            await self._start_ports(cfg)

            _sd_notify("READY=1")
            running = sum(1 for pg in self._ports.values() if pg.is_running())
            log.info("Gateway daemon ready — %d/%d port(s) active",
                     running, len(self._ports))

            loop = asyncio.get_event_loop()
            loop.add_signal_handler(
                signal.SIGHUP,  lambda: setattr(self, '_reload_flag', True))
            loop.add_signal_handler(
                signal.SIGTERM, lambda: setattr(self, '_stop_flag',   True))
            loop.add_signal_handler(
                signal.SIGINT,  lambda: setattr(self, '_stop_flag',   True))

            wd_interval  = 10.0
            last_wd      = time.monotonic()
            last_status  = 0.0

            while not self._stop_flag:
                now = time.monotonic()

                if self._reload_flag:
                    self._reload_flag = False
                    log.info("SIGHUP — reloading config…")
                    await self._stop_ports()
                    try:
                        cfg = self._load_config()
                        await self._start_ports(cfg)
                        running = sum(1 for pg in self._ports.values() if pg.is_running())
                        log.info("Config reloaded — %d/%d port(s) active",
                                 running, len(self._ports))
                    except Exception as exc:
                        log.error("Reload failed: %s", exc)

                if now - last_status >= 5.0:
                    for port in self._ports.values():
                        port.retry_mqtt_startup()
                    _write_status(self._ports)
                    last_status = now

                if now - last_wd >= wd_interval:
                    _sd_notify("WATCHDOG=1")
                    last_wd = now

                await asyncio.sleep(0.5)

        finally:
            log.info("Shutting down...")
            try:
                await _drain_on_cancel(asyncio.create_task(self._stop_ports()))
            finally:
                _write_status(self._ports)
                self._executor.shutdown(wait=True)

# ── Entry point ────────────────────────────────────────────────────────────────

def main():
    parser = argparse.ArgumentParser(
        description="SA-02m RS-485→Ethernet gateway"
    )
    parser.add_argument('--config', default=str(CONFIG_PATH),
                        help='Path to YAML config (default: %(default)s)')
    parser.add_argument('--debug', action='store_true',
                        help='Enable DEBUG logging')
    args = parser.parse_args()

    if args.debug:
        logging.getLogger().setLevel(logging.DEBUG)

    daemon = GatewayDaemon(Path(args.config))
    asyncio.run(daemon.run())


if __name__ == '__main__':
    main()
