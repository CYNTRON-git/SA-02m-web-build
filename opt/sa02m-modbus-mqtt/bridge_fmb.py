"""Fast Modbus event engine for the SA-02m Modbus->MQTT bridge.

FastModbusEventPortManager (FC 0x46 configure_events / poll_events per
port) and its timing constants. References pollers duck-typed only (never
imports the poller/device modules). Split out of modbus_mqtt_bridge.py by the
bridge decompose (backlog "Decompose worklist" — the entry was the
fastest-growing module across three audits).

Event transactions share the classic pollers' serial handle and framing.
"""

from __future__ import annotations

from bridge_serial import ScanHold
from bridge_mqtt import DeviceLiveCache
from bridge_mr02m_map import MR02M_AI_CHANNEL_STRIDE, MR02M_AI_HOLDING_BASE, MR02M_MODULE_TYPES

import sys
import time
import threading
import logging
from collections import deque
from typing import NamedTuple

from bridge_serial import (
    FMB_EVT_COIL, FMB_EVT_DISCRETE, FMB_EVT_HOLDING, FMB_EVT_INPUT,
    FMB_EVT_REBOOT,
    ModbusSerial, build_fmb_poll_events,
    build_fmb_configure_events, build_fmb_configure_events_wb, crc16,
)


def _get_port(port_path: str, baudrate: int, stopbits: int):
    """Resolve get_port through the entry module at call time.

    Not a plain import, for two reasons:
    * tests patch modbus_mqtt_bridge.get_port (test_ce_power_poll) and the
      patch must reach these call sites;
    * under systemd the entry runs as __main__ — importing it by name would
      execute it twice, so it is looked up in sys.modules, never imported.
    """
    entry = sys.modules.get("modbus_mqtt_bridge") or sys.modules["__main__"]
    if stopbits == 1:
        return entry.get_port(port_path, baudrate)
    return entry.get_port(port_path, baudrate, stopbits)


# ── Fast Modbus (wb-mqtt-serial serial_client*.cpp / modbus_ext_common.cpp) ───
# ReadEventsPeriod @≥115200 → 50 ms; event burst ≤ MAX_POLL_TIME 100 ms;
# 0x12 ends burst only; classic = separate TimeBalancer POLLING task;
# sporadic-only insurance ≥500 ms; BALANCING_THRESHOLD 500 ms → Force poll.
FMB_EVENT_PERIOD_S = 0.05
FMB_EVENT_BURST_S = 0.10          # MAX_POLL_TIME
FMB_INSURANCE_POLL_S = 0.5        # DEFAULT_SPORADIC_ONLY_READ_RATE_LIMIT
FMB_BALANCING_THRESHOLD_S = 0.5   # BALANCING_THRESHOLD
FMB_MAX_POLL_TIME_S = 0.10        # MAX_POLL_TIME (events + classic slice)
FMB_RECONFIGURE_BACKOFF_S = 15.0  # first retry after a failed configure pass
                                  # (same order as the initial-offline
                                  # next_fmb_retry throttle in the run loop)
FMB_UNSUPPORTED_BACKOFF_MAX_S = 900.0  # ceiling of the doubling backoff: a
                                  # slave that answers classic polls but never
                                  # ACKs configure_events costs one pass per
                                  # 15 min, not per 15 s (bench 1.135 COM2,
                                  # docs/contracts/fmb-event-wire.md §2)
FMB_UNPARSED_LOG_PERIOD_S = 10.0  # unparsable-frame log throttle: the burst
                                  # loop runs at 20 Hz, so an unthrottled line
                                  # would write ~20 journal records/s per port

# CE-02m-3 event wire by firmware version (HR320..323) — the table and the
# upper-port wedge behind the floor: docs/contracts/fmb-event-wire.md §3.
CE_FMB_WB_MIN_FW = (1, 0, 6, 13)
DTV_FMB_WB_MIN_FW = (1, 0, 1, 49)
# From this DTV firmware the device samples its event sources in its own
# 1 Hz cycle; up to 1.0.2.6 the FC04 handler formed them (contract §3).
DTV_FMB_SAMPLER_FW = (1, 0, 2, 7)
CE_FMB_POWER_EVENTS_FW = (1, 0, 7, 6)   # P/Q/S/f/PF events on by default
CE_FMB_S32_FW = (1, 0, 7, 19)
CE_FMB_POWER_RANGE = (FMB_EVT_INPUT, 518, 29)
CE_FMB_POWER_DISABLE_RANGE = CE_FMB_POWER_RANGE   # historical import name


def ce_power_event_width(reg: int) -> int:
    if 518 <= reg < 542 and reg % 2 == 0:
        return 4
    return 2 if 542 <= reg <= 546 else 0


def _fmt_fw(fw) -> str:
    return ".".join(str(v) for v in fw) if fw else "unknown"


def fmb_configure_reply_mask(resp: bytes, addr: int) -> bytes | None:
    """Mask bytes of a configure_events reply
    `[addr][0x46][0x18][MASK_LEN][mask…][CRC]`, or None when no CRC-valid
    reply is found. Leading arbitration bytes are skipped."""
    # Unicast: allow recessive bytes, never a CRC-valid slice of a longer
    # response (two replies together cannot prove which request was ACKed).
    frame = bytes(resp or b"").lstrip(b"\xff")
    if (len(frame) < 6 or frame[0] != addr or frame[1:3] != b"\x46\x18"
            or len(frame) != 6 + frame[3]
            or crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little")):
        return None
    return frame[4:-2]


def fmb_expected_mask(requested: list[tuple[int, int | bytes]]) -> bytes:
    """Post-apply mask the WB contract promises for [(count, setting)]: one
    bit per register (set = enabled), ceil(count/8) bytes per range, LSB
    first, each range byte-aligned."""
    out = bytearray()
    for count, setting in requested:
        settings = setting if isinstance(setting, bytes) else bytes([setting] * count)
        if len(settings) != count:
            raise ValueError("priority list length differs from register count")
        for i in range(0, count, 8):
            out.append(sum(1 << j for j, value in enumerate(settings[i:i + 8]) if value))
    return bytes(out)


def fmb_configure_reply_confirms(resp: bytes, addr: int,
                                 requested: list[tuple[int, int | bytes]]) -> bool:
    """True only when the reply's mask equals the requested state on every
    requested register (padding bits past COUNT are not compared)."""
    return _mask_confirms(fmb_configure_reply_mask(resp, addr), requested)


def _mask_confirms(mask, requested) -> bool:
    want = fmb_expected_mask(requested)
    if mask is None or len(mask) != len(want):
        return False
    pos = 0
    for count, _setting in requested:
        for i in range(0, count, 8):
            used = (1 << min(8, count - i)) - 1
            if (mask[pos] ^ want[pos]) & used:
                return False
            pos += 1
    return True


_WB_CONTROL_WIDTH = {1: 1, 2: 1, 3: 2, 4: 2, 0x0f: 0}
_MR_AI_EVENT_RANGES = {
    (FMB_EVT_INPUT, MR02M_AI_HOLDING_BASE + 3, (ai - 1) * MR02M_AI_CHANNEL_STRIDE + 1)
    for _, _, _, ai in MR02M_MODULE_TYPES.values() if ai
}


class _WbEvent(NamedTuple):
    slave: int
    wire: int
    reg: int
    value: int
    width: int

    @property
    def kind(self) -> int:
        return FMB_EVT_REBOOT if self.wire == 0x0f else self.wire - 1

    @property
    def fits_control(self) -> bool:
        return self.width == _WB_CONTROL_WIDTH[self.wire]


class FastModbusEventPortManager:
    """Wire-protocol helper for one RS-485 port (no own thread).

    Owned by PortCycleScheduler — same role as TSerialClientEventsReader
    inside TSerialClientRegisterAndEventsReader.
    """
    POLL_TIMEOUT = 0.25
    MAX_DATA_LEN = 128

    def __init__(self, port_path: str, baudrate: int, stopbits: int = 1):
        self._port_path = port_path
        self._baudrate = baudrate
        self._stopbits = stopbits
        self._devices: dict[int, dict] = {}
        self._template_addresses: deque[int] = deque()
        self._next_template_probe = 0.0
        self._ack_slave: int = 0
        self._ack_flag:  int = 0
        self._last_poll_answered = False
        self._poll_observation = None
        # Start time of the poll that FIRST carried the last DATA batch: a
        # byte-identical replay keeps the original time (see _poll_once).
        self._poll_origin = None
        # The addressed (legacy, MR <= 1.0.12.23) empty reply's sender of the
        # last poll; _poll_empty_slaves is the boundary set BOTH END formats
        # feed, and the one the burst loop acts on.
        self._poll_empty_slave = None
        self._poll_empty_slaves: set[int] = set()
        self._last_poll_target = 0
        self._full_data_run = 0
        self._full_bus_poll_due = False
        self._confirm_repeated = False
        self._poll_decoded_wb = False
        # Event-record generation per slave: True = WB grammar, False = legacy.
        # Authoritative source is the configure_events handshake; the parser
        # only fills it in for a slave nothing is known about yet
        # (docs/contracts/fmb-event-wire.md).
        self._wb_frame_slaves: dict[int, bool] = {}
        # slave → (last log monotonic, suppressed count) for unparsable frames.
        self._unparsed_log: dict[int, tuple[float, int]] = {}
        self._stop = threading.Event()
        self.line_return_pending = threading.Event()
        self._log = logging.getLogger(f"fmb.{port_path.replace('/dev/', '')}")
        if baudrate >= 115200:
            self._event_period_s = 0.05
        elif baudrate >= 38400:
            self._event_period_s = 0.10
        else:
            self._event_period_s = 0.20

    @property
    def event_period_s(self) -> float:
        return self._event_period_s

    def has_devices(self) -> bool:
        return bool(self._devices)

    def has_configured(self) -> bool:
        return any(d.get("configured") for d in self._devices.values())

    def register_device(self, addr: int, device_id: str,
                        ranges: list[tuple[int, int, int]],
                        dispatch, poller=None, dev_type: str = "",
                        wire_mode: str = "auto") -> None:
        """ranges from poller.fmb_event_ranges(); dispatch = fmb_dispatch.

        dev_type + wire_mode (yaml `fmb_event_wire`: auto|wb|legacy) pick the
        configure_events form — see _configure_contracts().
        """
        mode = str(wire_mode or "auto").strip().lower()
        if mode not in ("auto", "wb", "legacy"):
            self._log.warning(
                "fmb_event_wire=%r addr=%d not recognized — using auto",
                wire_mode, addr)
            mode = "auto"
        self._devices[addr] = {
            "id": device_id,
            "ranges": list(ranges),
            "pending": list(ranges),
            # Ranges the firmware answered with a CRC-valid all-zero mask to
            # an enable request: "no producer here". Not retried until the
            # device reboots (0x0F), the range map changes or the line comes
            # back (docs/contracts/fmb-event-wire.md).
            "unsupported": [],
            "dispatch": dispatch,
            "poller": poller,
            "type": str(dev_type or "").strip().lower(),
            "wire_mode": mode,
            "configured": False,
            "retry_at": 0.0,
            "fail_passes": 0,
            # CE only: the firmware the last contract choice was made on, the
            # version whose "no 0x18" line was already logged, and whether the
            # power-event disable refusal / a raising version getter was
            # already logged.
            "fw": None,
            "fw_gate_logged": "",
            "power_off_warned": False,
            "fw_getter_logged": False,
            # True when the last pass put no 0x18 on the bus at all.
            "wire_blocked": False,
        }
        # A module reflashed since the last registration may have swapped
        # generations — start from "nothing known", let the handshake decide.
        self._wb_frame_slaves.pop(addr, None)
        if addr in self._template_addresses:
            self._template_addresses.remove(addr)
        if self._devices[addr]["type"] == "template" and mode != "legacy":
            self._template_addresses.append(addr)

    def _check_line(self) -> None:
        if self.line_return_pending.is_set():
            raise ScanHold()

    def _exchange(self, ser: ModbusSerial, frame: bytes, minimum: int,
                  maximum: int, timeout: float) -> bytes:
        self._check_line()
        if isinstance(ser, ModbusSerial):
            # The shared UART also checks inside its transaction lock.
            return ser.fmb_send_recv(frame, minimum, maximum, timeout, self.line_return_pending)
        return ser.fmb_send_recv(frame, minimum, maximum, timeout)

    # --- configure_events (0x18) for one device ------------------------------

    def _configure_contracts(self, addr: int, dev: dict) -> tuple[str, ...]:
        """Which configure_events forms to try for this device, in order;
        () = send no 0x18 at all.

        A `ce02m3` under `auto` is decided by its firmware version alone: WB
        from CE_FMB_WB_MIN_FW, nothing below it or while the version is
        unknown — older CE firmware can go deaf on its upper port after ANY
        0x18 until a power cycle (docs/contracts/fmb-event-wire.md §3).
        DTV switched from legacy to WB at DTV_FMB_WB_MIN_FW. Unknown
        versions keep the legacy form. A handshake-confirmed contract
        goes first, so the extra probe is paid at most once per slave rather
        than on every reconfigure.
        """
        mode = dev.get("wire_mode", "auto")
        if dev.get("type") == "template":
            return () if mode == "legacy" else ("wb",)
        if dev.get("type") == "led":
            if mode == "legacy" or self._firmware_version(dev) is None:
                return ()
            return ("wb",) if dev["poller"].fmb_event_ranges() else ()
        if dev.get("type") == "ce02m3":
            dev["fw"] = self._firmware_version(dev)
            if mode == "auto":
                fw = dev["fw"]
                if fw is not None and fw >= CE_FMB_WB_MIN_FW:
                    return ("wb",)
                seen = _fmt_fw(fw)
                if dev.get("fw_gate_logged") != seen:
                    dev["fw_gate_logged"] = seen
                    self._log.warning(
                        "configure_events addr=%d: CE-02m-3 firmware %s — no "
                        "0x18 sent (WB wire needs >= %s); classic polling only",
                        addr, seen, _fmt_fw(CE_FMB_WB_MIN_FW))
                return ()
        if dev.get("type") == "dtv":
            fw = self._firmware_version(dev)
            if mode == "auto":
                return ("wb",) if fw is not None and fw >= DTV_FMB_WB_MIN_FW else ("legacy",)
        if mode == "legacy":
            contracts = ["legacy"]
        elif mode == "wb" or dev.get("type") == "mr02m":
            contracts = ["wb", "legacy"]
        else:
            contracts = ["legacy"]
        known = self._wb_frame_slaves.get(addr)
        if known is not None:
            preferred = "wb" if known else "legacy"
            if preferred in contracts:
                contracts = [preferred] + [c for c in contracts
                                           if c != preferred]
        return tuple(contracts)

    def _firmware_version(self, dev: dict):
        """(major, minor, patch, build) from the poller, or None when it has
        not been read (a duck-typed poller without the method counts as
        unknown — never as permission to send a 0x18)."""
        poller = dev.get("poller")
        getter = getattr(poller, "fmb_firmware_version", None)
        if getter is None:
            return None
        try:
            fw = getter()
        except ScanHold:
            raise
        except Exception as e:
            # A getter that raises is a poller bug, not a device answer: the
            # "firmware unknown" line alone would hide it. Once per
            # registration — the configure retry repeats it for every window.
            if not dev.get("fw_getter_logged"):
                dev["fw_getter_logged"] = True
                self._log.warning(
                    "firmware version getter for %s raised %r — treated as "
                    "unknown", dev.get("id"), e)
            return None
        return tuple(fw) if fw else None

    def _configure_device(self, ser: ModbusSerial, addr: int, dev: dict, *,
                          only_range=None, timeout=0.4) -> bool:
        """One configure pass over the still-unacked ranges. Per-range
        graceful: a rejected range stays on classic polling while the rest
        get events. Returns True when no range is left pending."""
        def _try(frame: bytes, requested, producer_map=None) -> tuple[bool, str, bool]:
            """(acked, error text, zero_mask). zero_mask: a CRC-valid WB reply
            of the expected length, to a request enabling at least one
            register, with every used bit clear -- the firmware's final "no
            producer for these registers", not a transient refusal."""
            try:
                # ACK: [addr][0x46][0x18][mask_len][mask…][CRC] — mask_len
                # depends on count; leading 0xFF arbitration noise possible.
                resp = self._exchange(ser, frame, 5, 48, timeout)
                self._check_line()
            except ScanHold:
                raise
            except Exception as e:
                return False, f" ({e})", False
            if requested is not None:
                mask = fmb_configure_reply_mask(resp, addr)
                alternatives = (requested,) if producer_map is None else (requested, producer_map)
                if any(_mask_confirms(mask, settings) for settings in alternatives):
                    return True, "", False
                want = fmb_expected_mask(requested)
                zero = (mask is not None and len(mask) == len(want)
                        and any(want)
                        and _mask_confirms(mask, [(c, 0) for c, _s in requested]))
                return False, (
                    " (reply mask %s, want %s)"
                    % (mask.hex() if mask is not None else "none/CRC-bad",
                       " or ".join(fmb_expected_mask(s).hex() for s in alternatives))), zero
            # Legacy has one flags=OK byte, not a register mask. Reusing the
            # decoder retains address/length/CRC checks on this fallback too.
            flags = fmb_configure_reply_mask(resp, addr)
            if flags == b"\x00":
                return True, "", False
            return False, " (legacy flags %s, want 00)" % (
                flags.hex() if flags is not None else "none/CRC-bad"), False

        contracts = self._configure_contracts(addr, dev)
        if dev.get("type") in ("dtv", "led", "ce02m3"):
            # The first version read identifies which registers have event producers.
            self._refresh_ranges_from_poller(dev)
        if dev["type"] == "ce02m3" and dev["pending"] == dev["ranges"]:
            # After a lease the old handshake kept the scheduler active up
            # to this attempt. Only a fresh ACK can now keep events active.
            dev["configured"] = False
        dev["wire_blocked"] = not contracts
        if not contracts:
            return not dev["pending"]
        wb_confirmed = False
        for (evt_type, start_reg, count) in ([only_range] if only_range else list(dev["pending"])):
            ok = False
            err = ""
            used = ""
            # Not short-circuited on a zero mask: an older MR with the legacy
            # handler may answer the WB frame with 00 and still take legacy.
            wb_zero = False
            power_profile = (dev["type"] == "ce02m3" and
                             (evt_type, start_reg, count) == CE_FMB_POWER_RANGE)
            priority = dev["poller"].fmb_power_event_settings() if power_profile else 1
            range_settings = getattr(dev["poller"], "fmb_range_settings", None)
            settings = (range_settings((evt_type, start_reg, count))
                        if range_settings is not None and not power_profile else None)
            if isinstance(settings, (bytes, bytearray)):
                # Per-register priorities (DTV: 23/24 off); the reply mask is
                # checked bit by bit against them -- a 0 must come back 0.
                priority = bytes(settings)
            for contract in contracts:
                if isinstance(priority, bytes) and contract != "wb":
                    continue  # the legacy record carries one priority only
                build = (build_fmb_configure_events_wb if contract == "wb"
                         else build_fmb_configure_events)
                producer_map = None
                if (contract == "wb" and dev["type"] == "mr02m"
                        and (evt_type, start_reg, count) in _MR_AI_EVENT_RANGES):
                    # One uniform priority fits a single firmware table slot. Some MR
                    # modules acknowledge only the scaled value in each channel.
                    producer_map = [(count, bytes(i % MR02M_AI_CHANNEL_STRIDE == 0 for i in range(count)))]
                ok, attempt_err, zero_mask = _try(
                    build(addr, evt_type, start_reg, count, priority),
                    [(count, priority)] if contract == "wb" else None, producer_map)
                wb_zero = wb_zero or zero_mask
                err = err or attempt_err
                if ok:
                    used = contract
                    break
            if ok:
                # Preserve each real ACK even if a later range is paused.
                dev["pending"].remove((evt_type, start_reg, count))
                dev["configured"] = True
                wb_confirmed = wb_confirmed or used == "wb"
                # The handshake is the authoritative generation signal: from
                # here the parser no longer has to guess for this slave.
                self._wb_frame_slaves[addr] = (used == "wb")
                self._log.info(
                    "configure_events addr=%d type=0x%02X start=%d count=%d "
                    "— %s contract", addr, evt_type, start_reg, count, used)
            elif wb_zero and dev["type"] != "template":
                # A user template describes a third-party device whose zero
                # mask may be a transient refusal (a full event table): it
                # keeps the retry rotation of configure_template_step.
                rng = (evt_type, start_reg, count)
                dev["pending"].remove(rng)
                if rng not in dev["unsupported"]:
                    dev["unsupported"].append(rng)
                self._log.info(
                    "configure_events addr=%d type=0x%02X start=%d count=%d "
                    "not supported by the firmware (reply mask all zero) — "
                    "not retried until the device reboots",
                    addr, evt_type, start_reg, count)
            else:
                # Loud once; a slave that never ACKs would otherwise repeat
                # this per range on every backed-off pass.
                self._log.log(
                    logging.WARNING if not dev.get("fail_passes")
                    else logging.DEBUG,
                    "configure_events addr=%d type=0x%02X start=%d count=%d "
                    "rejected%s — classic polling covers this range",
                    addr, evt_type, start_reg, count, err)
        if (wb_confirmed and dev.get("type") == "ce02m3"
                and dev.get("fw") is not None
                and dev["fw"] >= CE_FMB_POWER_EVENTS_FW and CE_FMB_POWER_RANGE not in dev["ranges"]):
            self._disable_ce_power_events(ser, addr, dev, _try)
        return not dev["pending"]

    def _disable_ce_power_events(self, ser: ModbusSerial, addr: int,
                                 dev: dict, try_frame) -> None:
        """Disable the CE's default power events when no power profile is active.
        U/I subscriptions and ordinary FC04 measurements survive a refused disable."""
        evt_type, start_reg, count = CE_FMB_POWER_DISABLE_RANGE
        ok, err, _zero = try_frame(
            build_fmb_configure_events_wb(addr, evt_type, start_reg, count, 0),
            [(count, 0)])
        if ok:
            dev["power_off_warned"] = False
            self._log.info(
                "configure_events addr=%d power events %d..%d disabled",
                addr, start_reg, start_reg + count - 1)
            return
        self._log.log(
            logging.DEBUG if dev.get("power_off_warned") else logging.WARNING,
            "configure_events addr=%d power events %d..%d disable not "
            "confirmed%s — ignored, the dispatcher drops them",
            addr, start_reg, start_reg + count - 1, err)
        dev["power_off_warned"] = True

    # --- poll_events (0x10) loop ---------------------------------------------

    def _poll_target(self) -> int | None:
        if self._full_bus_poll_due:
            return None
        targets = []
        for addr, dev in self._devices.items():
            if not dev["configured"]:
                continue
            needs_empty = getattr(dev["poller"], "fmb_needs_own_empty", None)
            # An equal-priority queue above the last DATA winner can be busy
            # forever without winning a full-line arbitration.
            if ((self._full_data_run == 2 and dev["ranges"] and addr > self._ack_slave)
                    or (needs_empty is not None and needs_empty())):
                targets.append(addr)
        if not targets:
            return None
        return min((addr for addr in targets if addr > self._last_poll_target),
                   default=min(targets))

    def _poll_packet(self, buf: bytes) -> bytes:
        # Arbitration can leave partial headers. Validate each complete RTU
        # suffix before interpreting its records, as in WB's GetRTUPacketStart.
        bad_crc = None
        for start in range(min(32, len(buf) - 5) + 1):
            if buf[start + 1] != 0x46 or buf[start] == 0xff:
                continue
            size = len(buf) - start
            if buf[start + 2] == 0x11:
                if size < 8 or size != 8 + buf[start + 5]:
                    continue
            elif buf[start + 2] == 0x12:
                if size != (5 if buf[start] == 0xfd else 6):
                    continue
            else:
                continue
            packet = buf[start:]
            if crc16(packet[:-2]) == int.from_bytes(packet[-2:], "little"):
                return packet
            bad_crc = packet[0]
        if bad_crc is not None:
            self._log.warning("poll_events: CRC error (slave=%d)", bad_crc)
        return b""

    def _poll_once(self, ser: ModbusSerial) -> tuple[bool, list[tuple]]:
        """
        One poll_events cycle.  Returns (had_events, [(slave, type, reg, val)]).
        """
        self._last_poll_answered = False
        self._poll_observation = None
        self._poll_origin = None
        self._poll_empty_slave = None
        self._poll_empty_slaves = set()
        # An RTU reply to FC03/04 has five framing bytes. The same RX budget
        # must fit the twelve event arbitration slots and the eight-byte
        # 0x11 envelope before it can carry event records.
        max_data = self.MAX_DATA_LEN
        max_regs = getattr(ser, "max_read_regs", None)
        if isinstance(max_regs, int):
            max_data = min(max_data, 5 + 2 * max_regs - 12 - 8)
        confirming = self._confirm_repeated
        target = self._ack_slave if confirming else self._poll_target()
        frame = build_fmb_poll_events(target or 1, max_data,
                                      self._ack_slave, self._ack_flag)
        contexts = {}
        for addr, dev in self._devices.items():
            context = getattr(dev.get("poller"), "fmb_query_context", None)
            if context is not None:
                contexts[addr] = context()
        self._poll_observation = (time.monotonic(), contexts)
        self._confirm_repeated = False
        issued = True
        try:
            buf = self._exchange(ser, frame, 4, 256, self.POLL_TIMEOUT)
        except ScanHold:
            # No frame was sent. Keep the pending confirmation and cursor.
            self._confirm_repeated = confirming
            issued = False
            raise
        finally:
            if issued:
                # An eligible slave can have sent a batch even if we lost it.
                # Some firmware holds that entire batch across a smaller poll.
                for addr, dev in self._devices.items():
                    if addr >= frame[3] and dev["configured"]:
                        dev["possible_inflight_bytes"] = max(dev.get("possible_inflight_bytes", 0), frame[4] or 248)
        self._check_line()
        previous_run = self._full_data_run
        if not confirming:
            self._full_bus_poll_due = target is not None
            if target is None:
                self._full_data_run = 0
            else:
                self._last_poll_target = target
        buf = self._poll_packet(buf)
        if not buf:
            return False, []

        slave_id = buf[0]
        if buf == b"\xfd\x46\x12\x52\x5d":
            # Standard WB end-of-burst has no source or confirmation flag. On
            # the shared firmware core (MR >= 1.0.12.28, DTV 1.0.2.16, CE
            # 1.0.7.22) it is THE "no events" answer: no slave that heard a
            # poll with min_slave = m has anything queued (audit 2026-11-11
            # H2-01). WB's events reader resets its confirmation state on it
            # too (docs/contracts/fmb-event-wire.md).
            self._last_poll_answered = True
            self._mark_slaves_empty(frame[3], frame[4])
            return False, []
        if not frame[3] <= slave_id <= 247:
            return False, []
        if buf[2] == 0x12:
            # No events: [slave][0x46][0x12][flag][CRC_L][CRC_H] = 6 bytes
            self._last_poll_answered = True
            if slave_id in self._mark_slaves_empty(slave_id, frame[4], only=slave_id):
                self._poll_empty_slave = slave_id
            return False, []

        flag, n_events, data_len = buf[3:6]
        if frame[4] and data_len > frame[4]:
            return False, []
        if n_events == 0:
            # wb-mqtt-serial's ReadEventsReboot carries one empty-payload
            # reboot record despite its zero unacknowledged-event count.
            if buf[6:-2] != b"\x00\x0f\x00\x00":
                return False, []
            n_events = 1

        # Parse events from buf[6 .. 6+data_len-1] — two record grammars,
        # one home: docs/contracts/fmb-event-wire.md.
        events = self._parse_event_records(slave_id, buf, 6, 6 + data_len,
                                           n_events)
        if events is None:
            self._log_unparsable(slave_id, n_events, data_len)
            return False, []

        self._ack_slave = slave_id
        self._ack_flag  = flag
        self._last_poll_answered = True
        if target is None:
            self._full_data_run = min(2, previous_run + 1)
        dev = self._devices.get(slave_id)
        if dev and dev["configured"]:
            if data_len:
                dev["possible_inflight_bytes"] = data_len
            # WB keeps its in-flight flag even if new samples evict the
            # transmitted records. Older slaves process ACK only after
            # winning arbitration. Give that flag one chance, then rotate.
            wb_flag = self._poll_decoded_wb and self._wb_frame_slaves.get(slave_id)
            confirmation = flag if wb_flag else bytes(buf)
            self._confirm_repeated = not confirming and dev.get("last_confirmation") == confirmation
            dev["last_confirmation"] = confirmation
            # A byte-identical batch (same flag, same records) is the device
            # re-sending what it already sent: its events are as old as the
            # poll that first carried them, not this one (audit 2026-11-11
            # A2-03 -- ordering against a classic read in between).
            payload = bytes(buf[3:-2])
            if (dev.get("last_batch_payload") == payload
                    and "last_batch_started" in dev):
                origin = dev["last_batch_started"]
            else:
                origin = self._poll_observation[0]
                dev["last_batch_payload"] = payload
                dev["last_batch_started"] = origin
            self._poll_origin = origin
        # A count-only DATA participates in arbitration and confirmation.
        # A later scheduled poll retries without spinning at the same budget.
        return bool(data_len), events

    def _mark_slaves_empty(self, min_slave: int, budget: int, *,
                           only: int | None = None) -> set[int]:
        """An END answering a poll with `min_slave` and data budget `budget`:
        every configured device at or above min_slave whose possibly
        in-flight batch fits the budget has an empty queue -- its batch
        confirmation is spent and it reached its "empty boundary". `only`
        narrows to the sender of an addressed reply."""
        marked = set()
        for addr, dev in self._devices.items():
            if addr < min_slave or (only is not None and addr != only):
                continue
            if not dev["configured"] or budget < max(6, dev.get("possible_inflight_bytes", 0)):
                continue
            dev.pop("last_confirmation", None)
            dev.pop("possible_inflight_bytes", None)
            dev.pop("last_batch_payload", None)
            dev.pop("last_batch_started", None)
            marked.add(addr)
        self._poll_empty_slaves |= marked
        return marked

    # --- event-record grammars (0x11) ----------------------------------------

    def _parse_event_records(self, slave_id: int, buf: bytes, start: int,
                             end: int, n_events: int) -> list[tuple] | None:
        """Validate the entire packet before handing any scalar to a poller."""
        self._poll_decoded_wb = False
        dev = self._devices.get(slave_id, {})
        if dev.get("type") == "template":
            wb = self._parse_events_wb(slave_id, buf, start, end, n_events, template=True)
            if wb is None:
                return None
            self._poll_decoded_wb = True
            return self._template_controls(dev, wb)
        wb = self._parse_events_wb(slave_id, buf, start, end, n_events)
        if wb == []:
            # A count alone supplies no evidence of the record generation.
            self._poll_decoded_wb = True
            return []
        known_wb = self._wb_frame_slaves.get(slave_id)
        ce = dev.get("type") == "ce02m3"
        power_profile = (ce and known_wb is True and dev["configured"]
                         and self._range_acked(dev, CE_FMB_POWER_RANGE))
        if wb is None and power_profile:
            return None
        if (wb is None and known_wb is True and start + 2 <= end
                and _WB_CONTROL_WIDTH.get(buf[start + 1]) == buf[start]):
            # No subscribed legacy range can start with a scalar WB header.
            # Falling back here could ACK a truncated WB value as another register.
            return None
        scalar_packet = wb is not None and all(ev.fits_control for ev in wb)
        prefer_wb = known_wb is True
        if scalar_packet:
            # Only the native scalar widths have the proven reboot collision
            # rule. A genuine legacy record can look like a wider WB record.
            prefer_wb = known_wb is not False or any(ev.kind == FMB_EVT_REBOOT for ev in wb)
        if wb is None or not prefer_wb:
            legacy = self._parse_events_legacy(slave_id, buf, start, end, n_events)
            if legacy is not None:
                self._wb_frame_slaves.setdefault(slave_id, False)
                # Legacy records have no width field and cannot carry this WB profile.
                if ce:
                    legacy = [event for event in legacy if not (
                        event[1] == FMB_EVT_INPUT and 518 <= event[2] <= 546)]
                return legacy
        if wb is None or (known_wb is False and not scalar_packet):
            return None
        self._wb_frame_slaves.setdefault(slave_id, True)
        self._poll_decoded_wb = True
        controls = []
        for ev in wb:
            if ce and ev.kind == FMB_EVT_INPUT and 518 <= ev.reg <= 546:
                if not power_profile or ev.width != ce_power_event_width(ev.reg):
                    continue
            elif not ev.fits_control:
                continue
            controls.append((ev.slave, ev.kind, ev.reg, ev.value))
        return controls

    @staticmethod
    def _template_controls(dev: dict, records: list[_WbEvent]) -> list[tuple]:
        controls = []
        subscribed = dev["configured"]
        for event in records:
            if event.kind == FMB_EVT_REBOOT:
                subscribed = False
            else:
                key = (event.kind, event.reg, 1)
                if (not subscribed or key not in dev["ranges"] or key in dev["pending"]
                        or dev["poller"].fmb_event_width(event.kind, event.reg) != event.width):
                    continue
            controls.append((event.slave, event.kind, event.reg, event.value))
        return controls

    @staticmethod
    def _parse_events_wb(slave_id: int, buf: bytes, start: int, end: int,
                         n_events: int, *, template: bool = False) -> list[_WbEvent] | None:
        """Decode complete WB records up to DATA_LEN. N includes unsent events."""
        events = []
        pos = start
        while pos < end:
            if pos + 4 > end or len(events) == n_events:
                return None
            width, wire = buf[pos], buf[pos + 1]
            reg = int.from_bytes(buf[pos + 2:pos + 4], "big")
            pos += 4
            if pos + width > end:
                return None
            if wire == 0x0f and width == 0:
                value = -1
            elif 1 <= wire <= 4 and width and (template or width <= 8):
                # A WB-only template can skip a complete, unselected wide
                # record without a legacy-grammar guess or losing neighbors.
                value = int.from_bytes(buf[pos:pos + width], "little")
            else:
                return None
            events.append(_WbEvent(slave_id, wire, reg, value, width))
            pos += width
        return events

    @staticmethod
    def _parse_events_legacy(slave_id: int, buf: bytes, start: int, end: int,
                             n_events: int) -> list[tuple] | None:
        """Legacy grammar: [TYPE int][REG_H][REG_L][payload sized by type]."""
        events: list[tuple] = []
        pos = start
        for _ in range(n_events):
            if pos + 3 > end:
                return None
            evt_type = buf[pos]
            reg      = (buf[pos + 1] << 8) | buf[pos + 2]
            pos += 3
            if evt_type in (FMB_EVT_COIL, FMB_EVT_DISCRETE):
                if pos >= end:
                    return None
                val = buf[pos]; pos += 1
            elif evt_type in (FMB_EVT_HOLDING, FMB_EVT_INPUT):
                if pos + 1 >= end:
                    return None
                val = (buf[pos] << 8) | buf[pos + 1]; pos += 2
            elif evt_type == FMB_EVT_REBOOT:
                val = -1
            else:
                return None
            events.append((slave_id, evt_type, reg, val))
        return events if pos == end else None

    def _log_unparsable(self, slave_id: int, n_events: int,
                        data_len: int) -> None:
        """One line per slave per FMB_UNPARSED_LOG_PERIOD_S, suppressed count
        included — a permanently mismatched slave must not fill the device's
        small journal from the 20 Hz burst loop."""
        now = time.monotonic()
        prev = self._unparsed_log.get(slave_id)
        if prev is not None and now - prev[0] < FMB_UNPARSED_LOG_PERIOD_S:
            self._unparsed_log[slave_id] = (prev[0], prev[1] + 1)
            return
        suppressed = prev[1] if prev is not None else 0
        self._unparsed_log[slave_id] = (now, 0)
        self._log.warning(
            "poll_events: unparsable event frame (slave=%d, %d ev, %d B)%s",
            slave_id, n_events, data_len,
            " — %d more suppressed in the last %.0fs"
            % (suppressed, FMB_UNPARSED_LOG_PERIOD_S) if suppressed else "")

    # --- MQTT dispatch -------------------------------------------------------

    def _dispatch(self, slave_id: int, evt_type: int, reg: int, val: int,
                  *, observation=None, origin=None) -> None:
        dev = self._devices.get(slave_id)
        if not dev:
            return
        self._log.debug("event %s type=%02X reg=%d val=%d",
                        dev["id"], evt_type, reg, val)
        if evt_type == FMB_EVT_REBOOT:
            # wb-mqtt-serial: reboot → SetDisconnected + re-EnableEvents.
            self._log.info("Device addr=%d rebooted (event 0x0F)", slave_id)
            dev["pending"] = list(dev["ranges"])
            dev["unsupported"] = []
            dev.pop("template_round_left", None)
            dev.pop("last_batch_payload", None)
            dev.pop("last_batch_started", None)
            dev["configured"] = False
            # A reboot is also what a just-reflashed module sends: the cached
            # generation may now be wrong, so the next handshake re-decides.
            self._wb_frame_slaves.pop(slave_id, None)
            # Same for a firmware version cached by the poller: the wire it
            # picks must come from what runs now, never from before a reflash.
            invalidate = getattr(dev.get("poller"), "fmb_firmware_invalidate",
                                 None)
            if invalidate is not None:
                invalidate()
            # The reboot event proves the device is talking — reconfigure
            # immediately, regardless of a backoff from an earlier silence.
            self._note_success(dev)
            poller = dev.get("poller")
            if poller is not None:
                poller.set_fmb_io_covered(False)
            return
        observed = getattr(dev.get("poller"), "fmb_dispatch_observed", None)
        if observed is not None and observation is not None and slave_id in observation[1]:
            observed(evt_type, reg, val, query_started_at=observation[0],
                     context=observation[1][slave_id])
            return
        ordered = getattr(dev.get("poller"), "fmb_dispatch_ordered", None)
        if ordered is not None and origin is not None:
            ordered(evt_type, reg, val, origin=origin)
            return
        dev["dispatch"](evt_type, reg, val)

    def _refresh_ranges_from_poller(self, dev: dict) -> None:
        """Re-read fmb_event_ranges after setup() so hardware type wins.

        Registration runs before _init_module. A YAML 16DO on a 6DO8DI
        module would otherwise configure 16 coil events forever.
        """
        poller = dev.get("poller")
        if poller is None or not hasattr(poller, "fmb_event_ranges"):
            return
        new = list(poller.fmb_event_ranges() or [])
        old = list(dev.get("ranges") or [])
        if new == old:
            return
        self._log.info(
            "FMB ranges refreshed %s: %s -> %s",
            dev.get("id"), old, new)
        dev["ranges"] = new
        dev["unsupported"] = []
        dev.pop("template_round_left", None)
        if not dev.get("configured"):
            dev["pending"] = list(new)
        else:
            # Already armed with the stale map — re-run configure.
            dev["configured"] = False
            dev["pending"] = list(new)

    def _note_failed_pass(self, dev: dict, now: float) -> float:
        """Escalate the retry window after a configure pass left the device
        unconfigured: 15 s, doubling per failed pass, capped at
        FMB_UNSUPPORTED_BACKOFF_MAX_S. Returns the window in seconds.
        Single-threaded per port (PortCycleScheduler owns the manager)."""
        n = dev.get("fail_passes", 0) + 1
        dev["fail_passes"] = n
        delay = min(FMB_RECONFIGURE_BACKOFF_S * (2 ** min(n - 1, 16)),
                    FMB_UNSUPPORTED_BACKOFF_MAX_S)
        dev["retry_at"] = now + delay
        return delay

    @staticmethod
    def _note_success(dev: dict) -> None:
        dev["fail_passes"] = 0
        dev["retry_at"] = 0.0
        dev.pop("ceiling_logged", None)

    @staticmethod
    def _range_acked(dev: dict, rng) -> bool:
        return (rng in dev["ranges"] and rng not in dev["pending"]
                and rng not in dev.get("unsupported", ()))

    @staticmethod
    def _twin_acked(dev: dict, rng) -> bool:
        """MR-02m outputs: (COIL, s, n) is covered by a confirmed
        (HOLDING, s, n) and vice versa -- current firmware reports DO only as
        the holding event (docs/contracts/fmb-event-wire.md). No other type
        has such a twin."""
        if dev.get("type") != "mr02m":
            return False
        evt_type, start, count = rng
        twin_type = {FMB_EVT_COIL: FMB_EVT_HOLDING,
                     FMB_EVT_HOLDING: FMB_EVT_COIL}.get(evt_type)
        if twin_type is None:
            return False
        return FastModbusEventPortManager._range_acked(dev, (twin_type, start, count))

    def _io_complete(self, dev: dict) -> bool:
        """Events cover every channel the classic insurance poll would."""
        return (bool(dev["configured"]) and not dev["pending"]
                and all(self._twin_acked(dev, r)
                        for r in dev.get("unsupported", ())))

    def _finish_configure_pass(self, addr: int, dev: dict, now: float) -> None:
        # Only a range still pending makes the pass a failure: an unsupported
        # one has its final answer, and repeating the frame changes nothing.
        if not dev["pending"]:
            self._note_success(dev)
        else:
            delay = self._note_failed_pass(dev, now)
            if dev["type"] == "led" and dev.get("wire_blocked"):
                self._log.info("LED addr=%d stays on classic polling; identity, firmware or Fast mode "
                               "does not allow WB configuration. Next check in %.0f s", addr, delay)
            else:
                # Loud on the first failed pass and on the first pass that
                # reaches the backoff ceiling; the passes between are DEBUG.
                at_ceiling = (delay >= FMB_UNSUPPORTED_BACKOFF_MAX_S
                              and not dev.get("ceiling_logged"))
                if at_ceiling:
                    dev["ceiling_logged"] = True
                self._log.log(
                    logging.WARNING if dev["fail_passes"] == 1 or at_ceiling
                    else logging.DEBUG,
                    "FMB events config failed addr=%d for %d pending range(s); "
                    "next attempt in %.0f s (pass %d)",
                    addr, len(dev["pending"]), delay, dev["fail_passes"])
        self._set_io_covered(dev, self._io_complete(dev))

    def configure_template_step(self) -> None:
        """Spend one WB subscription transaction after classic polling on this line."""
        now = time.monotonic()
        if not self._template_addresses or now < self._next_template_probe:
            return
        for _ in range(len(self._template_addresses)):
            addr = self._template_addresses[0]
            self._template_addresses.rotate(-1)
            dev = self._devices[addr]
            if (not dev["pending"] or now < dev["retry_at"]
                    or not dev["poller"].classic_ready_for_fmb()):
                continue
            pending = dev["pending"]
            current = pending[0]
            remaining = dev.get("template_round_left", len(pending))
            # Allow serialisation of a singleton request and its ACK at low baud.
            # At normal speeds wait at most one classic slice for the response.
            timeout = min(0.4, max(FMB_MAX_POLL_TIME_S, 18 * 11 / max(1, self._baudrate) + 0.025))
            ser = _get_port(self._port_path, self._baudrate, self._stopbits)
            self._configure_device(ser, addr, dev, only_range=current, timeout=timeout)
            done = time.monotonic()
            if pending and pending[0] == current:
                pending.append(pending.pop(0))
                self._next_template_probe = done + 1.0
            else:
                self._next_template_probe = done + FMB_MAX_POLL_TIME_S
            if remaining == 1 or not pending:
                dev.pop("template_round_left", None)
                self._finish_configure_pass(addr, dev, done)
            else:
                dev["template_round_left"] = remaining - 1
            return

    def configure_all(self, *, only_ready: bool = False) -> None:
        """EnableEvents for registered devices.

        only_ready: skip devices that have not completed classic reads yet
        (arm FMB only after mark_ok). Not what keeps a CE-02m-3 from wedging —
        its firmware version does (docs/contracts/fmb-event-wire.md §3).
        """
        if not self._devices:
            return
        now = time.monotonic()
        ser = None
        for addr, dev in self._devices.items():
            if dev["type"] == "template":
                continue  # The scheduler advances these after serving classic reads.
            self._refresh_ranges_from_poller(dev)
            if not dev.get("pending") and (dev.get("configured")
                                           or dev.get("unsupported")):
                continue
            # Backed off after a failed pass — no bus time until the window ends.
            if now < dev.get("retry_at", 0.0):
                continue
            poller = dev.get("poller")
            if only_ready and poller is not None:
                if not poller.classic_ready_for_fmb():
                    continue
            if ser is None:
                ser = _get_port(self._port_path, self._baudrate, self._stopbits)
            for _attempt in range(3):
                if self._configure_device(ser, addr, dev):
                    break
                if dev.get("wire_blocked"):
                    # Nothing went on the bus — a retry within the pass would
                    # only hold the port thread for the sleeps.
                    break
                time.sleep(0.5)
            self._finish_configure_pass(addr, dev, time.monotonic())
            if dev["configured"]:
                acked = [r for r in dev["ranges"] if r not in dev["pending"]]
                self._log.info(
                    "FMB events configured addr=%d (%s) ranges=%s%s",
                    addr, dev["id"],
                    ["type=0x%02X start=%d count=%d" % r for r in acked],
                    " — %d range(s) rejected, classic polling covers them"
                    % len(dev["pending"]) if dev["pending"] else "")
                if poller is not None:
                    try:
                        poller.poll_io()
                    except ScanHold:
                        raise
                    except Exception as e:
                        self._log.debug("post-configure poll %s: %s",
                                        poller.device_id, e)
        if not self.has_configured() and not only_ready:
            self._log.warning(
                "FMB events: no devices configured — classic polling only")

    def reconfigure_pending(self) -> None:
        """Arm newly ready slaves and retry their unconfirmed ranges."""
        now = time.monotonic()
        ser = None
        for addr, dev in self._devices.items():
            if dev["type"] == "template":
                continue
            if not dev["pending"] and (dev["configured"] or dev.get("unsupported")
                                       or dev["type"] != "led"):
                continue
            # An LED registers with an empty map until its identity is read.
            # A rebooted-then-silent device must not burn the 0.4 s configure
            # timeout per range under the port lock on every ~50 ms event
            # cycle — back off like the run loop's next_fmb_retry throttle.
            if now < dev.get("retry_at", 0.0):
                continue
            poller = dev["poller"]
            if poller is not None and not poller.classic_ready_for_fmb():
                continue
            self._refresh_ranges_from_poller(dev)
            if not dev["pending"] and dev["type"] != "led":
                continue
            if ser is None:
                ser = _get_port(self._port_path, self._baudrate, self._stopbits)
            if self._configure_device(ser, addr, dev):
                self._log.info(
                    "FMB events re-configured addr=%d (%s)",
                    addr, dev["id"])
            self._finish_configure_pass(addr, dev, now)

    def rearm_after_line_return(self) -> None:
        """Ask every confirmed device for its subscriptions once more after a
        line lease ended (docs/contracts/port-ownership.md): a device that
        rebooted while another master held the line had its 0x0F answered by
        that master and runs on its firmware defaults now. `configured` stays
        set, so events and the insurance poll go on until the new answer;
        a device still in its configure backoff keeps the window. Port
        thread only — the manager is single-threaded per line."""
        # The new owner's first batch can reuse an old slave/flag pair.
        # Never send our outstanding confirmation into a different queue.
        self._ack_slave = self._ack_flag = 0
        self._confirm_repeated = False
        self._full_bus_poll_due = False
        self._full_data_run = 0
        n = 0
        for addr, dev in self._devices.items():
            dev.pop("last_confirmation", None)
            if dev["type"] == "ce02m3":
                # Even a device still in backoff may have been reflashed.
                # An old CE can lose its upper port on the first stale 0x18.
                invalidate = getattr(dev["poller"], "fmb_firmware_invalidate", None)
                if invalidate is not None:
                    invalidate()
                self._wb_frame_slaves.pop(addr, None)
                dev["fw"] = None
            if not dev.get("configured") and not dev["unsupported"]:
                continue
            dev["pending"] = list(dev["ranges"])
            dev["unsupported"] = []
            if dev["configured"]:
                dev["retry_at"] = 0.0
            dev.pop("template_round_left", None)
            n += 1
        if n:
            self._log.info(
                "line returned — re-arming FMB subscriptions for %d device(s)", n)

    def retry_unconfigured(self) -> bool:
        """Quiet retry when first configure_all failed (device was offline)."""
        if not self._devices:
            return self.has_configured()
        # Prefer the shared configure path with classic-ready gate.
        self.configure_all(only_ready=True)
        return self.has_configured()

    @DeviceLiveCache.flush_changes()
    def event_burst(self) -> int:
        """ModbusExt::ReadEvents loop: 0x11 continue, 0x12 / timeout stop.

        Returns count of unanswered polls in this burst (0 = OK).
        """
        ser = _get_port(self._port_path, self._baudrate, self._stopbits)
        t0 = time.monotonic()
        silent = 0
        while not self._stop.is_set():
            if time.monotonic() - t0 >= FMB_EVENT_BURST_S:
                break
            had_events, events = self._poll_once(ser)
            self._check_line()
            observation = self._poll_observation
            origin = self._poll_origin
            for (slave_id, evt_type, reg, val) in events:
                self._check_line()
                # CE may retain measurements queued before a reconfiguration
                # or a reboot. ACK the batch but deliver only confirmed inputs.
                dev = self._devices.get(slave_id)
                if dev and dev["type"] == "ce02m3" and evt_type == FMB_EVT_INPUT:
                    if not dev["configured"] or not any(
                            rng[0] == evt_type and rng[1] <= reg < rng[1] + rng[2]
                            and self._range_acked(dev, rng) for rng in dev["ranges"]):
                        continue
                self._dispatch(slave_id, evt_type, reg, val,
                               observation=observation, origin=origin)
            for empty_slave in sorted(self._poll_empty_slaves):
                self._check_line()
                if observation is None:
                    break
                poller = self._devices[empty_slave].get("poller")
                empty = getattr(poller, "fmb_empty_observed", None)
                if empty is not None and empty_slave in observation[1]:
                    empty(query_started_at=observation[0], context=observation[1][empty_slave])
            if not self._last_poll_answered:
                silent += 1
                break
            if not had_events:
                break
        return silent

    @staticmethod
    def _set_io_covered(dev: dict, covered: bool) -> None:
        poller = dev.get("poller")
        if poller is not None:
            # Selecting individual template channels never replaces the
            # classic polling schedule for the device's other registers.
            poller.set_fmb_io_covered(covered and dev["type"] != "template")

    def set_insurance(self, armed: bool) -> None:
        for dev in self._devices.values():
            self._set_io_covered(dev, armed and self._io_complete(dev))

    def stop(self) -> None:
        self._stop.set()
