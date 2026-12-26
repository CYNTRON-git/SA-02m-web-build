"""MR AI protocol selection, publication and command boundaries on a fake bus."""
import itertools
import unittest
from unittest import mock

from test_fmb_event_parsers import CAP, FakePort, Recorder, ai_words, mr, st
from test_mr02m_ai_register_truth import FakeModule
from test_mr_ai_apply_boundary import Module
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
