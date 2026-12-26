#!/usr/bin/env python3
"""Fast Modbus 0x11 event-record grammars: WB vs legacy, and their collisions.

Pure-unit: no serial port, no MQTT broker. Pins:
  * both record grammars byte-for-byte (WB value is LE, legacy value is BE);
  * whole-frame validation (truncated / trailing / wrong n_events -> None);
  * the scalar reboot collision rule, including a slave cached as legacy;
  * the latent invariant the auto-detection rests on, stated at the scalar WB gate so
    it covers a frame of any length: no (type, register high byte) pair a
    genuine legacy frame can START with — the configured ranges plus a reboot
    at any register — satisfies that gate, so such a frame fails WB on its
    first record and therefore never satisfies the scalar WB grammar;
  * bus-garbage robustness (no exception, never more events than announced).

Contract home: docs/contracts/fmb-event-wire.md.

Run dev-side:  python -m unittest discover opt/sa02m-modbus-mqtt/tests
"""
from __future__ import annotations

from collections import deque
from unittest.mock import patch

import random
import sys
import types
import unittest
from pathlib import Path

BRIDGE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE_DIR))


def _stub_missing(name: str, module: types.ModuleType) -> None:
    if name not in sys.modules:
        try:
            __import__(name)
        except ImportError:
            sys.modules[name] = module


# The bridge sys.exit()s when a third-party import is missing; these tests
# never touch a broker/serial/yaml file, so stub whichever the dev box lacks.
_stub_missing("yaml", types.ModuleType("yaml"))
_stub_missing("serial", types.ModuleType("serial"))
try:
    import paho.mqtt.client  # noqa: F401
except ImportError:
    _paho = types.ModuleType("paho")
    _paho_mqtt = types.ModuleType("paho.mqtt")
    _paho_client = types.ModuleType("paho.mqtt.client")
    _paho_client.Client = object
    _paho_client.CallbackAPIVersion = types.SimpleNamespace(VERSION2=2)
    _paho.mqtt = _paho_mqtt
    _paho_mqtt.client = _paho_client
    sys.modules["paho"] = _paho
    sys.modules["paho.mqtt"] = _paho_mqtt
    sys.modules["paho.mqtt.client"] = _paho_client

import modbus_mqtt_bridge as bridge  # noqa: E402
import bridge_mr02m as mr  # noqa: E402
from bridge_serial import FMB_EVT_INPUT  # noqa: E402


class FakePub:
    """Minimal publisher stub — the poller ctors need one, nothing publishes."""

    def pub_control(self, *a, **k): pass
    def pub_error(self, *a, **k): pass
    def pub_meta(self, *a, **k): pass
    def pub_control_meta(self, *a, **k): pass
    def pub_control_units(self, *a, **k): pass
    def subscribe_writeback(self, *a, **k): pass


# The WB grammar's wire → payload-length table, restated here so the pins are
# an independent statement of the contract rather than an echo of the parser.
WIRE_PLEN = {1: 1, 2: 1, 3: 2, 4: 2, 0x0F: 0}


def first_record_collision_limit(evt_type: int) -> int | None:
    """Lowest register value at which a legacy record of this type also
    satisfies the WB gate (its type byte read as LEN, its register high byte
    read as the wire code). None when no wire code can ever match — the WB
    parser then rejects such a record outright, at any register."""
    wires = [wire for wire, plen in WIRE_PLEN.items() if plen == evt_type]
    return (min(wires) << 8) if wires else None


def legacy_record(evt_type: int, reg: int, val: int) -> bytes:
    """[TYPE int][REG_H][REG_L][payload sized by type] (value BE)."""
    head = bytes([evt_type, (reg >> 8) & 0xFF, reg & 0xFF])
    if evt_type in (bridge.FMB_EVT_COIL, bridge.FMB_EVT_DISCRETE):
        return head + bytes([val & 0xFF])
    if evt_type in (bridge.FMB_EVT_HOLDING, bridge.FMB_EVT_INPUT):
        return head + bytes([(val >> 8) & 0xFF, val & 0xFF])
    return head          # REBOOT: no payload


def wb_record(wire: int, reg: int, val: int) -> bytes:
    """[LEN][TYPE wire][ID_H][ID_L][payload x LEN] (value LE)."""
    if wire == 0x0F:
        payload = b""
    elif wire in (1, 2):
        payload = bytes([val & 0xFF])
    else:
        payload = bytes([val & 0xFF, (val >> 8) & 0xFF])
    return (bytes([len(payload), wire, (reg >> 8) & 0xFF, reg & 0xFF])
            + payload)


def frame(records: bytes, n_events: int) -> bytes:
    """A 0x11 payload as _poll_once hands it to the parsers (offset 6)."""
    return bytes([9, 0x46, 0x11, 0, n_events, len(records)]) + records


def parse_wb(buf: bytes, n_events: int):
    """Project only packets wholly representable by the scalar control ABI."""
    records = bridge.FastModbusEventPortManager._parse_events_wb(
        9, buf, 6, len(buf), n_events)
    if records is None or any(not rec.fits_control for rec in records):
        return None
    return [(rec.slave, rec.kind, rec.reg, rec.value) for rec in records]


def parse_legacy(buf: bytes, n_events: int):
    return bridge.FastModbusEventPortManager._parse_events_legacy(
        9, buf, 6, len(buf), n_events)


def all_event_ranges() -> list[tuple[int, int, int]]:
    """Every range map the bridge really configures today (all poller types)."""
    pub = FakePub()
    ranges: list[tuple[int, int, int]] = []
    for mt in bridge.MR02M_MODULE_TYPES:
        p = bridge.MR02mPoller(
            {"id": f"mr-{mt}", "type": "mr02m", "address": 5,
             "module_type": mt}, pub)
        ranges.extend(p.fmb_event_ranges())
    ranges.extend(bridge.DTVPoller(
        {"id": "dtv", "type": "dtv", "address": 15}, pub).fmb_event_ranges())
    ranges.extend(bridge.CE02M3Poller(
        {"id": "ce", "type": "ce02m3", "address": 14}, pub).fmb_event_ranges())
    return ranges


# ── 3. WB parser ─────────────────────────────────────────────────────────────
class TestWbParser(unittest.TestCase):
    def test_one_record_per_wire(self):
        cases = [
            (1, 1, 1, bridge.FMB_EVT_COIL, 1),
            (2, 18, 0, bridge.FMB_EVT_DISCRETE, 0),
            (3, 33, 0x1234, bridge.FMB_EVT_HOLDING, 0x1234),
            (4, 403, 0x1234, bridge.FMB_EVT_INPUT, 0x1234),
        ]
        for wire, reg, val, want_type, want_val in cases:
            with self.subTest(wire=wire):
                buf = frame(wb_record(wire, reg, val), 1)
                self.assertEqual(parse_wb(buf, 1),
                                 [(9, want_type, reg, want_val)])

    def test_value_is_little_endian(self):
        # 34 12 on the wire == 0x1234 (the legacy grammar reads the same bytes
        # BE = 0x3412 — a swap here would move an AI value by orders).
        buf = frame(bytes([2, 4, 0x01, 0x93, 0x34, 0x12]), 1)
        self.assertEqual(parse_wb(buf, 1), [(9, bridge.FMB_EVT_INPUT, 403,
                                             0x1234)])

    def test_reboot_zero_payload_gives_minus_one(self):
        buf = frame(wb_record(0x0F, 0x0105, 0), 1)
        self.assertEqual(parse_wb(buf, 1),
                         [(9, bridge.FMB_EVT_REBOOT, 0x0105, -1)])

    def test_unknown_wire_and_wrong_len_rejected(self):
        self.assertIsNone(parse_wb(frame(bytes([1, 5, 0, 1, 7]), 1), 1))
        self.assertIsNone(parse_wb(frame(bytes([2, 1, 0, 1, 7, 7]), 1), 1))

    def test_two_records(self):
        rec = wb_record(1, 3, 1) + wb_record(4, 431, 373)
        self.assertEqual(parse_wb(frame(rec, 2), 2), [
            (9, bridge.FMB_EVT_COIL, 3, 1),
            (9, bridge.FMB_EVT_INPUT, 431, 373),
        ])


# ── 4. Legacy parser ─────────────────────────────────────────────────────────
class TestLegacyParser(unittest.TestCase):
    def test_value_is_big_endian(self):
        buf = frame(legacy_record(bridge.FMB_EVT_INPUT, 403, 0x1234), 1)
        self.assertEqual(parse_legacy(buf, 1),
                         [(9, bridge.FMB_EVT_INPUT, 403, 0x1234)])

    def test_coil_and_reboot_payload_sizes(self):
        buf = frame(legacy_record(bridge.FMB_EVT_COIL, 2, 1)
                    + legacy_record(bridge.FMB_EVT_REBOOT, 0, 0), 2)
        self.assertEqual(parse_legacy(buf, 2), [
            (9, bridge.FMB_EVT_COIL, 2, 1),
            (9, bridge.FMB_EVT_REBOOT, 0, -1),
        ])

    def test_truncated_and_trailing_rejected(self):
        rec = legacy_record(bridge.FMB_EVT_INPUT, 403, 5)
        self.assertIsNone(parse_legacy(frame(rec[:-1], 1), 1))
        self.assertIsNone(parse_legacy(frame(rec + b"\x00", 1), 1))

    def test_unknown_type_rejected(self):
        self.assertIsNone(parse_legacy(frame(bytes([7, 0, 1, 0]), 1), 1))


# ── 5. Whole-frame validation ────────────────────────────────────────────────
class TestFrameValidation(unittest.TestCase):
    def test_wb_register_record_retains_full_width_and_value(self):
        for wire in (1, 2, 3, 4):
            for width in range(1, 9):
                with self.subTest(wire=wire, width=width):
                    payload = bytes(range(1, width + 1))
                    buf = frame(bytes((width, wire, 0, 9)) + payload, 2)
                    records = bridge.FastModbusEventPortManager._parse_events_wb(
                        9, buf, 6, len(buf), 2)
                    self.assertIsNotNone(records)
                    record, = records
                    self.assertEqual((record.width, record.value),
                                     (width, int.from_bytes(payload, 'little')))

    def test_extended_width_never_overrides_an_ambiguous_legacy_reboot(self):
        # Legacy INPUT and two reboots. WB would read a 3-byte register
        # and a single reboot if its extended grammar were allowed to win.
        data = bytes.fromhex('03 01 01 00 00 0f 00 00 0f 00 05')
        buf = frame(data, 3)
        self.assertIsNotNone(parse_legacy(buf, 3))
        mgr = bridge.FastModbusEventPortManager('test', 19200)
        wb = mgr._parse_events_wb(9, buf, 6, len(buf), 3)
        self.assertEqual([r.width for r in wb], [3, 0])
        self.assertEqual(mgr._parse_event_records(9, buf, 6, len(buf), 3), parse_legacy(buf, 3))
        self.assertIs(mgr._wb_frame_slaves[9], False)
        mgr._wb_frame_slaves[9] = True
        self.assertEqual(mgr._parse_event_records(9, buf, 6, len(buf), 3),
                         [(9, bridge.FMB_EVT_REBOOT, 5, -1)])

    def test_invalid_wb_register_and_reboot_widths_reject_the_whole_packet(self):
        prefix = wb_record(4, 9, 4)
        for width, wire in ((0, 1), (0, 3), (9, 4), (1, 0x0f), (2, 5)):
            with self.subTest(width=width, wire=wire):
                buf = frame(prefix + bytes((width, wire, 0, 3)) + bytes(width), 2)
                self.assertIsNone(bridge.FastModbusEventPortManager._parse_events_wb(
                    9, buf, 6, len(buf), 2))

    def test_wb_queue_can_exceed_delivered_records_but_legacy_count_is_exact(self):
        rec = wb_record(4, 403, 5)
        self.assertEqual(parse_wb(frame(rec, 2), 2),
                         [(9, bridge.FMB_EVT_INPUT, 403, 5)])
        self.assertIsNone(parse_wb(frame(rec + rec, 1), 1))  # 2 present, 1 read
        leg = legacy_record(bridge.FMB_EVT_INPUT, 403, 5)
        self.assertIsNone(parse_legacy(frame(leg, 2), 2))
        self.assertIsNone(parse_legacy(frame(leg + leg, 1), 1))

    def test_empty_payload_with_queued_events(self):
        self.assertEqual(parse_wb(frame(b"", 1), 1), [])
        self.assertIsNone(parse_legacy(frame(b"", 1), 1))


# ── 6. Collision pins (the core of the auto-detection safety argument) ───────
class TestCollisionPins(unittest.TestCase):
    def _mgr(self):
        return bridge.FastModbusEventPortManager("/dev/COMT", 115200)

    def test_wb_reboot_wins_over_legacy_cache(self):
        # 00 0F hi lo is a valid legacy COIL record too (reg 0x0Fxx) — but no
        # range map produces one, so it is always the WB reboot. Without this
        # rule a reflashed module stays event-dead until a service restart.
        mgr = self._mgr()
        mgr._wb_frame_slaves[9] = False          # cached as legacy
        buf = frame(bytes([0x00, 0x0F, 0x01, 0x05]), 1)
        self.assertEqual(mgr._parse_event_records(9, buf, 6, len(buf), 1),
                         [(9, bridge.FMB_EVT_REBOOT, 0x0105, -1)])
        # and the raw legacy parser really does accept those same bytes:
        self.assertEqual(parse_legacy(buf, 1),
                         [(9, bridge.FMB_EVT_COIL, 0x0F01, 5)])

    def test_wb_reboot_wins_when_it_is_not_the_first_record(self):
        # The exact frame that defeated a position-only rule: an AI value whose
        # high byte (0x02) doubles as the next legacy type byte lets the legacy
        # grammar consume the whole frame exactly, reboot and all.
        mgr = self._mgr()
        mgr._wb_frame_slaves[9] = False          # cached as legacy
        records = bytes([0x02, 0x04, 0x01, 0x93, 0x34, 0x02]) \
            + bytes([0x00, 0x0F, 0x00, 0x05])
        buf = frame(records, 2)
        # Both grammars accept it — the length check cannot decide:
        self.assertIsNotNone(parse_legacy(buf, 2))
        self.assertEqual(mgr._parse_event_records(9, buf, 6, len(buf), 2), [
            (9, bridge.FMB_EVT_INPUT, 403, 564),
            (9, bridge.FMB_EVT_REBOOT, 5, -1),
        ])

    def test_wb_reboot_wins_from_the_middle_of_a_frame(self):
        mgr = self._mgr()
        mgr._wb_frame_slaves[9] = False
        records = (wb_record(1, 3, 1) + wb_record(0x0F, 5, 0)
                   + wb_record(4, 403, 564))
        buf = frame(records, 3)
        out = mgr._parse_event_records(9, buf, 6, len(buf), 3)
        self.assertEqual([e[1] for e in out], [
            bridge.FMB_EVT_COIL, bridge.FMB_EVT_REBOOT, bridge.FMB_EVT_INPUT])

    def test_rule_does_not_hijack_a_genuine_legacy_reboot_frame(self):
        # A real legacy frame carrying a legacy reboot must still read as
        # legacy — the rule fires on the WB grammar succeeding, not on 0x0F.
        mgr = self._mgr()
        mgr._wb_frame_slaves[9] = False
        records = (legacy_record(bridge.FMB_EVT_COIL, 1, 1)
                   + legacy_record(bridge.FMB_EVT_REBOOT, 0, 0))
        buf = frame(records, 2)
        self.assertIsNone(parse_wb(buf, 2))
        self.assertEqual(mgr._parse_event_records(9, buf, 6, len(buf), 2), [
            (9, bridge.FMB_EVT_COIL, 1, 1),
            (9, bridge.FMB_EVT_REBOOT, 0, -1),
        ])
        self.assertIs(mgr._wb_frame_slaves[9], False)

    def test_handshake_contract_still_governs_a_reboot_free_frame(self):
        # The rule overrides the cache ONLY for a reboot. Everything else still
        # follows the handshake-confirmed contract, and a frame only one
        # grammar accepts still falls through to that grammar.
        mgr = self._mgr()
        wb_only = frame(wb_record(4, 403, 564), 1)
        legacy_only = frame(legacy_record(bridge.FMB_EVT_INPUT, 403, 564), 1)
        self.assertIsNone(parse_legacy(wb_only, 1))
        self.assertIsNone(parse_wb(legacy_only, 1))
        mgr._wb_frame_slaves[9] = False                   # cached legacy
        self.assertEqual(mgr._parse_event_records(9, wb_only, 6,
                                                  len(wb_only), 1),
                         [(9, bridge.FMB_EVT_INPUT, 403, 564)])
        self.assertIs(mgr._wb_frame_slaves[9], False)     # cache not rewritten
        mgr._wb_frame_slaves[9] = True                    # cached WB
        self.assertEqual(mgr._parse_event_records(9, legacy_only, 6,
                                                  len(legacy_only), 1),
                         [(9, bridge.FMB_EVT_INPUT, 403, 564)])

    def test_single_record_legacy_frames_never_satisfy_scalar_wb_grammar(self):
        # Scope, stated narrowly on purpose: this corpus builds ONE-record
        # frames only, so on its own it says nothing about multi-record frames
        # (a two-record frame can be accepted where each record alone is not).
        # The general statement — for every n — is
        # test_no_first_record_a_legacy_frame_can_carry_satisfies_the_scalar_wb_gate
        # below.
        vals = (0, 1, 0x7F, 0x80, 0xFF, 0x0100, 0x0F0F, 0xFFFF)
        checked = 0
        for (evt_type, start, count) in all_event_ranges():
            for reg in range(start, start + count):
                for val in vals:
                    buf = frame(legacy_record(evt_type, reg, val), 1)
                    self.assertIsNotNone(parse_legacy(buf, 1))
                    self.assertIsNone(
                        parse_wb(buf, 1),
                        f"legacy type={evt_type} reg={reg} val={val} "
                        f"parsed as WB")
                    checked += 1
        self.assertGreater(checked, 500, "corpus went vacuous")

    def test_no_first_record_a_legacy_frame_can_carry_satisfies_the_scalar_wb_gate(self):
        # THE invariant the auto-detection rests on, stated at the gate so it
        # holds for a frame of ANY length: a WB record fits the native control only
        # when buf[pos+1] is a wire code and buf[pos] equals that wire's payload
        # length. In a legacy record those two bytes are the type and the
        # register HIGH byte. The corpus below is every (type, reg_high) pair a
        # genuine legacy frame of this device set can START with — the
        # configured ranges (today [(0,0), (2,0), (3,0), (3,1), (3,2)]) PLUS a
        # reboot, which is not a configured range yet can stand first and whose
        # register is unconstrained, hence all 256 high bytes. None passes the
        # gate, so such a frame fails scalar WB on its FIRST record and therefore as a
        # whole, for every n. A failure here means auto-detection is no longer
        # safe — see docs/contracts/fmb-event-wire.md — NOT that the test needs
        # relaxing.
        configured = {(evt_type, (reg >> 8) & 0xFF)
                      for (evt_type, start, count) in all_event_ranges()
                      for reg in range(start, start + count)}
        self.assertGreaterEqual(len(configured), 5, "pair corpus went vacuous")
        reboot = {(bridge.FMB_EVT_REBOOT, rh) for rh in range(256)}
        for (evt_type, reg_high) in sorted(configured | reboot):
            self.assertFalse(
                reg_high in WIRE_PLEN and WIRE_PLEN[reg_high] == evt_type,
                f"a legacy record type={evt_type} reg_high={reg_high:#04x} "
                f"now satisfies the WB gate — the two grammars became "
                f"ambiguous on a record a legacy frame can start with")

    def test_legacy_reboot_standing_first_is_not_hijacked(self):
        # The frame-level companion to the gate pin: a genuine legacy frame
        # whose FIRST record is a reboot must still read as legacy, at every
        # register high byte, even for a slave cached as legacy. (The other
        # no-hijack pin puts the reboot second.)
        mgr = self._mgr()
        mgr._wb_frame_slaves[9] = False
        for reg_high in range(256):
            reg = (reg_high << 8) | 0x05
            records = (legacy_record(bridge.FMB_EVT_REBOOT, reg, 0)
                       + legacy_record(bridge.FMB_EVT_COIL, 1, 1))
            buf = frame(records, 2)
            self.assertIsNone(parse_wb(buf, 2),
                              f"legacy reboot at reg_high={reg_high:#04x} "
                              f"parsed as WB")
            self.assertEqual(
                mgr._parse_event_records(9, buf, 6, len(buf), 2),
                [(9, bridge.FMB_EVT_REBOOT, reg, -1),
                 (9, bridge.FMB_EVT_COIL, 1, 1)])

    def test_configured_ranges_stay_below_their_collision_limit(self):
        # The readable corollary of the gate property: how far each type's
        # registers may grow before its FIRST-record bytes start colliding.
        # Derived from WIRE_PLEN, not hand-copied: COIL 0x0F00, DISCRETE
        # 0x0100 (not 0x0F00 — wires 1 and 2 both carry a 1-byte payload),
        # HOLDING 0x0300, INPUT unbounded (no wire code carries a 3-byte
        # payload, so an INPUT record never satisfies the gate).
        ranges = all_event_ranges()
        self.assertGreater(len(ranges), 10)
        checked = 0
        for (evt_type, start, count) in ranges:
            limit = first_record_collision_limit(evt_type)
            if limit is None:
                continue
            last = start + count - 1
            self.assertLess(last, limit,
                            f"range type={evt_type} {start}..{last} crosses "
                            f"the {limit:#06x} collision limit")
            checked += 1
        self.assertGreater(checked, 0, "no bounded type in the corpus")

    def test_configured_ranges_never_yield_count_one(self):
        # The second latent invariant: at COUNT == 1 the WB and legacy
        # configure_events frames have the same length and differ only in the
        # type byte, so an old firmware could ACCEPT the WB frame and configure
        # the WRONG event type. Safe only while no range map emits COUNT == 1 —
        # see docs/contracts/fmb-event-wire.md.
        ranges = all_event_ranges()
        self.assertGreater(len(ranges), 10)
        for (evt_type, start, count) in ranges:
            self.assertGreaterEqual(
                count, 2,
                f"range type={evt_type} start={start} has count=1 — the WB "
                f"and legacy configure_events frames become ambiguous")


# ── 10. Bus-garbage robustness ───────────────────────────────────────────────
class TestGarbageFrames(unittest.TestCase):
    def test_random_frames_never_raise_and_never_over_report(self):
        rnd = random.Random(20260728)
        mgr = bridge.FastModbusEventPortManager("/dev/COMT", 115200)
        for _ in range(2000):
            n_events = rnd.randrange(0, 256)
            data = bytes(rnd.randrange(0, 256)
                         for _ in range(rnd.randrange(0, 40)))
            buf = frame(data, n_events)
            out = mgr._parse_event_records(9, buf, 6, len(buf), n_events)
            if out is not None:
                self.assertLessEqual(len(out), n_events)


# MR event and classic publication must share the same configuration boundary.
CAP = 0x8000


class Recorder(FakePub):
    def __init__(self):
        self.values = []
        self.errors = []
        self.units = []

    def device_online(self, *a, **k):
        pass

    def pub_control(self, dev, name, value, **opts):
        self.values.append((name, value))

    def pub_error(self, dev, name, error):
        self.errors.append((name, error))

    def pub_control_units(self, dev, name, units):
        self.units.append((name, units))


def ai_words(code, raw, lo=0, hi=3000):
    return [code, 0, 0, raw, 0, lo, hi]


def st(gen=5, ready=CAP | 1, flags=1, completed=None):
    return [0xA101, flags, gen, gen if completed is None else completed, ready]


class FakePort:
    def __init__(self, reads, classic=(), faults=((0, 0), (0, 0)), version=(1, 0, 13, 12)):
        self.max_read_regs = 42
        self.stat = deque(reads)
        self.fault = deque(faults)
        self.version = version
        self.classic = deque(classic)
        self.calls = []

    @staticmethod
    def _result(value):
        if isinstance(value, Exception):
            raise value
        return list(value)

    def read_input_registers(self, addr, start, count, **kw):
        self.calls.append((4, start, count))
        if start == 569 and count == 5:
            return self._result(self.stat.popleft())
        if start == 107 and count == 2:
            return self._result(self.fault.popleft())
        if start == 320 and count == 4:
            return self._result(self.version)
        if start == 400:
            result = self._result(self.classic.popleft())
            if len(result) != count:
                raise AssertionError("unexpected block count")
            return result
        raise AssertionError(f"unexpected FC04 {addr} {start} {count}")

    def read_holding_registers(self, addr, start, count, **kw):
        self.calls.append((3, start, count))
        if start == 400:
            result = self._result(self.classic.popleft())
            if len(result) != count:
                raise AssertionError("unexpected block count")
            return result
        raise AssertionError(f"unexpected FC03 {addr} {start} {count}")


class TestPoll(unittest.TestCase):
    def setUp(self):
        self.pub = Recorder()
        self.p = mr.MR02mPoller({"id": "mr-host-fixture", "type": "mr02m", "address": 12}, self.pub)
        self.p._mod_type = 12
        self.p._ai = self.p._fmb_ai = 1
        self.p.log_poll_fail = lambda *a: None

    def run_poll(self, wire):
        with patch.object(self.p, "get_port", return_value=wire):
            self.p._poll_ai_ao()

    def send_event(self, raw, source=1, t=1e10):
        self.p.fmb_dispatch_observed(
            FMB_EVT_INPUT, 403 + 7 * (source - 1), raw, query_started_at=t, context=0
        )

    def test_config_receipt_does_not_publish_zero_or_relabel_legacy_retained(self):
        self.p._ai_types[1] = 35
        self.p._publish_confirmed_ai({1: 40})
        self.assertEqual(self.pub.values, [])
        self.assertEqual(self.pub.units, [])
        self.assertEqual(self.pub.errors, [("ai_1", "r")])
        self.send_event(2400)
        self.assertEqual(self.pub.values, [])

    def test_real_config_write_at_wrap_and_later_first_publication(self):
        class CfgPort:
            generation = 65534
            st = 35
            sends = []

            def read_holding_registers(self, addr, start, count, **kw):
                if start == 569 and count == 4:
                    return st(self.generation, 0)[:4]
                if start == 270 and count == 2:
                    return [100, 200]
                if start == 400:
                    return ai_words(self.st, 0)[:count]
                raise AssertionError(f"unexpected holding {start}/{count}")

            def read_input_registers(self, addr, start, count, **kw):
                if start == 105 and count == 2:
                    return [500, 2]  # same fixture boot
                if start == 569 and count == 5:
                    return st(self.generation, CAP)
                raise AssertionError(f"unexpected input {start}/{count}")

            def write_register(self, addr, start, value, **kw):
                self.sends.append((addr, start, value))
                self.generation = 1
                self.st = value

        port = CfgPort()
        with (
            patch.object(self.p, "get_port", return_value=port),
            patch.object(self.p, "_persist_ai_sensor_types") as persist,
            patch.object(mr.DeviceLiveCache, "flush_file"),
        ):
            self.p._apply_ai_types({1: 40})
        self.assertEqual(port.sends, [(12, 400, 40)])
        persist.assert_called_once_with({1: 40})
        self.assertEqual(self.pub.values, [])
        self.run_poll(FakePort([st(1, CAP), st(1, CAP)], [ai_words(40, 0, 400, 2000)]))
        self.assertEqual(self.pub.values, [])
        self.run_poll(FakePort([st(1), st(1)], [ai_words(40, 1200, 400, 2000)]))
        self.assertEqual(self.pub.values, [("ai_1", "12.0")])

    def test_bit_false_then_zero_true_publishes_only_real_zero(self):
        self.p._publish_confirmed_ai({1: 35})
        self.run_poll(FakePort([st(ready=CAP), st(ready=CAP)], [ai_words(35, 0)]))
        self.assertEqual(self.pub.values, [])
        self.assertEqual(self.pub.units, [])
        self.run_poll(FakePort([st(), st()], [ai_words(35, 0)]))
        self.assertEqual(self.pub.values, [("ai_1", "0.0")])
        self.assertEqual(self.pub.errors[-1], ("ai_1", ""))

    def test_real_classic_read_in_both_guards_then_no_naked_event_even_after_empty(self):
        f = FakePort([st(), st()], [ai_words(40, 1200, 400, 2000)])
        self.run_poll(f)
        self.assertEqual(f.calls, [(4, 569, 5), (4, 107, 2), (4, 400, 7), (4, 107, 2), (4, 569, 5)])
        self.assertEqual(self.pub.values, [("ai_1", "12.0")])
        self.p.fmb_empty_observed(query_started_at=1e10, context=0)
        self.send_event(2400, t=1e10 + 1)
        self.assertEqual(self.pub.values, [("ai_1", "12.0")])

    def test_mismatched_generation_or_pending_rejects(self):
        self.run_poll(FakePort([st(5), st(6)], [ai_words(40, 1200, 400, 2000)]))
        self.run_poll(FakePort([st(flags=3, gen=6, completed=5)], [ai_words(40, 1200, 400, 2000)]))
        self.assertEqual(self.pub.values, [])
        self.assertEqual(self.pub.errors[-1], ("ai_1", "r"))

    def test_late_fault_and_cleared_publication_bit_both_block(self):
        self.run_poll(FakePort([st(), st()], [ai_words(40, 1200, 400, 2000)], faults=((0, 0), (0, 1))))
        self.run_poll(FakePort([st(), st(ready=CAP)], [ai_words(40, 1200, 400, 2000)]))
        self.assertEqual(self.pub.values, [])

    def test_mirrored_channel_checks_parent_publication_and_parent_alarm(self):
        self.p._ai = self.p._fmb_ai = 2
        classic = ai_words(41, 250) + ai_words(41, 0)
        self.run_poll(FakePort([st(ready=CAP | 2), st(ready=CAP | 2)], [classic]))
        self.assertEqual(self.pub.values, [])
        self.run_poll(FakePort([st(ready=CAP | 3), st(ready=CAP | 3)], [classic], faults=((1, 0), (1, 0))))
        self.assertEqual(self.pub.values, [])
        self.run_poll(FakePort([st(ready=CAP | 3), st(ready=CAP | 3)], [classic]))
        self.assertEqual(self.pub.values, [("ai_1", "25.0"), ("ai_2", "25.0")])

    def test_different_bit_mask_prevents_partial_guard_even_when_selected_bit_unchanged(self):
        self.p._ai = self.p._fmb_ai = 2
        classic = ai_words(40, 1200, 400, 2000) + ai_words(35, 250)
        self.run_poll(FakePort([st(ready=CAP | 1), st(ready=CAP | 3)], [classic]))
        self.assertEqual(self.pub.values, [])

    def test_manual_current_span_raw_and_inverted_unipolar_span_not_published(self):
        self.run_poll(FakePort([st(), st()], [ai_words(40, 122, 2000, 400)]))
        self.assertEqual(self.pub.values, [])
        self.run_poll(FakePort([st(), st()], [ai_words(40, 122, 0, 3000)]))
        self.assertEqual(self.pub.values, [("ai_1", "122")])
        self.assertEqual(self.pub.units, [("ai_1", "raw")])

    def test_point_timeout_is_not_capability_probe_and_new_missing_cap_blocks(self):
        self.run_poll(FakePort([IOError("timeout")], [ai_words(40, 0, 400, 2000)]))
        self.run_poll(FakePort([st(ready=0)], [ai_words(40, 0, 400, 2000)]))
        self.run_poll(FakePort([IOError("Modbus exception 2 on FC04")], [ai_words(40, 0, 400, 2000)]))
        self.assertEqual(self.pub.values, [])
        self.assertIsNone(self.p._ai_published_capability)

    def test_boot_invalidate_clears_air_type_cache_and_keeps_legacy_fmb_closed(self):
        self.run_poll(FakePort([st(), st()], [ai_words(40, 1200, 400, 2000)]))
        self.p.fmb_firmware_invalidate()
        self.send_event(2400)
        self.assertEqual(self.pub.values, [("ai_1", "12.0")])
        self.assertEqual(self.p._ai_types, {})

    def test_sticky_capability_rejects_legacy_downgrade_and_reserved_bit(self):
        self.run_poll(FakePort([st(), st()], [ai_words(40, 1200, 400, 2000)]))
        self.run_poll(FakePort([st(ready=0)], [ai_words(40, 0, 400, 2000)], version=(1, 0, 13, 11)))
        self.run_poll(FakePort([st(ready=CAP | 0x1000 | 1)], [ai_words(40, 0, 400, 2000)]))
        self.assertEqual(self.pub.values, [("ai_1", "12.0")])

    def test_legacy_keeps_classic_then_real_empty_releases_fmb_not_time(self):
        self.run_poll(
            FakePort([st(ready=0), st(ready=0)], [ai_words(40, 1200, 400, 2000)], version=(1, 0, 13, 11))
        )
        floor = self.p._ai_read_floor[1]
        with patch.object(mr.time, "monotonic", return_value=floor + 3600):
            self.p.fmb_query_context()
        self.p.fmb_empty_observed(query_started_at=floor, context=0)
        self.send_event(1600, t=floor + 3601)
        self.assertEqual(self.pub.values, [("ai_1", "12.0")])
        self.p.fmb_empty_observed(query_started_at=floor + 3602, context=0)
        self.send_event(1600, t=floor + 3603)
        self.assertEqual(self.pub.values, [("ai_1", "12.0"), ("ai_1", "16.0")])

    def test_older_cap_exception_version_checked_only_legacy(self):
        err = IOError("Modbus exception 2 on FC04")
        self.run_poll(FakePort([err, err], [ai_words(35, 100)], version=(1, 0, 11, 6)))
        self.assertEqual(self.pub.values, [("ai_1", "1.0")])


class TestApplyRing(unittest.TestCase):
    def setUp(self):
        self.p = mr.MR02mPoller({"id": "mr-epoch", "type": "mr02m", "address": 12}, Recorder())

    def test_completed_before_wrap_and_after_wrap(self):
        op = mr._AiApply(self.p)
        cases = deque(
            [st(65534, 0)[:4]] * 2 + [st(1, 0, flags=3, completed=65534)[:4]] * 2 + [st(1, 0)[:4]] * 2
        )
        op.read = lambda *a: tuple(cases.popleft())
        self.assertEqual(op.status(), (1, 65534, 65534))
        self.assertEqual(op.status(), (3, 1, 65534))
        self.assertEqual(op.status(), (1, 1, 1))

    def test_actual_apply_function_writes_at_wrap(self):
        op = mr._AiApply(self.p)
        op.idle = lambda g: g
        op.status = lambda: (3, 1, 65534)
        op.observe = lambda a, b, g: g
        log = []

        class Port:
            def write_register(self, *a, **kw):
                log.append(a)

        with patch.object(self.p, "get_port", return_value=Port()):
            self.assertEqual(op.apply({1: 40}, [1], 65534), 1)
        self.assertEqual(log, [(12, 400, 40)])

    def test_generation_roll_back_skip_zero_reserved_and_completed_ahead(self):
        for previous, following in [
            ((40, 40), st(39, 0)[:4]),
            ((40, 40), st(42, 0)[:4]),
            ((40, 40), st(0, 0)[:4]),
            ((40, 40), st(65535, 0)[:4]),
            ((40, 40), st(41, 0, completed=42)[:4]),
        ]:
            op = mr._AiApply(self.p)
            op.last = previous
            op.read = lambda *a: tuple(following)
            with self.assertRaises(OSError):
                op.status()


class MatrixPort(FakePort):
    """A classic FC04 trace replayed at both APP revisions, chunked like ttyS."""

    def __init__(self, count, suffix, block, *, published=True, faults=((0, 0), (0, 0)), lost=None):
        status = st(ready=(CAP | ((1 << count) - 1 if published else 0)) if suffix == 12 else 0)
        super().__init__([status, status], faults=faults, version=(1, 0, 13, suffix))
        self.max_read_regs = 24
        self.block, self.lost = block, lost

    def read_input_registers(self, addr, start, count, **kw):
        if start == self.lost:
            raise IOError("RTU disconnected")
        if 400 <= start < 484:
            self.calls.append((4, start, count))
            return self.block[start - 400 : start - 400 + count]
        return super().read_input_registers(addr, start, count, **kw)


class AiCommandPort(FakePort):
    """Apply each acknowledged change immediately, or report a pre-status APP."""

    def __init__(self, generation=None, missing=(0, 0, 0, 0)):
        super().__init__([], version=(1, 0, 12, 27))
        self.generation = generation
        self.missing = missing
        self.types = {400: 35, 407: 35}
        self.writes = []

    def read_holding_registers(self, addr, start, count, **kw):
        if (start, count) == (569, 4):
            return st(self.generation)[:4] if self.generation else self._result(self.missing)
        if (start, count) == (270, 2):
            return [123, 1]
        return ai_words(self.types[start], 0)[:count]

    def read_input_registers(self, addr, start, count, **kw):
        if (start, count) == (105, 2):
            return [3600, 0]
        return super().read_input_registers(addr, start, count, **kw)

    def write_register(self, addr, start, value, **kw):
        self.writes.append((start, value))
        self.types[start] = value
        if self.generation:
            self.generation += 1


class TestMrAiFences(unittest.TestCase):
    def setUp(self):
        for name in ("_sensor_types", "_sensor_type_confirmations"):
            patched = patch.object(mr.DeviceLiveCache, name, {})
            patched.start()
            self.addCleanup(patched.stop)
        for patched in (patch.object(mr.DeviceLiveCache, "flush_file"),
                        patch.object(mr.DeviceLiveCache, "set_online")):
            patched.start()
            self.addCleanup(patched.stop)

    def poller(self, count=1):
        p = mr.MR02mPoller({"id": "mr-fences", "type": "mr02m", "address": 6}, Recorder())
        p._mod_type = 12
        p._ai = p._fmb_ai = count
        p.log_poll_fail = lambda *args: None
        persist = patch.object(p, "_persist_ai_sensor_types")
        persist.start()
        self.addCleanup(persist.stop)
        return p

    @staticmethod
    def poll(p, wire):
        with patch.object(p, "get_port", return_value=wire):
            p._poll_ai_ao()

    def test_bad_pair_cannot_revive_a_previous_generation_on_either_leg(self):
        for suffix, confirmed, current in ((11, 7, 8), (12, 7, 8), (12, 65534, 1)):
            for bad_p, bad_n in ((65535, 41), (65535, 0), (22, 41), (41, 65535)):
                with self.subTest(app=suffix, generation=current, p=bad_p, n=bad_n):
                    p = self.poller(2)
                    command = AiCommandPort(confirmed - 2)
                    with patch.object(p, "get_port", return_value=command):
                        p._writeback_ai_type(1, 41)
                    self.assertEqual(command.writes, [(400, 41), (407, 41)])
                    self.assertEqual(command.generation, confirmed)
                    p._persist_ai_sensor_types.assert_called_once_with({1: 41, 2: 41})

                    def observe(gen, raw, first=41, second=0):
                        status = st(gen, CAP | 3 if suffix == 12 else 0)
                        words = ai_words(first, raw) + ai_words(second, 55)
                        self.poll(p, FakePort([status, status], [words], version=(1, 0, 13, suffix)))

                    observe(current, 100, bad_p, bad_n)
                    self.assertEqual(dict(p.pub.errors)["ai_2"], "r")
                    before = list(p.pub.values), list(p.pub.units)
                    for raw in (700, 800):
                        observe(confirmed, raw)
                    self.assertEqual((p.pub.values, p.pub.units), before)
                    self.assertEqual(dict(p.pub.errors), {"ai_1": "r", "ai_2": "r"})
                    recovered = 41 if bad_p == 41 else 22
                    if suffix == 11:
                        observe(current, 850, recovered)
                    observe(current, 900, recovered)
                    self.assertEqual(dict(p.pub.values), {"ai_1": "90.0", "ai_2": "90.0"})
                    self.assertEqual(dict(p.pub.errors), {"ai_1": "", "ai_2": ""})
                    p._persist_ai_sensor_types.assert_called_once_with({1: 41, 2: 41})

    def test_poll_only_pair_rejects_rollback_and_recovers_without_a_write(self):
        for suffix, initial, current in ((11, 7, 8), (12, 7, 8), (12, 65534, 1)):
            with self.subTest(app=suffix, generation=current):
                p = self.poller(2)

                def observe(gen, raw, parent=41, child=0, high=3000):
                    status = st(gen, CAP | 3 if suffix == 12 else 0)
                    words = ai_words(parent, raw, 0, high) + ai_words(child, raw, 0, 2000)
                    self.poll(p, FakePort([status, status], [words], version=(1, 0, 13, suffix)))

                observe(initial, 100)
                first = [("ai_1", "10.0"), ("ai_2", "10.0")]
                self.assertEqual(p.pub.values, first)
                observe(current, 200, 65535)
                observe(initial, 700)
                observe(initial, 800)
                self.assertEqual(p.pub.values, first)
                self.assertEqual(dict(p.pub.errors), {"ai_1": "r", "ai_2": "r"})
                observe(current, 300)
                self.assertEqual(dict(p.pub.values), {"ai_1": "30.0", "ai_2": "30.0"})

                # No MQTT command owns this generation. An external change
                # of type or span still follows the ordinary freshness rules.
                if suffix == 11:
                    observe(current, 400, 35, 39)
                    self.assertEqual(dict(p.pub.values), {"ai_1": "30.0", "ai_2": "30.0"})
                observe(current, 500, 35, 39)
                self.assertEqual(dict(p.pub.units), {"ai_1": "V", "ai_2": "mA"})
                if suffix == 11:
                    observe(current, 600, 35, 39, 2500)
                    self.assertEqual(dict(p.pub.values)["ai_1"], "5.0")
                observe(current, 650, 35, 39, 2500)
                self.assertEqual(dict(p.pub.values), {"ai_1": "650", "ai_2": "6.5"})
                p.fmb_firmware_invalidate()
                if suffix == 11:
                    observe(initial, 200)
                observe(initial, 250)
                self.assertEqual(dict(p.pub.values), {"ai_1": "25.0", "ai_2": "25.0"})
                self.assertEqual(dict(p.pub.errors), {"ai_1": "", "ai_2": ""})
                p._persist_ai_sensor_types.assert_not_called()
                self.assertNotIn(p.device_id, mr.DeviceLiveCache._sensor_type_confirmations)

    def test_first_coherent_status_counts_even_when_the_first_type_is_invalid(self):
        for suffix in (10, 11, 12):
            with self.subTest(app=suffix):
                p = self.poller()
                for generation, code in ((8, 65535), (7, 35), (8 + 32767, 35), (8, 35)):
                    self.assertEqual(p.pub.values, [])
                    status = st(generation, CAP | 1 if suffix == 12 else 0)
                    self.poll(p, FakePort([status, status], [ai_words(code, 700)],
                                          version=(1, 0, 13, suffix)))
                self.assertEqual(p.pub.values, [("ai_1", "7.0")])

    def test_plain_fc03_without_apply_status_never_invents_a_generation(self):
        p = self.poller()
        for code, raw, high in ((35, 700, 3000), (39, 800, 2000)):
            self.poll(p, FakePort([[0] * 5] * 2, [ai_words(code, raw, 0, high)],
                                  version=(1, 0, 12, 27)))
        self.assertEqual(p.pub.values, [("ai_1", "7.0"), ("ai_1", "8.0")])
        self.assertEqual(p._ai_generation_floor, {})
        self.assertFalse(p._ai_apply_required)

    def test_first_ready_survives_a_failed_sample_for_both_writers(self):
        for suffix in (11, 12):
            for startup in (False, True):
                for missing in ([0] * 4, OSError("Modbus exception 2 on FC03")):
                    with self.subTest(app=suffix, startup=startup, missing=missing):
                        p = self.poller()
                        status = st(5, CAP | 1 if suffix == 12 else 0)
                        self.poll(p, FakePort([status], faults=[TimeoutError()], version=(1, 0, 13, suffix)))
                        self.assertEqual(p.pub.errors, [("ai_1", "r")])
                        command = AiCommandPort(missing=missing)
                        with patch.object(p, "get_port", return_value=command):
                            if startup:
                                p._channels = {"ai": [{"ch": 1, "sensor_type": 39}]}
                                p._apply_configured_ai_sensor_types()
                            else:
                                p._writeback_ai_type(1, 39)
                            self.assertEqual(command.writes, [])
                            self.assertEqual(p.pub.errors[-1], ("ai_1", "w"))
                            p._persist_ai_sensor_types.assert_not_called()
                            command.generation = 5
                            p._writeback_ai_type(1, 39)
                        self.assertEqual(command.writes, [(400, 39)])
                        p._persist_ai_sensor_types.assert_called_once_with({1: 39})
                        self.assertEqual(p.pub.errors[-1], ("ai_1", "r"))
                        for raw in ((700, 800) if suffix == 11 else (800,)):
                            self.assertEqual(p.pub.values, [])
                            ready = st(6, CAP | 1 if suffix == 12 else 0)
                            self.poll(p, FakePort([ready, ready], [ai_words(39, raw, 0, 2000)],
                                                  version=(1, 0, 13, suffix)))
                        self.assertEqual(p.pub.values, [("ai_1", "8.0")])

    def test_partial_pair_cannot_fall_back_to_a_legacy_retry(self):
        for suffix in (11, 12):
            with self.subTest(app=suffix):
                p = self.poller(2)
                status = st(5, CAP | 3 if suffix == 12 else 0)
                self.poll(p, FakePort([status], faults=[TimeoutError()], version=(1, 0, 13, suffix)))
                self.assertEqual(p._ai_mode, "published" if suffix == 12 else "transition")
                self.assertTrue(p._ai_apply_required)
                command = AiCommandPort(5)
                write = command.write_register

                def lose_status(*args, **kwargs):
                    write(*args, **kwargs)
                    command.generation = None

                command.write_register = lose_status
                with patch.object(p, "get_port", return_value=command):
                    p._writeback_ai_type(1, 41)
                    p._writeback_ai_type(1, 41)
                self.assertEqual(command.writes, [(400, 41)])
                self.assertEqual(dict(p.pub.errors), {"ai_1": "w", "ai_2": "w"})
                self.assertEqual(p.pub.values, [])
                p._persist_ai_sensor_types.assert_not_called()

    def test_new_status_after_legacy_admission_cancels_each_unsent_write(self):
        apply = mr._AiApply.apply
        for suffix in (11, 12):
            for startup in (False, True):
                for index in (0, 1):
                    with self.subTest(app=suffix, startup=startup, before_leg=index + 1):
                        p = self.poller(2)
                        command = AiCommandPort()
                        status = st(5, CAP | 3 if suffix == 12 else 0)
                        wire = FakePort([status], faults=[TimeoutError()], version=(1, 0, 13, suffix))
                        poll = self.poll

                        class Interleaved(dict):
                            def items(self):
                                # The second idle check has returned. Yield to
                                # the poller before P or between the two FC06s.
                                for i, item in enumerate(super().items()):
                                    if i == index:
                                        poll(p, wire)
                                    yield item

                        def interleave(op, changes, affected, generation):
                            return apply(op, Interleaved(changes), affected, generation)

                        with patch.object(p, "get_port", return_value=command), \
                                patch.object(mr._AiApply, "apply", interleave):
                            if startup:
                                p._channels = {"ai": [{"ch": 1, "sensor_type": 41}]}
                                p._apply_configured_ai_sensor_types()
                            else:
                                p._writeback_ai_type(1, 41)
                        self.assertTrue(p._ai_apply_required)
                        self.assertEqual(wire.calls[-1], (4, 107, 2))
                        self.assertEqual(command.writes, [(400, 41)][:index])
                        self.assertEqual(dict(p.pub.errors), {"ai_1": "w", "ai_2": "w"})
                        self.assertEqual(p.pub.values, [])
                        p._persist_ai_sensor_types.assert_not_called()

    def test_wait_for_a_status_probe_cannot_extend_the_legacy_write_deadline(self):
        p = self.poller()
        command = AiCommandPort()
        with patch.object(p, "get_port", return_value=command), \
                patch.object(p, "_ai_status_lock") as gate:
            # Four absent status reads finish. A poll still owns the gate
            # when the remaining command budget expires before the FC06.
            gate.acquire.side_effect = [True] * 4 + [False]
            p._writeback_ai_type(1, 39)
        waits = [call.kwargs["timeout"] for call in gate.acquire.call_args_list]
        self.assertEqual(len(waits), 5)
        self.assertTrue(0 < waits[-1] <= waits[0] <= 12)
        self.assertEqual(gate.release.call_count, 4)
        self.assertEqual(command.writes, [])
        self.assertEqual(p.pub.errors[-1], ("ai_1", "w"))
        p._persist_ai_sensor_types.assert_not_called()

    def test_failed_first_read_cannot_enable_an_older_publication_path_until_reboot(self):
        for suffix in (11, 12):
            with self.subTest(app=suffix):
                p = self.poller()
                status = st(5, CAP | 1 if suffix == 12 else 0)
                self.poll(p, FakePort([status], faults=[TimeoutError()], version=(1, 0, 13, suffix)))
                self.poll(p, FakePort([TimeoutError()]))
                older = st(5, 0)
                self.poll(p, FakePort([older, older], [ai_words(35, 700)], version=(1, 0, 13, suffix - 1)))
                self.assertEqual(p.pub.values, [])
                p.fmb_firmware_invalidate()
                self.poll(p, FakePort([older, older], [ai_words(35, 800)], version=(1, 0, 13, 10)))
                self.assertEqual(p.pub.values, [("ai_1", "8.0")])

    def test_one_valid_status_binds_the_boot_even_when_the_next_probe_fails(self):
        holding = FakePort([OSError("Modbus exception 2 on FC04")], version=(1, 0, 13, 11))
        replies = iter([st()[:4], TimeoutError()])
        holding.read_holding_registers = lambda *args: holding._result(next(replies))
        for wire in (holding, FakePort([st(ready=0)], version=TimeoutError()),
                     FakePort([[0] * 5, st()], [ai_words(35, 700)], version=(1, 0, 12, 27))):
            with self.subTest(version=wire.version):
                p = self.poller()
                self.poll(p, wire)
                self.assertEqual(p.pub.values, [])
                command = AiCommandPort()
                with patch.object(p, "get_port", return_value=command):
                    p._writeback_ai_type(1, 39)
                self.assertEqual(command.writes, [])
                self.assertEqual(p.pub.errors[-1], ("ai_1", "w"))

    def test_trailing_ready_also_prevents_a_protocol_downgrade(self):
        p = self.poller()
        self.poll(p, FakePort([[0] * 5, st()], [ai_words(35, 700)], version=(1, 0, 12, 27)))
        self.poll(p, MatrixPort(1, 11, ai_words(35, 800)))
        self.assertEqual(p.pub.values, [])
        self.poll(p, MatrixPort(1, 12, ai_words(35, 900)))
        self.assertEqual(p.pub.values, [("ai_1", "9.0")])

    def test_reboot_during_probe_cannot_restore_a_previous_boots_requirement(self):
        p = self.poller()
        wire = FakePort([st()], faults=[TimeoutError()])
        read = wire.read_input_registers

        def reboot_on_return(*args):
            reply = read(*args)
            p.fmb_firmware_invalidate()
            return reply

        wire.read_input_registers = reboot_on_return
        self.poll(p, wire)
        command = AiCommandPort()
        with patch.object(p, "get_port", return_value=command):
            p._writeback_ai_type(1, 39)
        self.assertEqual(command.writes, [(400, 39)])
        self.assertEqual(p.pub.values, [])
        self.assertEqual(p.pub.errors[-1], ("ai_1", "w"))


class TestMrAiMatrix(unittest.TestCase):
    def setUp(self):
        self.pub = Recorder()
        self.p = mr.MR02mPoller({"id": "mr-matrix", "type": "mr02m", "address": 12}, self.pub)
        self.p.log_poll_fail = lambda *args: None

    def poll(self, suffix, words, **kwargs):
        count = self.p._ai
        port = MatrixPort(count, suffix, words * count, **kwargs)
        with patch.object(self.p, "get_port", return_value=port), patch.object(mr.time, "sleep"):
            self.p._poll_ai_ao()
        return port.calls

    def test_same_trace_at_each_version_and_layout(self):
        for module, count in ((7, 12), (12, 6), (6, 6)):
            for suffix in (11, 12):
                with self.subTest(module=module, suffix=suffix):
                    self.setUp()
                    self.p._mod_type = module
                    self.p._ai = self.p._fmb_ai = count
                    calls = self.poll(suffix, ai_words(35, 1200))
                    self.assertEqual(len(self.pub.values), count)
                    self.assertEqual(
                        [c for c in calls if 400 <= c[1] < 484],
                        [(4, 400 + off, 21) for off in range(0, 7 * count, 21)],
                    )
                    self.pub.values.clear()
                    self.pub.units.clear()
                    self.p._publish_confirmed_ai(dict.fromkeys(range(1, count + 1), 39))
                    self.p.fmb_dispatch(FMB_EVT_INPUT, 403, 1200)
                    # A stale voltage value and zero placeholder must not acquire mA.
                    for _ in range(2):
                        self.poll(suffix, ai_words(39, 1200 if suffix == 11 else 0, 0, 2000), published=False)
                    self.assertEqual((self.pub.values, self.pub.units), ([], []))
                    for word in (0, 1):
                        fault = (1 << (count - 1), 0) if word == 0 else (0, 1 << (count - 1))
                        for faults in ((fault, (0, 0)), ((0, 0), fault)):
                            self.poll(suffix, ai_words(39, 800, 0, 2000), faults=faults)
                            self.assertNotIn((f"ai_{count}", "8.0"), self.pub.values)
                    self.pub.values.clear()
                    self.poll(suffix, ai_words(39, 800, 0, 2000), lost=421)
                    self.assertFalse(self.pub.values)
                    self.poll(suffix, ai_words(39, 800, 0, 2000))
                    self.assertEqual(self.pub.values, [(f"ai_{ch}", "8.0") for ch in range(1, count + 1)])
                    self.assertEqual(self.pub.units, [(f"ai_{ch}", "mA") for ch in range(1, count + 1)])
                    self.pub.values.clear()
                    self.poll(suffix, ai_words(39, 0, 0, 2000))
                    self.assertEqual(self.pub.values, [(f"ai_{ch}", "0.0") for ch in range(1, count + 1)])
                    self.p.fmb_firmware_invalidate()
                    self.pub.values.clear()
                    self.p.fmb_dispatch(FMB_EVT_INPUT, 403, 1200)
                    self.poll(suffix, ai_words(39, 0, 0, 2000), published=False)
                    self.assertEqual(self.pub.values, [])
                    self.poll(suffix, ai_words(39, 400, 0, 2000))
                    self.assertEqual(len(self.pub.values), count)

    def test_external_legacy_retype_and_scale_change_need_observed_raw_transition(self):
        self.p._mod_type, self.p._ai = 12, 1
        self.poll(11, ai_words(35, 1200))
        self.poll(11, ai_words(39, 1200, 0, 2000))
        self.poll(11, ai_words(39, 1200, 0, 2000))
        self.assertEqual(self.pub.units, [("ai_1", "V")])
        self.poll(11, ai_words(39, 0, 0, 2000))
        self.poll(11, ai_words(39, 0, 0, 3000))
        self.assertEqual(self.pub.units, [("ai_1", "V"), ("ai_1", "mA")])
        self.poll(11, ai_words(39, 600, 0, 3000))
        self.assertEqual(self.pub.values, [("ai_1", "12.0"), ("ai_1", "0.0"), ("ai_1", "600")])

    def test_invalid_legacy_app_or_missing_apply_contract_is_not_an_old_board(self):
        self.p._mod_type, self.p._ai = 12, 1
        for version, status in [((0, 1, 2, 3), st(ready=0)), ((1, 0, 13, 11), [0] * 5)]:
            port = FakePort([status, status], [ai_words(35, 0)], version=version)
            with patch.object(self.p, "get_port", return_value=port):
                self.p._poll_ai_ao()
        self.assertFalse(self.pub.values)

    def test_short_or_wrong_type_block_cannot_complete_a_write(self):
        self.p._mod_type, self.p._ai = 12, 1
        self.p._publish_confirmed_ai({1: 39})
        for block in (ai_words(35, 1200), ai_words(39, 1, 0, 2000)[:-1], ai_words(39, False, 0, 2000)):
            self.poll(12, block)
        self.assertEqual((self.pub.values, self.pub.units), ([], []))


if __name__ == "__main__":
    unittest.main()
