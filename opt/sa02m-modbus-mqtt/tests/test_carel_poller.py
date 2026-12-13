#!/usr/bin/env python3
"""CarelPoller (type: carel) — decode, publish set, and the start write plans.

Honesty label: these tests drive the RUNTIME (register bank → decode → MQTT
publish, and MQTT /on → write sequence) against a FakeSerial. The register
BANKS are not invented: every value below was read off the real controllers on
bench 192.168.1.135 COM3 on 2026-09-03 (addr 1 c.pCOmini `CRSTDrAHAQ`, addr 2
uAria `CRSTDm_AHU`), so a decode that drifts from the hardware fails here.
What they do NOT prove: that a write lands correctly on the PLC — the uAria
multi-register setpoint in particular needs the bench check recorded in
docs/contracts/carel-ahu.md.
"""
from __future__ import annotations

import sys
import types
import unittest
from pathlib import Path
from unittest import mock

BRIDGE_DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BRIDGE_DIR))
sys.path.insert(0, str(BRIDGE_DIR.parent / "sa02m-carel"))


def _stub_missing(name: str, module: types.ModuleType) -> None:
    if name not in sys.modules:
        try:
            __import__(name)
        except ImportError:
            sys.modules[name] = module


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

import bridge_carel  # noqa: E402
from sa02m_carel import carel_ahu as ca  # noqa: E402
from sa02m_carel import controls as cc  # noqa: E402


class FakeSerial:
    """ModbusSerial stand-in over crafted banks; records every write in order."""

    def __init__(self, regs=None, coils=None, discretes=None, fc17=b""):
        self.regs = regs or {}
        self.coils = coils or {}
        self.discretes = discretes or {}
        self.fc17 = fc17
        self.writes = []

    def read_input_registers(self, addr, start, count):
        return [self.regs.get(("i", start + i), 0) for i in range(count)]

    def read_holding_registers(self, addr, start, count):
        return [self.regs.get(("h", start + i), 0) for i in range(count)]

    def read_coils(self, addr, start, count):
        return [self.coils.get(start + i, 0) for i in range(count)]

    def read_discrete_inputs(self, addr, start, count):
        return [self.discretes.get(start + i, 0) for i in range(count)]

    def write_register(self, addr, reg, value):
        self.writes.append(("reg", reg, value))

    def write_registers(self, addr, start, values):
        self.writes.append(("regs", start, list(values)))

    def write_coil(self, addr, coil, value):
        self.writes.append(("coil", coil, bool(value)))

    def report_slave_id(self, addr, timeout=0.7):
        return self.fc17


# ── bench banks ──────────────────────────────────────────────────────────────

def crst_bank():
    """c.pCOmini at addr 1, read 2026-09-03."""
    regs = {
        ("i", 1): 0,      # outdoor 0.0
        ("i", 2): 265,    # supply air 26.5
        ("i", 3): 0,      # room probe absent — raw 0
        ("i", 4): 751,    # return water 75.1
        ("i", 21): 100,   # heat valve 100 %
        ("i", 50): 272,   # displayed setpoint 27.2
        ("i", 116): 1,    # UnitStatus = on
        ("h", 49): 0, ("h", 50): 1, ("h", 51): 272, ("h", 52): 205,
        ("h", 53): 800, ("h", 54): 800,
    }
    for a in range(301, 318):
        regs[("i", a)] = 0
    coils = {65: 1, 66: 0, 67: 0, 129: 0, 130: 1, 131: 0, 132: 0}
    discretes = {9: 1, 95: 1, 96: 1}
    return regs, coils, discretes


def uaria_bank():
    """uAria at addr 2, read 2026-09-03 (float32 ABCD across two words)."""
    regs = {}
    for word, (hi, lo) in {
        0: ca.float32_to_be_words(0.0),      # outdoor
        2: ca.float32_to_be_words(27.22),    # supply air
        4: ca.float32_to_be_words(43.59),    # return water
        18: ca.float32_to_be_words(0.0),     # valve
        33: ca.float32_to_be_words(0.0),     # fan %
    }.items():
        regs[("i", word)] = hi
        regs[("i", word + 1)] = lo
    regs[("i", 26)] = 1                      # status = on
    sp = ca.float32_to_be_words(22.0)
    regs[("h", 30)], regs[("h", 31)] = sp
    regs[("h", 32)], regs[("h", 33)] = sp
    regs[("h", 34)] = 2                      # season: auto
    fan_min = ca.float32_to_be_words(22.0)
    regs[("h", 195)], regs[("h", 196)] = fan_min
    regs[("h", 197)] = 7                     # fan step
    coils = {0: 1, 13: 1, 30: 1}
    discretes = {0: 1, 52: 1, 53: 1}
    return regs, coils, discretes


def _poller(family, bank, **cfg):
    regs, coils, discretes = bank
    ser = FakeSerial(regs, coils, discretes)
    base = {"id": "carel-COM3-1", "type": "carel", "family": family,
            "port": "/dev/COM3", "baudrate": 19200, "address": 1,
            "app_version": "2.03.00.46"}
    base.update(cfg)
    pub = mock.Mock()
    p = bridge_carel.CarelPoller(base, pub)
    p.get_port = lambda: ser
    return p, pub, ser


def _published(pub):
    """{control: value} from every pub_control call (poll and echo)."""
    out = {}
    for call in pub.pub_control.call_args_list:
        args = call.args
        out[args[1]] = args[2]
    return out


def _errors(pub):
    return {c.args[1]: c.args[2] for c in pub.pub_error.call_args_list}


class FakeTimer:
    """`threading.Timer` stand-in for the alarm-reset release: records what was
    armed and fires only when a test calls `fire()` — no sleeping, no thread."""

    def __init__(self, interval, function, args=None, kwargs=None):
        self.interval = interval
        self.function = function
        self.args = tuple(args or ())
        self.kwargs = dict(kwargs or {})
        self.daemon = False
        self.started = False
        self.cancelled = False

    def start(self):
        self.started = True

    def cancel(self):
        self.cancelled = True

    def fire(self):
        self.function(*self.args, **self.kwargs)


def pulse_timer_guard():
    """Patcher replacing the bridge's pulse timer for a whole test module.

    Every roster test that writes "1" to each writable control also presses
    `alarm_reset`; with a real timer that press would leave a thread that wakes
    five seconds later and writes to whatever port the pool then holds — over
    TCP, a connect to the bench address. No real timer may outlive its test.
    """
    return mock.patch.object(bridge_carel, "PulseTimer", FakeTimer)


_TIMERS = pulse_timer_guard()


def setUpModule():
    _TIMERS.start()


def tearDownModule():
    _TIMERS.stop()


def _inline_submit(p):
    """Run writeback jobs inline; return the queue keys they were submitted under."""
    keys = []

    def submit(name, job):
        keys.append(name)
        job()

    p._wb_submit = submit
    return keys


class TestCrstPoll(unittest.TestCase):
    def setUp(self):
        self.p, self.pub, self.ser = _poller("crst", crst_bank())
        self.p.poll_io()
        self.values = _published(self.pub)

    def test_temperatures_match_the_bench(self):
        # Only the two wired probes carry a value on the bench unit. This
        # asserted outdoor_temp == "0.0" until 1.0.6.31 — it was pinning the
        # defect, not the behaviour: that zero is an unfitted input, and the
        # test made it look intended. The absence is now pinned in
        # test_absent_outdoor_probe_is_not_published_as_zero.
        self.assertEqual(self.values["supply_temp"], "26.5")
        self.assertEqual(self.values["return_water_temp"], "75.1")
        self.assertNotIn("outdoor_temp", self.values)

    def test_setpoints_and_fans(self):
        self.assertEqual(self.values["setpoint"], "27.2")
        self.assertEqual(self.values["setpoint_summer"], "20.5")
        self.assertEqual(self.values["season"], "0")  # coil 67 is winter
        self.assertEqual(self.values["fan_supply"], "80.0")
        self.assertEqual(self.values["fan_exhaust"], "80.0")

    def test_unit_state(self):
        self.assertEqual(self.values["unit_on"], "1")
        self.assertEqual(self.values["unit_status"], "1")
        self.assertEqual(self.values["plant_state"], ca.PLANT_RUN)
        self.assertEqual(self.values["net_enable"], "1")  # Ma18 coil 130
        self.assertEqual(self.values["sys_mode"], "0")
        self.assertEqual(self.values["pump"], "1")

    def test_status_text_follows_the_firmware_table(self):
        # 2.03.00.46 is past the v2 cut-over, where code 1 reads «Включено».
        self.assertEqual(self.values["unit_status_text"], "Включено")

    def test_no_alarm(self):
        self.assertEqual(self.values["alarm"], "0")
        self.assertEqual(self.values["alarm_count"], "0")
        self.assertEqual(self.values["alarm_text"], "")

    def test_absent_room_probe_is_not_published_as_zero(self):
        # The bench unit has no room sensor and answers raw 0. Publishing 0.0
        # would put a plausible-looking «0 °C in the room» on a smart-home tile.
        self.assertNotIn("room_temp", self.values)
        self.assertEqual(_errors(self.pub).get("room_temp"), "r")

    def test_absent_outdoor_probe_is_not_published_as_zero(self):
        # The defect this pins shipped: the room reading beside it was withheld
        # on an exact zero while this one, from an identically unfitted input,
        # went out as a measurement. On the bench 16 of 18 analog inputs read
        # exactly 0 with no alarm raised, so a zero here is "no probe", not
        # "0 °C outside" — and unlike the room, that lie is seasonally
        # plausible, which is what makes it worth pinning.
        self.assertNotIn("outdoor_temp", self.values)
        self.assertEqual(_errors(self.pub).get("outdoor_temp"), "r")

    def test_a_real_outdoor_reading_is_published(self):
        # A genuine sub-zero reading must survive: only an EXACT zero is judged.
        regs, coils, discretes = crst_bank()
        regs[("i", 1)] = 0x10000 - 74      # -7.4 °C as int16 x10
        p, pub, _ = _poller("crst", (regs, coils, discretes))
        p.poll_io()
        self.assertEqual(_published(pub)["outdoor_temp"], "-7.4")

    def test_a_real_room_reading_is_published(self):
        regs, coils, discretes = crst_bank()
        regs[("i", 3)] = 221
        p, pub, _ = _poller("crst", (regs, coils, discretes))
        p.poll_io()
        self.assertEqual(_published(pub)["room_temp"], "22.1")


class TestCrstAlarms(unittest.TestCase):
    def test_a_set_alarm_bit_drives_state_and_text(self):
        regs, coils, discretes = crst_bank()
        regs[("i", 301)] = 1 << 1          # E01 fire alarm
        p, pub, _ = _poller("crst", (regs, coils, discretes))
        p.poll_io()
        v = _published(pub)
        self.assertEqual(v["alarm"], "1")
        self.assertEqual(v["alarm_count"], "1")
        self.assertIn("E01", v["alarm_text"])
        self.assertEqual(v["plant_state"], ca.PLANT_ALARM)


class TestOperatingState(unittest.TestCase):
    def test_crst_warning_uses_the_firmware_status_table(self):
        # The two firmware generations give different meanings to codes 2/9.
        for version, status, expected in (
            ("2.02.00.51", 3, ca.PLANT_RUN), ("2.02.00.51", 2, ca.PLANT_STOP),
            ("2.02.00.51", 9, ca.PLANT_ALARM), ("2.02.00.52", 2, ca.PLANT_ALARM),
            ("2.02.00.52", 9, ca.PLANT_RUN), ("2.02.00.52", 8, ca.PLANT_STOP),
        ):
            with self.subTest(version=version, status=status):
                regs, coils, di = crst_bank()
                regs["i", ca.IR_UNIT_STATUS] = status
                regs["i", ca.IR_ALARM_PACKS[2]] = 1  # E32: supply filter
                coils[ca.COIL_BMS_OFF_ON] = di[ca.DI_KEYBOARD + 1] = 0
                p, pub, _ = _poller("crst", (regs, coils, di), app_version=version)
                p.poll_io()
                values = _published(pub)
                self.assertEqual(values["alarm_text"], "E32")
                self.assertEqual(values["plant_state"], ca.PLANT_ALARM)
                self.assertEqual(values["operating_state"], expected)

    def test_uaria_critical_input_and_alarm_stop_override_filter(self):
        for status, critical, expected in ((1, False, ca.PLANT_RUN), (4, False, ca.PLANT_STOP),
                                           (2, False, ca.PLANT_ALARM), (1, True, ca.PLANT_ALARM)):
            with self.subTest(status=status, critical=critical):
                regs, coils, di = uaria_bank()
                regs["i", ca.IR_UARIA_STATUS] = status
                coils[ca.COIL_UARIA_NET_ON_OFF] = 0
                di[118] = 1  # A18: supply filter
                di[ca.DI_UARIA_CRIT] = critical
                p, pub, _ = _poller("uaria", (regs, coils, di))
                p.poll_io()
                values = _published(pub)
                self.assertEqual(values["alarm_text"], "A18")
                self.assertEqual(values["plant_state"], ca.PLANT_ALARM)
                self.assertEqual(values["operating_state"], expected)


class TestUnfittedProbeRule(unittest.TestCase):
    """The rule itself, at the seam where it is easy to get quietly wrong."""

    def test_only_optional_probes_are_ever_judged(self):
        # A zero supply-air or return-water reading is a REAL zero: the PLC
        # alarms those probes' absence (E04/E05), so nothing may suppress them.
        for probe in ("sat", "rwt"):
            self.assertFalse(ca.probe_is_unfitted(probe, 0))
        for probe in ("oat", "rmt"):
            self.assertTrue(ca.probe_is_unfitted(probe, 0))

    def test_a_missing_raw_word_does_not_count_as_unfitted(self):
        # Failing open matters more than the rule: suppressing a reading because
        # a key went missing would be silent data loss, and the default used to
        # do exactly that.
        self.assertFalse(ca.probe_is_unfitted("oat", None))

    def test_a_zero_supply_reading_survives_the_poll(self):
        regs, coils, discretes = crst_bank()
        regs[("i", 2)] = 0
        p, pub, _ = _poller("crst", (regs, coils, discretes))
        p.poll_io()
        self.assertEqual(_published(pub)["supply_temp"], "0.0")


class TestUariaPoll(unittest.TestCase):
    def setUp(self):
        self.p, self.pub, self.ser = _poller("uaria", uaria_bank(), address=2,
                                             app_version="")
        self.p.poll_io()
        self.values = _published(self.pub)

    def test_float32_temperatures(self):
        self.assertEqual(self.values["supply_temp"], "27.22")
        self.assertEqual(self.values["return_water_temp"], "43.59")

    def test_absent_outdoor_probe_is_not_published_as_zero(self):
        # The uAria half of the rule. It went in with no test of its own: with
        # `oat_raw` dropped from the uAria read the whole suite still passed
        # while a real reading was silently discarded.
        self.assertNotIn("outdoor_temp", self.values)
        self.assertEqual(_errors(self.pub).get("outdoor_temp"), "r")

    def test_a_real_outdoor_reading_is_published(self):
        regs, coils, discretes = uaria_bank()
        regs[("i", 0)], regs[("i", 1)] = ca.float32_to_be_words(-7.4)
        p, pub, _ = _poller("uaria", (regs, coils, discretes), address=2,
                            app_version="")
        p.poll_io()
        self.assertEqual(_published(pub)["outdoor_temp"], "-7.4")

    def test_setpoint_and_fan_step(self):
        self.assertEqual(self.values["setpoint"], "22.0")
        self.assertEqual(self.values["fan_step"], "7")
        self.assertEqual(self.values["season"], "0")  # coil 17 off = нагрев
        regs, coils, discretes = uaria_bank()
        coils[17] = 1
        p, pub, _ = _poller("uaria", (regs, coils, discretes), address=2, app_version="")
        p.poll_io()
        self.assertEqual(_published(pub)["season"], "1")  # coil 17 on = охлаждение

    def test_fan_step_reads_only_the_low_byte_of_hr197(self):
        # HR197 is a USINT (Set/SF_1): the PLC owns the high byte. The window
        # masks it (carel_poll), so the bridge must too — a non-zero high byte
        # published as 263 is a step that does not exist.
        regs, coils, discretes = uaria_bank()
        regs[("h", ca.HR_UARIA_FAN_SP)] = 0x0107
        p, pub, _ = _poller("uaria", (regs, coils, discretes), address=2,
                            app_version="")
        p.poll_io()
        self.assertEqual(_published(pub)["fan_step"], "7")

    def test_running_from_the_network_coil(self):
        self.assertEqual(self.values["unit_on"], "1")
        self.assertEqual(self.values["net_enable"], "1")   # Gs04 coil 13
        self.assertEqual(self.values["plant_state"], ca.PLANT_RUN)

    def test_status_text_comes_from_the_uaria_table(self):
        # The families number statuses differently. Code 3 is «Выключено по
        # сети» on a uAria and «Выключено по сети BMS» in the c.pCOmini v2
        # table — the wrong table shipped a wrong word to the operator until
        # the bench caught it (1.135, 2026-09-03).
        regs, coils, discretes = uaria_bank()
        regs[("i", 26)] = 3
        coils[0] = 0
        p, pub, _ = _poller("uaria", (regs, coils, discretes), address=2, app_version="")
        p.poll_io()
        self.assertEqual(_published(pub)["unit_status_text"], "Выключено по сети")

    def test_crst_only_controls_are_absent(self):
        for name in ("sys_mode", "fan_supply", "fan_exhaust", "room_temp"):
            self.assertNotIn(name, self.values)


class TestWriteback(unittest.TestCase):
    def test_crst_start_writes_ma18_then_settles_then_the_bms_coil(self):
        p, _pub, ser = _poller("crst", crst_bank())
        with mock.patch.object(bridge_carel.time, "sleep") as slept:
            p._writeback("unit_on", "1")
        self.assertEqual(ser.writes, [("coil", 130, True), ("coil", 65, True)])
        # Coil 65 written without the settle is evaluated against the old Ma18
        # and the unit stays off while the command reads as accepted.
        self.assertIn(mock.call(ca.START_MA18_SETTLE_S), slept.call_args_list)

    def test_crst_stop_touches_only_the_bms_coil(self):
        p, _pub, ser = _poller("crst", crst_bank())
        with mock.patch.object(bridge_carel.time, "sleep"):
            p._writeback("unit_on", "0")
        self.assertEqual(ser.writes, [("coil", 65, False)])

    def test_uaria_start_enables_gs04_first_when_it_reads_zero(self):
        regs, coils, discretes = uaria_bank()
        coils[13] = 0
        p, _pub, ser = _poller("uaria", (regs, coils, discretes), address=2)
        with mock.patch.object(bridge_carel.time, "sleep"):
            p._writeback("unit_on", "1")
        self.assertEqual(ser.writes, [("coil", 13, True), ("coil", 0, True)])

    def test_uaria_start_does_not_settle_after_gs04(self):
        # The settle is the c.pCOmini Ma18 latch (contract §4). The uAria plan
        # is Gs04 then coil 0 with no pause — as the window runs it, and as
        # bench 1.135 started the unit on 2026-09-03 (§9).
        regs, coils, discretes = uaria_bank()
        coils[13] = 0
        p, _pub, ser = _poller("uaria", (regs, coils, discretes), address=2)
        with mock.patch.object(bridge_carel.time, "sleep") as slept:
            p._writeback("unit_on", "1")
        self.assertEqual(ser.writes, [("coil", 13, True), ("coil", 0, True)])
        self.assertNotIn(mock.call(ca.START_MA18_SETTLE_S), slept.call_args_list)

    def test_no_writeback_path_ever_touches_the_local_terminal_coil(self):
        # uAria coil 30 is the keypad's own on/off — a BMS master writing it
        # fights the operator standing at the unit.
        regs, coils, discretes = uaria_bank()
        p, _pub, ser = _poller("uaria", (regs, coils, discretes), address=2)
        with mock.patch.object(bridge_carel.time, "sleep"):
            for name, payload in (("unit_on", "1"), ("unit_on", "0"),
                                  ("net_enable", "1"), ("net_enable", "0"),
                                  ("setpoint", "23.5"), ("fan_step", "5")):
                p._writeback(name, payload)
        self.assertEqual([w for w in ser.writes if w[0] == "coil" and w[1] == 30], [])

    def test_uaria_setpoint_is_one_two_word_write(self):
        p, _pub, ser = _poller("uaria", uaria_bank(), address=2)
        p._writeback("setpoint", "23.5")
        # One FC16, not two FC06: the PLC must never see half a float.
        self.assertEqual(ser.writes, [("regs", ca.HR_UARIA_SP,
                                       list(ca.float32_to_be_words(23.5)))])

    def test_crst_setpoint_is_a_single_scaled_register(self):
        p, _pub, ser = _poller("crst", crst_bank())
        p._writeback("setpoint", "23.5")
        self.assertEqual(ser.writes, [("reg", ca.HR_SP_WINTER, 235)])

    def test_setpoint_is_clamped_to_the_family_range(self):
        p, _pub, ser = _poller("uaria", uaria_bank(), address=2)
        p._writeback("setpoint", "500")
        self.assertEqual(ser.writes,
                         [("regs", ca.HR_UARIA_SP,
                           list(ca.float32_to_be_words(ca.UARIA_SP_MAX)))])

    def test_a_retained_on_message_is_ignored(self):
        """A retained /on replayed at broker restart must not re-fire a start.

        Asserting "no register was written" would prove nothing: the callback
        never writes inline, it hands the job to the port's writeback worker.
        The observable difference is whether a job is submitted at all.
        """
        p, _pub, _ser = _poller("crst", crst_bank())
        cb = p._make_writeback_cb("unit_on")
        with mock.patch.object(p, "_wb_submit") as submit:
            cb(None, None, types.SimpleNamespace(retain=True, payload=b"1"))
            self.assertEqual(submit.call_args_list, [])
            cb(None, None, types.SimpleNamespace(retain=False, payload=b"1"))
            self.assertEqual(len(submit.call_args_list), 1)


class TestWritebackAuditTrail(unittest.TestCase):
    """Every accepted write leaves one journal line.

    A Carel write used to be silent: on a line running ~1.5 % frame loss,
    «the fan moved and we do not know why» and «it did not move and we do
    not know why» were equally unresolvable. The trail is not narrower than
    the fan — `unit_on` starts an air handler, a larger unexplained movement
    than a fan step.

    RED FIRST on the unfixed tree: every case FAILED with «AssertionError: no
    logs of level INFO or higher triggered on dev.carel-COM3-1» — four writes
    across both families left nothing in the journal at all (measured on
    bench 1.135, 2026-09-20). Two of these cases were WRITTEN WRONG first and
    the implementation is what corrected them: a refusal is two lines, not
    one (the retry line is wanted), and the payload also reaches the journal
    quoted inside the error a failed conversion raises — so clipping our own
    field alone did not make the line newline-free.
    """

    def _logs(self, p, name, payload, level="INFO"):
        with self.assertLogs(p.log.name, level=level) as caught:
            with mock.patch.object(bridge_carel.time, "sleep"):
                p._writeback(name, payload)
        return caught.output

    def test_an_accepted_write_names_the_control_payload_and_register(self):
        p, _pub, ser = _poller("uaria", uaria_bank(), address=2)
        lines = [ln for ln in self._logs(p, "fan_step", "6") if ":fan_step" in ln
                 or "fan_step" in ln]
        self.assertEqual(len(lines), 1, lines)
        self.assertIn("'6'", lines[0])
        self.assertIn(str(ca.HR_UARIA_FAN_SP), lines[0])
        self.assertEqual(ser.writes, [("reg", ca.HR_UARIA_FAN_SP, 6)])

    def test_a_clamped_write_records_what_was_actually_written(self):
        p, _pub, _ser = _poller("uaria", uaria_bank(), address=2)
        line = self._logs(p, "fan_step", "12")[0]
        self.assertIn("'12'", line)
        self.assertIn(str(ca.UARIA_FAN_STEP_MAX), line)
        self.assertIn("applied", line)

    def test_the_percent_family_is_audited_too(self):
        p, _pub, _ser = _poller("crst", crst_bank())
        line = self._logs(p, "fan_supply", "75")[0]
        self.assertIn("'75'", line)
        self.assertIn(str(ca.HR_FAN_SUPPLY), line)
        # «applied» appears only when the clamp actually moved the value:
        # a percent is written as 75.0, and a string comparison would have
        # reported every unclamped write as clamped.
        self.assertNotIn("applied", line)

    def test_a_clamped_percent_still_reports_what_was_written(self):
        p, _pub, _ser = _poller("crst", crst_bank())
        line = self._logs(p, "fan_supply", "5")[0]
        self.assertIn("applied", line)
        self.assertIn(str(ca.FAN_PCT_MIN), line)

    def test_starting_the_unit_is_audited_with_its_coils(self):
        p, _pub, _ser = _poller("crst", crst_bank())
        line = self._logs(p, "unit_on", "1")[0]
        self.assertIn("unit_on", line)
        self.assertIn(str(ca.COIL_MA18), line)
        self.assertIn(str(ca.COIL_BMS_OFF_ON), line)

    def test_every_carel_write_handler_is_audited(self):
        """Not a sample: each writable control of each family leaves a line.

        The roster comes from the control inventory, so a writable control
        whose write path leaves no audit line FAILS here — including a
        control added to the inventory with no handler at all.

        The assertion matches `requested`, NOT `writeback`. Review finding
        R2, measured: `_writeback`'s own refusal line «carel writeback: no
        handler for %s» carries the word `writeback`, so the wider match was
        satisfied by the REFUSAL of a control that was never implemented —
        a brand-new writable control with no handler and no audit left the
        suite 42/42 green. `requested` appears only in `_wb_audit`'s own
        accepted-write line, so only a real audit can satisfy it.
        """
        for family, address, bank in (("crst", 1, crst_bank()),
                                      ("uaria", 2, uaria_bank())):
            for name in cc.writable_names(family):
                p, _pub, _ser = _poller(family, bank, address=address)
                lines = self._logs(p, name, "1")
                self.assertTrue(
                    any("requested" in ln for ln in lines),
                    "%s/%s wrote to the bus without an audit line: %s"
                    % (family, name, lines),
                )

    def test_a_bus_retry_is_recorded_once(self):
        p, _pub, ser = _poller("uaria", uaria_bank(), address=2)
        calls = {"n": 0}
        real = ser.write_register

        def flaky(addr, reg, value):
            calls["n"] += 1
            if calls["n"] == 1:
                raise OSError("bus collision")
            return real(addr, reg, value)

        ser.write_register = flaky
        lines = self._logs(p, "fan_step", "6", level="WARNING")
        retries = [ln for ln in lines if "retry" in ln]
        self.assertEqual(len(retries), 1, lines)
        self.assertIn("bus collision", retries[0])

    def test_a_refused_write_records_the_payload_it_refused(self):
        p, _pub, ser = _poller("uaria", uaria_bank(), address=2)

        def dead(*_a, **_kw):
            raise OSError("no response")

        ser.write_register = dead
        lines = self._logs(p, "fan_step", "6", level="WARNING")
        # A refusal is TWO lines, and both are wanted: the bus was retried
        # once (base class) and the write still failed.
        self.assertEqual(len([ln for ln in lines if "retry" in ln]), 1, lines)
        refused = [ln for ln in lines if "carel writeback" in ln]
        self.assertEqual(len(refused), 1, lines)
        self.assertIn("'6'", refused[0])
        self.assertIn("no response", refused[0])

    def test_no_payload_can_forge_or_flood_a_journal_line(self):
        """The MQTT payload is attacker-influenced on the LAN, and it reaches
        the journal twice: in our own field, and quoted inside the message a
        failed conversion raises. BOTH are repr'd and clipped, so no line
        this module writes can carry a raw newline or grow unbounded.
        """
        p, _pub, _ser = _poller("crst", crst_bank())
        forge = "80\nSep 20 00:00:00 board sshd[1]: Accepted password for root"
        # Unparseable on purpose: a 5000-digit NUMBER is accepted (it clamps),
        # and it is the REFUSAL path that quotes the payload back.
        flood = "8" * 5000 + "x"

        # Accepted write: the payload is parsed, so only our field carries it.
        line = self._logs(p, "fan_supply", forge)[0]
        self.assertNotIn("\n", line)
        self.assertIn("\\n", line)
        self.assertIn("…", line)

        # Refused write: the ValueError quotes the payload back at us.
        for evil in (forge + "x", flood):
            p, _pub, _ser = _poller("crst", crst_bank())
            for line in self._logs(p, "fan_supply", evil, level="WARNING"):
                self.assertNotIn("\n", line)
                self.assertLess(len(line), 400, line)


class TestAlarmReset(unittest.TestCase):
    """`alarm_reset` is a pushbutton: one press = a pulse on the reset coil.

    The bridge writes 1, and writes 0 again ALARM_RESET_PULSE_S later, the
    way the flasher's window does — but never by sleeping: the writeback
    worker serves the whole line (COM3 carries six devices), so the release
    is armed on a timer that re-submits it through the same queue.
    """

    def press(self, family="crst", payload="1", **cfg):
        bank = uaria_bank() if family == "uaria" else crst_bank()
        p, pub, ser = _poller(family, bank, **cfg)
        keys = _inline_submit(p)
        with mock.patch.object(bridge_carel.time, "sleep") as slept:
            p._writeback("alarm_reset", payload)
        self.assertEqual(slept.call_args_list, [],
                         "the pulse must not be held by sleeping on the worker")
        return p, pub, ser, keys

    def test_crst_press_writes_coil_66_then_the_timer_releases_it(self):
        p, _pub, ser, keys = self.press("crst")
        self.assertEqual(ser.writes, [("coil", ca.COIL_ALARM_RESET, True)])
        timer = p._pulse_timer
        self.assertIsInstance(timer, FakeTimer)
        self.assertTrue(timer.started)
        self.assertTrue(timer.daemon)
        self.assertEqual(timer.interval, ca.ALARM_RESET_PULSE_S)
        timer.fire()
        self.assertEqual(ser.writes, [("coil", 66, True), ("coil", 66, False)])
        self.assertIsNone(p._pulse_timer)

    def test_uaria_pulses_coil_37(self):
        p, _pub, ser, _keys = self.press("uaria", address=2)
        p._pulse_timer.fire()
        self.assertEqual(ser.writes, [("coil", ca.COIL_UARIA_ALARM_RESET, True),
                                      ("coil", 37, False)])

    def test_the_release_goes_back_through_the_queue_under_its_own_key(self):
        """The release is a queued job, not a write from the timer thread.

        Its own key matters: the queue coalesces per (device, control), so a
        release queued under `alarm_reset` would be REPLACED by a press
        arriving before the worker ran it — and the coil would stay latched.
        """
        p, _pub, _ser, keys = self.press("crst")
        self.assertEqual(keys, [])          # the press ran on the worker already
        p._pulse_timer.fire()
        self.assertEqual(len(keys), 1, keys)
        self.assertNotEqual(keys[0], "alarm_reset")

    def test_a_release_payload_writes_nothing(self):
        for payload in ("0", "false", ""):
            with self.subTest(payload=payload):
                p, _pub, ser, _keys = self.press("crst", payload=payload)
                self.assertEqual(ser.writes, [])
                self.assertIsNone(p._pulse_timer)

    def test_true_is_a_press(self):
        _p, _pub, ser, _keys = self.press("crst", payload="true")
        self.assertEqual(ser.writes, [("coil", 66, True)])

    def test_a_second_press_during_the_pulse_is_not_a_second_pulse(self):
        p, _pub, ser, _keys = self.press("crst")
        first = p._pulse_timer
        with self.assertLogs(p.log.name, level="INFO") as caught:
            p._writeback("alarm_reset", "1")
        self.assertIs(p._pulse_timer, first)
        self.assertEqual(ser.writes, [("coil", 66, True)])
        self.assertEqual(len([ln for ln in caught.output if "in progress" in ln]), 1,
                         caught.output)
        first.fire()
        # The pulse is over: the next press is a new pulse.
        p._writeback("alarm_reset", "1")
        self.assertEqual(ser.writes, [("coil", 66, True), ("coil", 66, False),
                                      ("coil", 66, True)])
        self.assertIsNot(p._pulse_timer, first)

    def test_the_press_is_audited(self):
        p, _pub, _ser = _poller("crst", crst_bank())
        _inline_submit(p)
        with self.assertLogs(p.log.name, level="INFO") as caught:
            p._writeback("alarm_reset", "1")
        lines = [ln for ln in caught.output if "requested" in ln]
        self.assertEqual(len(lines), 1, caught.output)
        self.assertIn("alarm_reset", lines[0])
        self.assertIn("coil %d" % ca.COIL_ALARM_RESET, lines[0])

    def test_offline_skips_the_press(self):
        p, pub, ser = _poller("crst", crst_bank())
        p._online = False
        p._writeback("alarm_reset", "1")
        self.assertEqual(ser.writes, [])
        self.assertIsNone(p._pulse_timer)
        self.assertEqual(_errors(pub).get("alarm_reset"), "w")

    def test_a_release_payload_while_offline_raises_no_refusal(self):
        # A "0" asks for nothing, so there is nothing to refuse: the offline
        # skip must not flag `w` on the button for it.
        p, pub, ser = _poller("crst", crst_bank())
        p._online = False
        p._writeback("alarm_reset", "0")
        self.assertEqual(ser.writes, [])
        self.assertNotIn("alarm_reset", _errors(pub))

    def test_the_release_is_written_even_when_the_device_went_offline(self):
        # The coil must not stay latched because the line dropped mid-pulse.
        p, _pub, ser, _keys = self.press("crst")
        p._online = False
        p._pulse_timer.fire()
        self.assertEqual(ser.writes, [("coil", 66, True), ("coil", 66, False)])

    def test_a_failed_release_warns_and_flags_the_control(self):
        p, pub, ser, _keys = self.press("crst")
        timer = p._pulse_timer

        def dead(*_a, **_k):
            raise OSError("no response")

        ser.write_coil = dead
        with self.assertLogs(p.log.name, level="WARNING") as caught:
            with mock.patch.object(bridge_carel.time, "sleep"):
                timer.fire()
        self.assertTrue(any("release" in ln and "66" in ln for ln in caught.output),
                        caught.output)
        self.assertEqual(_errors(pub).get("alarm_reset"), "w")
        self.assertIsNone(p._pulse_timer)   # a later press may try again

    def test_a_failed_press_still_releases(self):
        """A press that timed out on our side may have latched the coil anyway."""
        p, pub, ser = _poller("crst", crst_bank())
        _inline_submit(p)
        real = ser.write_coil

        def dead(*_a, **_k):
            raise OSError("no response")

        ser.write_coil = dead
        with mock.patch.object(bridge_carel.time, "sleep"):
            p._writeback("alarm_reset", "1")
        self.assertEqual(_errors(pub).get("alarm_reset"), "w")
        # Started, not merely built: an armed-but-never-started timer would
        # also hold the in-progress flag forever and swallow every later press.
        self.assertTrue(p._pulse_timer.started)
        ser.write_coil = real
        p._pulse_timer.fire()
        self.assertEqual(ser.writes, [("coil", 66, False)])

    def test_stopping_the_poller_cancels_the_timer_and_releases_now(self):
        p, _pub, ser, keys = self.press("crst")
        timer = p._pulse_timer
        p.stop()
        self.assertTrue(timer.cancelled)
        self.assertEqual(ser.writes, [("coil", 66, True), ("coil", 66, False)])
        self.assertIsNone(p._pulse_timer)

    def test_the_local_terminal_coil_is_never_pulsed(self):
        p, _pub, ser, _keys = self.press("uaria", address=2)
        p._pulse_timer.fire()
        self.assertTrue(ser.writes)
        self.assertEqual([w for w in ser.writes if w[1] == ca.COIL_UARIA_LOCAL], [])

    def test_a_press_publishes_no_value(self):
        # A pushbutton has no state: no echo, and a previous refusal is cleared.
        p, pub, _ser, _keys = self.press("crst")
        p._pulse_timer.fire()
        self.assertNotIn("alarm_reset", _published(pub))
        self.assertEqual(_errors(pub).get("alarm_reset"), "")

    def test_the_poll_neither_publishes_nor_flags_the_button(self):
        for family, bank, addr in (("crst", crst_bank(), 1),
                                   ("uaria", uaria_bank(), 2)):
            with self.subTest(family=family):
                p, pub, _ser = _poller(family, bank, address=addr)
                p.poll_io()
                self.assertTrue(_published(pub))
                self.assertNotIn("alarm_reset", _published(pub))
                self.assertNotIn("alarm_reset", _errors(pub))

    def test_setup_announces_a_writable_pushbutton(self):
        for family, bank, addr in (("crst", crst_bank(), 1),
                                   ("uaria", uaria_bank(), 2)):
            with self.subTest(family=family):
                p, pub, _ser = _poller(family, bank, address=addr)
                p.setup()
                meta = {(c.args[1], c.args[2]): c.args[3]
                        for c in pub.pub_control_meta.call_args_list}
                self.assertEqual(meta[("alarm_reset", "type")], "pushbutton")
                self.assertEqual(meta[("alarm_reset", "readonly")], "0")
                subscribed = [c.args[1] for c in pub.subscribe_writeback.call_args_list]
                self.assertIn("alarm_reset", subscribed)


class TestFamilyResolution(unittest.TestCase):
    def test_family_from_the_yaml_entry(self):
        p, _pub, _ser = _poller("uaria", uaria_bank())
        self.assertEqual(p.family, "uaria")

    def test_family_from_fc17_when_the_entry_is_silent(self):
        regs, coils, discretes = uaria_bank()
        ser = FakeSerial(regs, coils, discretes, fc17=b"junk" * 8 + b"CRSTDm_AHU")
        p = bridge_carel.CarelPoller(
            {"id": "carel-COM3-2", "type": "carel", "port": "/dev/COM3",
             "address": 2}, mock.Mock())
        p.get_port = lambda: ser
        p._identify()
        self.assertEqual(p.family, "uaria")

    def test_a_named_family_is_not_overridden_by_fc17(self):
        regs, coils, discretes = crst_bank()
        ser = FakeSerial(regs, coils, discretes, fc17=b"junk" * 8 + b"CRSTDm_AHU")
        p, _pub, _s = _poller("crst", (regs, coils, discretes))
        p.get_port = lambda: ser
        p._identify()
        self.assertEqual(p.family, "crst")

    def test_no_fast_modbus(self):
        p, _pub, _ser = _poller("crst", crst_bank())
        self.assertEqual(p.fmb_event_ranges(), [])


class TestFailureHandling(unittest.TestCase):
    def test_partial_snapshot_cannot_refresh_or_revive_the_device(self):
        for family, bank, tail in (("crst", crst_bank, ca.DI_PUMP),
                                   ("uaria", uaria_bank, 101)):
            with self.subTest(family=family), mock.patch.object(
                    bridge_carel.DeviceLiveCache, "set_online") as cache:
                p, pub, ser = _poller(family, bank(), poll_s=0)
                p.poll_io()
                good = ser.read_discrete_inputs

                def fail_last(addr, start, count):
                    if start == tail:
                        raise IOError("timeout on last read")
                    return good(addr, start, count)

                ser.read_discrete_inputs = fail_last
                pub.pub_control.reset_mock()
                cache.reset_mock()
                for n in range(1, 5):
                    p.poll_io()
                    self.assertEqual(p._fail_count, n)
                    self.assertEqual(p.in_backoff(), n >= 3)
                    self.assertEqual(p._online, n < 3)
                    self.assertFalse(any(c.args[1] for c in cache.call_args_list))
                pub.pub_control.assert_not_called()
                ser.read_discrete_inputs = good
                p.poll_io()
                self.assertFalse(p.in_backoff())
                self.assertEqual(p._fail_count, 0)
                self.assertIn("operating_state", _published(pub))
                self.assertEqual([c.args[1] for c in pub.device_online.call_args_list],
                                 [True, False, True])

    def test_legacy_alarm_fallback_is_one_success_and_scan_hold_is_neutral(self):
        p, pub, ser = _poller("crst", crst_bank(), poll_s=0, offline_after_fails=1)
        good = ser.read_input_registers

        def legacy(addr, start, count):
            if start == 301 and count == 17:
                raise IOError("unsupported block")
            return good(addr, start, count)

        ser.read_input_registers = legacy
        p.poll_io()
        self.assertIn("alarm", _published(pub))
        with mock.patch.object(ser, "read_discrete_inputs", side_effect=bridge_carel.ScanHold):
            with self.assertRaises(bridge_carel.ScanHold):
                p.poll_io()
        self.assertEqual(p._fail_count, 0)
        self.assertEqual(p._classic_ok_count, 1)
        pub.device_online.assert_called_once_with(p.device_id, True)

    def test_short_alarm_read_is_not_a_clean_uaria_snapshot(self):
        p, pub, ser = _poller("uaria", uaria_bank(), offline_after_fails=1)
        good = ser.read_discrete_inputs
        ser.read_discrete_inputs = lambda a, s, n: good(a, s, n - (s == 101))
        p.poll_io()
        pub.pub_control.assert_not_called()
        pub.device_online.assert_called_once_with(p.device_id, False)

    def test_nonfinite_uaria_float_marks_only_that_sensor_until_recovery(self):
        for word in (0x7fc0, 0x7f80, 0xff80):
            with self.subTest(word=word):
                p, pub, ser = _poller("uaria", uaria_bank(), poll_s=0)
                ser.regs["i", 2], ser.regs["i", 3] = word, 0
                p.poll_io()
                self.assertNotIn("supply_temp", _published(pub))
                self.assertEqual(_errors(pub)["supply_temp"], "r")
                self.assertIn("return_water_temp", _published(pub))
                self.assertTrue(p._online)
                ser.regs["i", 2] = 0
                p.poll_io()
                self.assertEqual(float(_published(pub)["supply_temp"]), 0)
                self.assertEqual(_errors(pub)["supply_temp"], "")

    def test_a_read_failure_publishes_nothing(self):
        p, pub, ser = _poller("crst", crst_bank())

        def boom(*_a, **_k):
            raise IOError("no answer")

        ser.read_input_registers = boom
        p.poll_io()
        self.assertEqual(pub.pub_control.call_args_list, [])


if __name__ == "__main__":
    unittest.main()
