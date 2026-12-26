"""MR AI protocol selection, publication and command boundaries on a fake bus."""
import itertools
import unittest
from unittest import mock

from test_fmb_event_parsers import CAP, FakePort, Recorder, ai_words, mr, st
from test_mr02m_ai_register_truth import FakeModule
from test_mr_ai_apply_boundary import Module
from bridge_device import PortCycleScheduler
from bridge_serial import FMB_EVT_INPUT, ScanHold


STATUS = (4, 569, 5)
HOLDING_STATUS = (3, 569, 4)
APP = (4, 320, 4)
FAULTS = (4, 107, 2)
EARLY = (1, 0, 13, 10)
TRANSITION = (1, 0, 13, 11)
PUBLISHED = (1, 0, 13, 12)


def measurement(version, words, *, status=None):
    if status is None:
        status = st(ready=CAP | 1 if version == PUBLISHED else 0)
    return FakePort([status, status], [words], version=version)


class ProtocolCase(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.object(mr.time, "sleep"),
                      mock.patch.object(mr.DeviceLiveCache, "flush_file"),
                      mock.patch.object(mr.DeviceLiveCache, "set_online"),
                      mock.patch.object(mr.DeviceLiveCache, "_sensor_types", {}),
                      mock.patch.object(mr.DeviceLiveCache, "_sensor_type_confirmations", {})):
            patch.start()
            self.addCleanup(patch.stop)

    def poller(self, port, channels=1):
        p = mr.MR02mPoller({"id": "mr-protocol", "address": 6, "module_type": 6}, Recorder())
        p._mod_type = 6
        p._ai = p._fmb_ai = channels
        p.get_port = mock.Mock(return_value=port)
        p._persist_ai_sensor_types = mock.Mock()
        return p


class TestProtocolSelection(ProtocolCase):
    def test_wire_sequence_on_both_sides_of_each_boundary(self):
        fc03 = [STATUS, APP, (3, 400, 7), STATUS]
        guarded = [FAULTS, (4, 400, 7), FAULTS, STATUS]
        for version, status, calls in (
                ((1, 0, 9, 1), [0] * 5, fc03),
                ((1, 0, 12, 27), IOError("Modbus exception 2 on FC04"), fc03),
                ((1, 0, 12, 28), st(ready=0), fc03),
                (EARLY, st(ready=0), fc03),
                (TRANSITION, st(ready=0), [STATUS, APP] + guarded),
                (PUBLISHED, st(), [STATUS] + guarded)):
            with self.subTest(version=version):
                wire = measurement(version, ai_words(35, 1200), status=status)
                p = self.poller(wire)
                p._poll_ai_ao()
                self.assertEqual(wire.calls, calls)
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                self.assertEqual(p.pub.errors, [("ai_1", "")])
                self.assertEqual(p._fail_count, 0)

    def test_ambiguous_status_or_app_never_reaches_a_sample(self):
        for version, status in (
                ((1, 0, 9, 0), [0] * 5), ((1, 0, 12, 28), [0] * 5),
                (EARLY, IOError("Modbus exception 2 on FC03")),
                (EARLY, st(ready=0)[:-1]), (EARLY, st(ready=False)),
                (EARLY, st(ready=1)), (EARLY, st(ready=CAP | 2)),
                (EARLY, st(ready=0, flags=5)), (EARLY, st(ready=0, completed=4)),
                (EARLY[:-1], st(ready=0)), ((1, 0, 13, True), st(ready=0)),
                ((1, 0, 12, 0x8000), st(ready=0)), (PUBLISHED, st(ready=0))):
            with self.subTest(version=version, status=status):
                wire = measurement(version, ai_words(35, 1200), status=status)
                p = self.poller(wire)
                p._poll_ai_ao()
                self.assertIn(wire.calls, ([STATUS], [STATUS, APP]))
                self.assertIsNone(p._ai_published_capability)
                self.assertEqual(p.pub.values, [])
                self.assertEqual(p.pub.errors, [("ai_1", "r")])

    def test_no_downgrade_on_misreported_version_or_broken_probe_until_reboot(self):
        for version in (TRANSITION, PUBLISHED):
            with self.subTest(version=version):
                p = self.poller(measurement(version, ai_words(35, 1200)))
                p._poll_ai_ao()
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                for status in (TimeoutError(), IOError("Modbus exception 2 on FC04"),
                               [0] * 4, st(ready=0)):
                    wire = measurement(EARLY, ai_words(35, 2200), status=status)
                    p.get_port.return_value = wire
                    p._poll_ai_ao()
                    self.assertIn(wire.calls, ([STATUS], [STATUS, APP]))
                    self.assertEqual(p.pub.errors[-1], ("ai_1", "r"))
                    self.assertIs(p._ai_published_capability, version == PUBLISHED)
                    p.fmb_empty_observed(query_started_at=1e10, context=0)
                    p.fmb_dispatch(FMB_EVT_INPUT, 403, 2200)
                    self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                p.fmb_firmware_invalidate()
                wire = measurement(EARLY, ai_words(35, 2200))
                p.get_port.return_value = wire
                p._poll_ai_ao()
                self.assertIn((3, 400, 7), wire.calls)
                self.assertEqual(p.pub.values[-1], ("ai_1", "22.0"))

    def test_scan_hold_stops_at_the_interrupted_probe_without_a_fault(self):
        for status, version, calls in (
                ([ScanHold()], EARLY, [STATUS]),
                ([st(ready=0)], ScanHold(), [STATUS, APP]),
                ([st(ready=0), ScanHold()], EARLY, [STATUS, APP, (3, 400, 7), STATUS]),
                ([st(), ScanHold()], PUBLISHED, [STATUS, FAULTS, (4, 400, 7), FAULTS, STATUS])):
            with self.subTest(calls=calls):
                wire = FakePort(status, [ai_words(35, 900)], version=version)
                p = self.poller(wire)
                with self.assertRaises(ScanHold):
                    p._poll_ai_ao()
                self.assertEqual(wire.calls, calls)
                self.assertEqual(p._fail_count, 0)
                self.assertEqual((p.pub.values, p.pub.errors, p.pub.units), ([], [], []))

    def test_probe_failures_count_once_each_and_reach_offline(self):
        # PollLock can raise a PortError (RuntimeError) before the UART opens.
        for status, version, calls in (
                (TimeoutError("status"), EARLY, [STATUS]),
                (RuntimeError("coordinator unavailable"), EARLY, [STATUS]),
                (st(ready=0), TimeoutError("version"), [STATUS, APP])):
            with self.subTest(status=status, calls=calls):
                wire = FakePort([status] * 4, version=version)
                p = self.poller(wire)
                for count in range(1, 5):
                    level = "DEBUG" if count >= 3 else "WARNING"
                    with self.assertLogs(p.log, level="DEBUG") as logs:
                        p._poll_ai_ao()
                    self.assertEqual(logs.records[-1].levelname, level)
                    self.assertEqual(p._fail_count, count)
                    self.assertEqual(wire.calls, calls * count)
                self.assertIs(p._online, False)
                self.assertEqual(p.pub.errors, [("ai_1", "r")] * 4)
                self.assertEqual(p.pub.values, [])

    def test_coordinator_failure_on_either_fault_read_invalidates_the_sample(self):
        error = RuntimeError("coordinator unavailable")
        for faults, calls in (((error,), [STATUS, FAULTS]),
                              (((0, 0), error), [STATUS, FAULTS, (4, 400, 7), FAULTS])):
            with self.subTest(calls=calls):
                wire = FakePort([st(), st()], [ai_words(35, 1200)], faults=faults)
                p = self.poller(wire)
                p._poll_ai_ao()
                self.assertEqual(wire.calls, calls)
                self.assertEqual(p._fail_count, 1)
                self.assertEqual(p.pub.errors, [("ai_1", "r")])
                self.assertEqual(p.pub.values, [])

    def test_legacy_chunk_retries_are_local_and_only_complete_samples_publish(self):
        wire = measurement(EARLY, ai_words(35, 1200))
        wire.max_read_regs = 7
        wire.read_holding_registers = mock.Mock(side_effect=[
            TimeoutError(), TimeoutError(), TimeoutError(),
            ai_words(35, 250)[:-1], ai_words(35, 260),
        ])
        p = self.poller(wire, channels=2)
        p._poll_ai_ao()
        self.assertEqual(wire.read_holding_registers.call_args_list,
                         [mock.call(6, 400, 7)] * 3 + [mock.call(6, 407, 7)] * 2)
        self.assertEqual(p.pub.errors, [("ai_1", "r"), ("ai_2", "")])
        self.assertEqual(p.pub.values, [("ai_2", "2.6")])

    def test_legacy_data_loses_validity_if_apply_changes_during_read(self):
        wire = FakePort([st(5, 0), st(6, 0)], [ai_words(35, 1200)], version=EARLY)
        p = self.poller(wire)
        p._poll_ai_ao()
        self.assertEqual(wire.calls, [STATUS, APP, (3, 400, 7), STATUS])
        self.assertEqual(p.pub.values, [])
        self.assertEqual(p.pub.errors, [("ai_1", "r")])

    def test_scale_change_republishes_an_equal_number_only_when_fresh(self):
        for version in (TRANSITION, PUBLISHED):
            with self.subTest(version=version):
                p = self.poller(measurement(version, ai_words(35, 1200)))
                p.pub.pub_control = mock.Mock(wraps=p.pub.pub_control)
                p._poll_ai_ao()
                if version == TRANSITION:
                    p.get_port.return_value = measurement(version, ai_words(39, 1100, 0, 2000))
                    p._poll_ai_ao()
                else:
                    p.get_port.return_value = measurement(version, ai_words(39, 0, 0, 2000),
                                                          status=st(ready=CAP))
                    p._poll_ai_ao()
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V")])
                p.get_port.return_value = measurement(version, ai_words(39, 1200, 0, 2000))
                p._poll_ai_ao()
                self.assertEqual(p.pub.units, [("ai_1", "V"), ("ai_1", "mA")])
                self.assertEqual(p.pub.values, [("ai_1", "12.0")] * 2)
                p.pub.pub_control.assert_called_with(p.device_id, "ai_1", "12.0", force=True)

    def test_startup_recheck_cannot_erase_a_scale_change_on_transition_app(self):
        p = self.poller(measurement(TRANSITION, ai_words(35, 1200)))
        p._poll_ai_ao()
        p._ai_unconfirmed.add(1)
        p._ai_startup_observe.add(1)

        class StartupPort(Module):
            def read_input_registers(self, addr, reg, count, **options):
                if (reg, count) == (320, 4):
                    return TRANSITION
                if (reg, count) == (107, 2):
                    return [0, 0]
                if (reg, count) == (400, 7):
                    return [self.registers[k] for k in range(400, 407)]
                return super().read_input_registers(addr, reg, count, **options)

        port = StartupPort()
        port.registers.update(enumerate(ai_words(35, 1200, 0, 3200), 400))
        p.get_port.return_value = port
        p._poll_ai_ao()
        self.assertNotIn(1, p._ai_unconfirmed)
        p._poll_ai_ao()
        self.assertEqual(p.pub.values, [("ai_1", "12.0")])
        self.assertEqual(p.pub.units, [("ai_1", "V")])
        port.registers[403] = 1400
        p._poll_ai_ao()
        self.assertEqual(p.pub.values[-1], ("ai_1", "1400"))
        self.assertEqual(p.pub.units[-1], ("ai_1", "raw"))

    def test_old_poll_cannot_authorize_immediate_readback_on_replaced_app(self):
        for version in (TRANSITION, PUBLISHED, (1, 0, 13), TimeoutError("version")):
            with self.subTest(version=version):
                port = FakeModule({1: 35})
                port.set_value(1, 1200)
                port.read_holding_registers = port.read_holding
                port.write_register = mock.Mock(wraps=port.write)
                p = self.poller(port)
                p._poll_ai_ao()
                read = port.read_input_registers

                def changed_app(addr, reg, count, **options):
                    if (reg, count) == (320, 4):
                        return FakePort._result(version)
                    return read(addr, reg, count, **options)

                port.read_input_registers = mock.Mock(side_effect=changed_app)
                p._writeback_ai_type(1, 39)
                port.write_register.assert_not_called()
                port.read_input_registers.assert_any_call(6, 320, 4, deadline=mock.ANY)
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V")])
                p._persist_ai_sensor_types.assert_not_called()


class HoldingStatusPort(FakePort):
    """I573 is outside this map. The application still exposes H569..572."""
    def __init__(self, version, statuses, *, after=None):
        absent = IOError("Modbus exception 2 on FC04")
        super().__init__([absent, absent if after is None else after],
                         [ai_words(35, 1200)], version=version)
        self.holding = iter(statuses)

    def read_holding_registers(self, addr, start, count, **options):
        if (start, count) == (569, 4):
            self.calls.append(HOLDING_STATUS)
            return self._result(next(self.holding))
        return super().read_holding_registers(addr, start, count, **options)


class TestHoldingStatus(ProtocolCase):
    def test_two_equal_ready_reads_on_each_side_of_the_data(self):
        for version in ((1, 0, 12, 28), EARLY, TRANSITION):
            with self.subTest(version=version):
                wire = HoldingStatusPort(version, [st()[:4]] * 4)
                p = self.poller(wire)
                p._poll_ai_ao()
                data = [FAULTS, (4, 400, 7), FAULTS] if version == TRANSITION else [(3, 400, 7)]
                self.assertEqual(wire.calls, [STATUS, APP] + [HOLDING_STATUS] * 2
                                 + data + [HOLDING_STATUS] * 2 + [STATUS])
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                self.assertEqual(p.pub.errors, [("ai_1", "")])
                self.assertEqual(p._fail_count, 0)

    def test_bad_or_missing_apply_status_never_authorizes_a_sample(self):
        good, changed = st()[:4], st(6)[:4]
        for statuses in ([IOError("Modbus exception 2 on FC03")], [TimeoutError()],
                         [[0] * 4] * 2, [good[:-1]], [st(flags=5)[:4]] * 2,
                         [st(completed=4)[:4]] * 2, [good, changed]):
            with self.subTest(statuses=statuses):
                wire = HoldingStatusPort(EARLY, statuses)
                p = self.poller(wire)
                p._poll_ai_ao()
                self.assertEqual(wire.calls, [STATUS, APP] + [HOLDING_STATUS] * len(statuses))
                self.assertIsNone(p._ai_published_capability)
                self.assertEqual(p.pub.values, [])
                self.assertEqual(p.pub.errors, [("ai_1", "r")])

    def test_neither_generation_drift_nor_a_changed_input_map_can_publish(self):
        good, changed = st()[:4], st(6)[:4]
        for final, after in (([good, changed], None), ([changed, changed], None),
                             ([good, TimeoutError()], None), ([good, good], st()),
                             ([good, good], st(ready=0)), ([good, good], [0] * 5),
                             ([good, good], TimeoutError())):
            with self.subTest(final=final, after=after):
                wire = HoldingStatusPort(TRANSITION, [good, good] + final, after=after)
                p = self.poller(wire)
                p._poll_ai_ao()
                self.assertIn((4, 400, 7), wire.calls)
                self.assertEqual(wire.calls.count(HOLDING_STATUS), 4)
                self.assertEqual(p.pub.values, [])
                self.assertEqual(p.pub.errors, [("ai_1", "r")])

    def test_scan_hold_at_each_holding_probe_stops_without_retry(self):
        trace = [STATUS, APP, HOLDING_STATUS, HOLDING_STATUS, (3, 400, 7),
                 HOLDING_STATUS, HOLDING_STATUS, STATUS]
        for index, stopped in enumerate((2, 3, 5, 6)):
            with self.subTest(probe=index):
                wire = HoldingStatusPort(EARLY, [st()[:4]] * index + [ScanHold()])
                p = self.poller(wire)
                with self.assertRaises(ScanHold):
                    p._poll_ai_ao()
                self.assertEqual(wire.calls, trace[:stopped + 1])
                self.assertEqual(p._fail_count, 0)
                self.assertEqual((p.pub.values, p.pub.errors), ([], []))


class RingPort(Module):
    """Apply immediately and record the absolute deadline of each transaction."""
    def __init__(self, generation, proof):
        super().__init__()
        self.accepted = self.completed = generation
        self.proof = proof
        self.calls = []

    def read_input_registers(self, addr, reg, count, *, deadline):
        self.calls.append((4, reg, count, deadline))
        if (reg, count) == (569, 5):
            return FakePort._result(self.proof)
        return super().read_input_registers(addr, reg, count, deadline=deadline)

    def read_holding_registers(self, addr, reg, count, *, deadline):
        self.calls.append((3, reg, count, deadline))
        return super().read_holding_registers(addr, reg, count, deadline=deadline)

    def write_register(self, addr, reg, code, *, deadline):
        self.calls.append((6, reg, code, deadline))
        super().write_register(addr, reg, code, deadline=deadline)
        if self.accepted == 65535:
            self.accepted = 1
        self.finish()


class TestGenerationWrap(ProtocolCase):
    def test_unproven_wrap_refused_before_first_leg(self):
        for generation, code in ((65534, 37), (65533, 41)):
            for proof in (st(generation, 0), st(generation, CAP | 0x1000),
                          st(generation, CAP | 0x40), st(generation - 1),
                          st(generation, flags=5), st(generation)[:-1],
                          IOError("Modbus exception 2 on FC04"), TimeoutError("status")):
                with self.subTest(generation=generation, proof=proof):
                    port = RingPort(generation, proof)
                    p = self.poller(port, channels=6)
                    p._writeback_ai_type(1, code)
                    self.assertEqual(port.writes, [])
                    self.assertEqual(port.calls[-1][:3], STATUS)
                    self.assertIn(("ai_1", "w"), p.pub.errors)
                    p._persist_ai_sensor_types.assert_not_called()

    def test_one_deadline_through_wrap_and_no_replay_on_lost_ack(self):
        for generation, code in ((65534, 37), (65533, 41)):
            for lost in (False, True):
                with self.subTest(generation=generation, lost=lost):
                    port = RingPort(generation, st(generation, CAP))
                    port.lost_ack = lost
                    p = self.poller(port, channels=6)
                    clock = itertools.count(100.0, 0.001)
                    with mock.patch.object(mr.time, "monotonic", side_effect=clock):
                        p._writeback_ai_type(1, code)
                    trace = [item[:3] for item in port.calls]
                    self.assertEqual({item[3] for item in port.calls}, {112.0})
                    self.assertEqual(trace.count(STATUS), 1)
                    self.assertLess(trace.index(STATUS), trace.index((6, 400, code)))
                    expected = [(400, code)] if code == 37 or lost else [(400, 41), (407, 41)]
                    self.assertEqual(port.writes, expected)
                    self.assertEqual(p.pub.values, [])
                    if lost:
                        p._persist_ai_sensor_types.assert_not_called()
                        self.assertIn(("ai_1", "w"), p.pub.errors)
                        p.get_port.return_value = FakePort([TimeoutError("status")])
                        p._poll_ai_ao()
                        self.assertEqual(dict(p.pub.errors)["ai_1"], "w")
                        self.assertEqual(dict(p.pub.errors)["ai_6"], "r")
                    else:
                        self.assertEqual(port.completed, 1)
                        targets = {1: 37} if code == 37 else {1: 41, 2: 41}
                        p._persist_ai_sensor_types.assert_called_once_with(targets)

    def test_expiry_during_wrap_probe_stops_before_fc06(self):
        port = RingPort(65534, st(65534))
        p = self.poller(port, channels=6)
        read = port.read_input_registers
        with mock.patch.object(mr.time, "monotonic", return_value=100.0) as clock:
            def hold_reply(addr, reg, count, *, deadline):
                result = read(addr, reg, count, deadline=deadline)
                if reg == 569:
                    clock.return_value = deadline
                return result
            port.read_input_registers = hold_reply
            p._writeback_ai_type(1, 37)
        self.assertEqual(port.calls[-1], (*STATUS, 112.0))
        self.assertEqual(port.writes, [])
        p._persist_ai_sensor_types.assert_not_called()

    def test_startup_can_resume_after_hold_before_first_transmission(self):
        for phase in ("proof", "write"):
            with self.subTest(phase=phase):
                port = RingPort(65534, st(65534))
                p = self.poller(port, channels=6)
                p._channels = {"ai": [{"ch": 1, "sensor_type": 37}]}
                if phase == "proof":
                    guard = mock.patch.object(port, "proof", ScanHold())
                else:
                    guard = mock.patch.object(port, "write_register", side_effect=ScanHold())
                with guard, self.assertRaises(ScanHold):
                    p._apply_configured_ai_sensor_types()
                self.assertEqual(port.writes, [])
                self.assertEqual(p.pub.errors, [])
                p._apply_configured_ai_sensor_types()
                self.assertEqual(port.writes, [(400, 37)])
                self.assertNotIn(1, p._ai_unconfirmed)

    def test_startup_never_replays_a_partially_sent_pair_after_hold(self):
        port = RingPort(65533, st(65533))
        p = self.poller(port, channels=6)
        p._channels = {"ai": [{"ch": 1, "sensor_type": 41}]}
        write = port.write_register

        def pause_second_leg(addr, reg, code, *, deadline):
            if reg == 407:
                raise ScanHold()
            write(addr, reg, code, deadline=deadline)

        with mock.patch.object(port, "write_register", side_effect=pause_second_leg):
            p._apply_configured_ai_sensor_types()
        p._apply_configured_ai_sensor_types()
        self.assertEqual(port.writes, [(400, 41)])
        self.assertEqual(p._ai_unconfirmed, {1, 2})
        self.assertEqual(dict(p.pub.errors), {"ai_1": "w", "ai_2": "w"})
        self.assertEqual(p.pub.values, [])


class LateModule(Module):
    """Miss discovery once, then interrupt a selected startup transaction."""
    def __init__(self, interrupt, *, lost_ack=False):
        super().__init__()
        self.registers[403] = 1250
        self.discoveries = 0
        self.interrupt = interrupt
        self.lost_ack = lost_ack

    def read_input_registers(self, addr, reg, count, **options):
        if (reg, count) == (0, 1):
            self.discoveries += 1
            if self.discoveries == 1:
                raise TimeoutError("module starting")
            return [6]
        return super().read_input_registers(addr, reg, count, **options)

    def write_register(self, addr, reg, code, **options):
        if reg == self.interrupt:
            self.interrupt = None
            raise ScanHold()
        super().write_register(addr, reg, code, **options)
        self.finish()


class TestLateInitialization(ProtocolCase):
    def late_setup(self, port, code):
        pub = Recorder()
        pub.control_names = mock.Mock(return_value=["ai_1", "ai_2"])
        pub.clear_control_errors = mock.Mock()
        pub.subscribe_writeback = mock.Mock()
        p = mr.MR02mPoller({"id": "late-mr", "address": 6, "module_type": 6,
                            "channels": {"ai": [{"ch": 1, "sensor_type": code}]}}, pub)
        p.get_port = mock.Mock(return_value=port)
        p._wb_submit = mock.Mock()
        p.setup()
        self.assertIsNone(p._mod_type)
        self.assertEqual(port.discoveries, 1)
        scheduler = PortCycleScheduler("fixture", 115200, [p])
        return p, scheduler

    @mock.patch.object(mr.time, "monotonic", return_value=1.0)
    def test_scan_hold_during_late_init_keeps_poll_and_commands_closed_until_retry(self, clock):
        port = LateModule(400)
        p, scheduler = self.late_setup(port, 37)
        with self.assertRaises(ScanHold):
            scheduler._classic_slice(0.1, True)
        self.assertEqual(port.discoveries, 2)
        self.assertEqual(port.writes, [])
        callbacks = {c.args[1]: c.args[2] for c in p.pub.subscribe_writeback.call_args_list}
        callbacks["ai_type_1"](None, None, mock.Mock(payload=b"38", retain=False))
        # The scheduler runs fast IO before the next slow discovery attempt.
        clock.return_value = 2.0
        scheduler._classic_slice(0.1, True)
        self.assertEqual((port.writes, [v for n, v in p.pub.values if n == "ai_1"]),
                         ([(400, 37)], []))
        p._wb_submit.assert_not_called()
        self.assertEqual(port.discoveries, 3)
        self.assertNotIn(1, p._ai_unconfirmed)
        self.assertEqual(p.pub.subscribe_writeback.call_count, len(callbacks))
        clock.return_value = 3.0
        scheduler._classic_slice(0.1, True)
        self.assertEqual(port.writes, [(400, 37)])
        self.assertEqual([v for n, v in p.pub.values if n == "ai_1"], ["1.25"])
        self.assertEqual(p._ai_types[1], 37)

    @mock.patch.object(mr.time, "monotonic", return_value=1.0)
    def test_late_init_never_replays_a_partial_or_unacknowledged_pair(self, clock):
        for lost_ack in (False, True):
            with self.subTest(lost_ack=lost_ack):
                clock.return_value = 1.0
                port = LateModule(407, lost_ack=lost_ack)
                p, scheduler = self.late_setup(port, 41)
                scheduler._classic_slice(0.1, True)
                self.assertEqual(port.writes, [(400, 41)])
                port.finish()
                for now in (2.0, 3.0):
                    clock.return_value = now
                    scheduler._classic_slice(0.1, True)
                self.assertEqual(port.discoveries, 2)
                self.assertEqual(port.writes, [(400, 41)])
                self.assertEqual(p._ai_unconfirmed, {1, 2})
                for name in ("ai_1", "ai_2"):
                    self.assertEqual(dict(p.pub.errors)[name], "w")
                    self.assertNotIn(name, dict(p.pub.values))


class CommandStatusPort(Module):
    """A command targets a board reporting missing H569 or a changing map."""
    def __init__(self, version, responses):
        super().__init__()
        self.registers[400] = 35
        self.version = version
        self.responses = list(responses)
        self.trace = []

    def read_holding_registers(self, addr, reg, count, **options):
        if (reg, count) == (569, 4):
            self.trace.append((HOLDING_STATUS, options.get("deadline")))
            response = self.responses.pop(0) if len(self.responses) > 1 else self.responses[0]
            return FakePort._result(response)
        return super().read_holding_registers(addr, reg, count, **options)

    def read_input_registers(self, addr, reg, count, **options):
        if (reg, count) == (320, 4):
            self.trace.append((APP, options.get("deadline")))
            return FakePort._result(self.version)
        return super().read_input_registers(addr, reg, count, **options)

    def write_register(self, addr, reg, code, **options):
        self.trace.append(((6, reg, code), options.get("deadline")))
        super().write_register(addr, reg, code, **options)


class TestCommandStatus(ProtocolCase):
    old = (1, 0, 12, 27)

    def issue(self, port, startup, previous=None):
        p = self.poller(port)
        if previous:
            status = [0] * 5 if previous == self.old else None
            p.get_port.return_value = measurement(previous, ai_words(35, 1200), status=status)
            p._poll_ai_ao()
            self.assertEqual(p.pub.values, [("ai_1", "12.0")])
            p.pub.values.clear()
            p.get_port.return_value = port
        if startup:
            p._channels = {"ai": [{"ch": 1, "sensor_type": 39}]}
            p._apply_configured_ai_sensor_types()
        else:
            p._writeback_ai_type(1, 39)
        self.assertEqual(p.pub.values, [])
        self.assertIn(("ai_1", "w"), p.pub.errors)
        p._persist_ai_sensor_types.assert_not_called()

    def test_missing_status_cannot_downgrade_a_modern_or_previously_identified_module(self):
        for startup in (False, True):
            for response in ([0] * 4, IOError("Modbus exception 2 on FC03")):
                cases = [(None, app) for app in ((1, 0, 9, 0), (1, 0, 12, 28), EARLY,
                                                 TRANSITION, PUBLISHED, EARLY[:-1], TimeoutError())]
                for app in (EARLY, TRANSITION, PUBLISHED):
                    cases.extend(((app, app), (app, self.old)))
                for previous, version in cases:
                    with self.subTest(startup=startup, response=response, previous=previous, version=version):
                        port = CommandStatusPort(version, [response])
                        self.issue(port, startup, previous)
                        self.assertEqual(port.writes, [])

    def test_only_stable_absence_on_verified_old_app_allows_one_unconfirmed_write(self):
        for startup in (False, True):
            for response in ([0] * 4, IOError("Modbus exception 2 on FC03")):
                for previous in (None, self.old):
                    with self.subTest(startup=startup, response=response, previous=previous):
                        port = CommandStatusPort(self.old, [response])
                        self.issue(port, startup, previous)
                        self.assertEqual(port.writes, [(400, 39)])
                        self.assertEqual([item for item, _ in port.trace],
                                         [HOLDING_STATUS] * 2 + [APP] + [HOLDING_STATUS] * 2 + [(6, 400, 39)])
                        deadlines = {deadline for _, deadline in port.trace}
                        self.assertNotIn(None, deadlines)
                        self.assertEqual(len(deadlines), 1)

    def test_changed_status_during_legacy_admission_refuses_both_writers(self):
        zeros, absent, ready = [0] * 4, IOError("Modbus exception 2 on FC03"), st()[:4]
        for startup in (False, True):
            for responses in ((zeros, absent), (absent, zeros), (ready, absent),
                              (zeros, zeros, absent), (absent, absent, ready)):
                with self.subTest(startup=startup, responses=responses):
                    port = CommandStatusPort(self.old, responses)
                    self.issue(port, startup)
                    self.assertEqual(port.writes, [])


class TestReenable(ProtocolCase):
    def test_split_pair_yaml_failure_recovers_only_the_saved_channels(self):
        confirmations = mr.DeviceLiveCache._sensor_type_confirmations
        for version in (TRANSITION, PUBLISHED):
            with self.subTest(version=version), mock.patch.dict(confirmations, clear=True):
                port = RingPort(5, st(5))
                port.registers.update({400: 41, 407: 0})
                p = self.poller(port, channels=2)
                persist = p._persist_ai_sensor_types

                def poll(raw_p, raw_n, ready):
                    words = (ai_words(port.registers[400], raw_p, 0, 2000)
                             + ai_words(port.registers[407], raw_n))
                    mask = CAP | ready if version == PUBLISHED else 0
                    wire = measurement(version, words, status=st(port.completed, mask))
                    wire.write_register = mock.Mock()
                    p.get_port.return_value = wire
                    p._poll_ai_ao()
                    wire.write_register.assert_not_called()
                    p.get_port.return_value = port

                poll(250, 0, 3)
                self.assertEqual(p.pub.values, [("ai_1", "25.0"), ("ai_2", "25.0")])
                p.pub.values.clear()
                p.pub.errors.clear()
                persist.side_effect = OSError("read-only configuration")
                p._writeback_ai_type(1, 39)
                persist.assert_called_once_with({1: 39, 2: 0})
                persist.side_effect = None
                poll(700, 0, 1)
                self.assertEqual(dict(p.pub.errors), {"ai_1": "w", "ai_2": "w"})
                self.assertNotIn(p.device_id, confirmations)

                # The module has already split the pair. Retrying P now saves P alone.
                p._writeback_ai_type(1, 39)
                poll(700, 0, 0)
                self.assertEqual(p.pub.values, [])
                poll(800, 0, 1)
                self.assertEqual(p.pub.values, [("ai_1", "8.0")])
                self.assertEqual([e for ch, e in p.pub.errors if ch == "ai_2"], ["w"])
                receipts = confirmations[p.device_id]
                self.assertEqual(set(receipts), {"ai_1"})
                self.assertEqual(receipts["ai_1"]["code"], 39)
                p_receipt = receipts["ai_1"]["receipt"]
                self.assertTrue(p_receipt)

                p._writeback_ai_type(2, 35)
                poll(800, 900, 1)
                self.assertEqual(dict(p.pub.errors), {"ai_1": "", "ai_2": "r"})
                self.assertNotIn("ai_2", dict(p.pub.values))
                poll(850, 1000, 3)
                self.assertEqual(dict(p.pub.values), {"ai_1": "8.5", "ai_2": "10.0"})
                self.assertEqual(dict(p.pub.units), {"ai_1": "mA", "ai_2": "V"})
                self.assertEqual(dict(p.pub.errors), {"ai_1": "", "ai_2": ""})
                self.assertEqual(receipts["ai_2"]["code"], 35)
                self.assertEqual(receipts["ai_1"]["receipt"], p_receipt)
                self.assertTrue(receipts["ai_2"]["receipt"])
                self.assertNotEqual(receipts["ai_2"]["receipt"], p_receipt)
                self.assertEqual(port.writes, [(400, 39), (400, 39), (407, 35)])
                self.assertEqual(persist.call_args_list, [
                    mock.call({1: 39, 2: 0}), mock.call({1: 39}), mock.call({2: 35})])

    def test_later_type_before_first_ever_poll_keeps_the_original_command_receipt(self):
        for version in (TRANSITION, PUBLISHED):
            for target in (0, 37):
                with self.subTest(version=version, target=target):
                    port = RingPort(5, st(5))
                    p = self.poller(port)
                    p._writeback_ai_type(1, target)
                    self.assertEqual(port.writes, [(400, target)])
                    self.assertEqual(port.completed, 6)
                    confirmations = mr.DeviceLiveCache._sensor_type_confirmations
                    original = confirmations[p.device_id]["ai_1"].copy()
                    self.assertEqual(original["code"], target)
                    self.assertTrue(original["receipt"])

                    # Another master changes the type before any measurement poll.
                    ready = CAP | 1 if version == PUBLISHED else 0
                    for raw in ((700, 800) if version == TRANSITION else (800,)):
                        self.assertEqual((p.pub.values, p.pub.units), ([], []))
                        wire = measurement(version, ai_words(39, raw, 0, 2000), status=st(7, ready))
                        wire.write_register = mock.Mock()
                        p.get_port.return_value = wire
                        p._poll_ai_ao()
                        wire.write_register.assert_not_called()
                    self.assertEqual(p.pub.values, [("ai_1", "8.0")])
                    self.assertEqual(p.pub.units, [("ai_1", "mA")])
                    self.assertEqual(mr.DeviceLiveCache.get_sensor_type(p.device_id, 1), 39)
                    self.assertEqual(confirmations[p.device_id]["ai_1"], original)
                    p._persist_ai_sensor_types.assert_called_once_with({1: target})

    def test_first_sample_cannot_come_from_an_older_or_ambiguous_generation(self):
        for version in (TRANSITION, PUBLISHED):
            for target in (37, 39):
                with self.subTest(version=version, target=target):
                    p = self.poller(measurement(version, ai_words(35, 1200)))
                    p._poll_ai_ao()
                    port = RingPort(5, st(5))
                    port.registers[400] = 35
                    p.get_port.return_value = port
                    p._writeback_ai_type(1, target)
                    self.assertEqual(port.completed, 6)
                    self.assertEqual(port.writes, [(400, target)])
                    p._persist_ai_sensor_types.assert_called_once_with({1: target})

                    def observe(generation, code, raw, *, published=True):
                        mask = CAP | int(published) if version == PUBLISHED else 0
                        words = ai_words(code, raw, 0, 2000 if code == 39 else 0)
                        p.get_port.return_value = measurement(version, words, status=st(generation, mask))
                        p._poll_ai_ao()

                    # Old and half-ring replies are ambiguous even with the expected type.
                    for generation in (4, 6 + 32767):
                        observe(generation, 39, 0)
                        observe(generation, 39, 800)
                        self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                        self.assertEqual(p.pub.units, [("ai_1", "V")])
                    if target == 37:
                        # The intermediate configuration never provides a fresh sample.
                        for _ in range(2):
                            observe(6, 37, 1200 if version == TRANSITION else 0, published=False)
                        observe(6, 39, 100)
                        observe(6, 39, 800)
                    current = 7 if target == 37 else 6
                    observe(current, 39, 1200 if version == TRANSITION else 0, published=False)
                    self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                    self.assertEqual(p.pub.units, [("ai_1", "V")])
                    observe(current, 39, 800)
                    self.assertEqual(p.pub.values, [("ai_1", "12.0"), ("ai_1", "8.0")])
                    self.assertEqual(p.pub.units, [("ai_1", "V"), ("ai_1", "mA")])

    def test_unknown_type_cannot_pin_a_generation_or_revive_an_old_confirmation(self):
        for version, initial, current in ((TRANSITION, 5, 7), (PUBLISHED, 5, 7),
                                          (PUBLISHED, 65533, 1)):
            with self.subTest(version=version, initial=initial):
                mask = CAP | 1 if version == PUBLISHED else 0
                p = self.poller(measurement(version, ai_words(35, 1200), status=st(initial, mask)))
                p._poll_ai_ao()
                port = RingPort(initial, st(initial, mask))
                port.registers[400] = 35
                p.get_port.return_value = port
                p._writeback_ai_type(1, 37)
                confirmed = initial + 1
                self.assertEqual(port.completed, confirmed)
                self.assertEqual(port.writes, [(400, 37)])

                def observe(generation, code, raw):
                    words = ai_words(code, raw, 0, 2000 if code == 39 else 0)
                    p.get_port.return_value = measurement(version, words, status=st(generation, mask))
                    p._poll_ai_ao()

                observe(current, 65535, 0)
                self.assertEqual(p.pub.errors[-1], ("ai_1", "r"))
                self.assertEqual(p._ai_expected_type[1], (37, confirmed))
                # Even two changing values cannot revive the previously confirmed type.
                observe(confirmed, 37, 700)
                observe(confirmed, 37, 800)
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V")])
                if version == TRANSITION:
                    observe(current, 39, 1200)
                    self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                observe(current, 39, 800)
                self.assertEqual(p.pub.errors[-1], ("ai_1", ""))
                self.assertEqual(p.pub.values, [("ai_1", "12.0"), ("ai_1", "8.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V"), ("ai_1", "mA")])
                observe(confirmed, 37, 900)
                observe(confirmed, 37, 1000)
                self.assertEqual(p.pub.errors[-1], ("ai_1", "r"))
                self.assertEqual(p.pub.values, [("ai_1", "12.0"), ("ai_1", "8.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V"), ("ai_1", "mA")])
                p._persist_ai_sensor_types.assert_called_once_with({1: 37})

    def test_generation_fence_survives_a_good_sample_until_reboot(self):
        for version in (TRANSITION, PUBLISHED):
            with self.subTest(version=version):
                mask = CAP | 1 if version == PUBLISHED else 0
                p = self.poller(measurement(version, ai_words(35, 1200)))
                p._poll_ai_ao()
                port = RingPort(5, st(5, mask))
                port.registers[400] = 35
                p.get_port.return_value = port
                p._writeback_ai_type(1, 39)

                def observe(generation, code, raw):
                    p.get_port.return_value = measurement(
                        version, ai_words(code, raw, 0, 2000), status=st(generation, mask))
                    p._poll_ai_ao()

                if version == TRANSITION:
                    observe(6, 39, 1200)
                observe(6, 39, 800)
                self.assertEqual(p.pub.values[-1], ("ai_1", "8.0"))
                self.assertNotIn(1, p._ai_expected_type)
                observe(7, 65535, 0)
                observe(6, 39, 1000)
                self.assertEqual(p.pub.errors[-1], ("ai_1", "r"))
                self.assertEqual(p.pub.values[-1], ("ai_1", "8.0"))
                p.fmb_firmware_invalidate()
                if version == TRANSITION:
                    observe(1, 39, 0)
                observe(1, 39, 900)
                self.assertEqual(p.pub.values[-1], ("ai_1", "9.0"))
                self.assertEqual(p.pub.errors[-1], ("ai_1", ""))

    def test_later_ready_generation_can_supersede_off_before_poll_ever_saw_zero(self):
        for version, initial, next_gen in ((TRANSITION, 5, 7), (PUBLISHED, 5, 7),
                                           (PUBLISHED, 65533, 1)):
            with self.subTest(version=version, initial=initial):
                ready = CAP | 1 if version == PUBLISHED else 0
                p = self.poller(measurement(version, ai_words(35, 1200), status=st(initial, ready)))
                p._poll_ai_ao()
                port = RingPort(initial, st(initial, ready))
                port.registers[400] = 35
                p.get_port.return_value = port
                p._writeback_ai_type(1, 0)
                self.assertEqual(port.completed, initial + 1)
                self.assertEqual(port.writes, [(400, 0)])
                p._persist_ai_sensor_types.assert_called_once_with({1: 0})

                def observe(generation, raw, mask):
                    p.get_port.return_value = measurement(
                        version, ai_words(39, raw, 0, 2000), status=st(generation, mask))
                    p._poll_ai_ao()

                for generation in (initial, initial + 1):
                    observe(generation, 100, ready)
                    observe(generation, 1200, ready)
                if version == TRANSITION:
                    observe(next_gen, 1200, 0)
                else:
                    observe(next_gen, 0, CAP)
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V")])
                observe(next_gen, 800, ready)
                self.assertEqual(p.pub.values, [("ai_1", "12.0"), ("ai_1", "8.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V"), ("ai_1", "mA")])

    def test_observed_off_has_no_sample_and_allows_later_external_reenable(self):
        for version in (TRANSITION, PUBLISHED):
            with self.subTest(version=version):
                p = self.poller(measurement(version, ai_words(35, 1200)))
                p._poll_ai_ao()
                port = RingPort(5, st(5))
                port.registers[400] = 35
                p.get_port.return_value = port
                p._writeback_ai_type(1, 0)
                self.assertEqual(port.writes, [(400, 0)])
                self.assertEqual(port.completed, 6)
                p._persist_ai_sensor_types.assert_called_once_with({1: 0})

                def read(generation, code, raw, published):
                    ready = CAP | int(published) if version == PUBLISHED else 0
                    words = ai_words(code, raw, 0, 2000)
                    p.get_port.return_value = measurement(version, words, status=st(generation, ready))
                    p._poll_ai_ao()

                read(6, 39, 1100, True)
                read(6, 39, 1200, True)
                read(6, 0, 0, False)
                read(7, 39, 1200, False)
                self.assertEqual(p.pub.values, [("ai_1", "12.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V")])
                read(7, 39, 800, True)
                self.assertEqual(p.pub.values, [("ai_1", "12.0"), ("ai_1", "8.0")])
                self.assertEqual(p.pub.units, [("ai_1", "V"), ("ai_1", "mA")])
                self.assertEqual(p.pub.errors[-1], ("ai_1", ""))
