"""Offline MR AI recovery through the poller, publisher and live cache."""
from __future__ import annotations

import unittest
from contextlib import ExitStack
from unittest import mock

from test_pub_error_stale import MR02mPoller, _Broker, _publisher, bridge_mqtt

CACHE = bridge_mqtt.DeviceLiveCache
DEVICE = "mr-ai-recovery"
AI1 = f"/devices/{DEVICE}/controls/ai_1"


class Module:
    """6AI2AO, AI1 active. Only the observed configuration is writable."""

    def __init__(self):
        self.code = 35
        self.raw = 1200
        self.generation = 4
        self.version = 12
        self.ready = True
        self.lost_ack = False
        self.writes = []

    def read_input_registers(self, addr, reg, count, **_kw):
        if (reg, count) == (105, 2):
            return [3600, 0]
        if (reg, count) == (107, 2):
            return [0, 0]
        if (reg, count) == (320, 4):
            return [1, 0, 13, self.version]
        if reg == 569:
            bitmap = (0x8000 | int(self.ready)) if self.version == 12 else 0
            return [0xA101, 1, self.generation, self.generation, bitmap][:count]
        if (reg, count) == (270, 2):
            return [123, 1]
        if 400 <= reg < 442:
            high = 3000 if self.code == 35 else 2000
            words = [self.code, 0, 0, self.raw, 0, 0, high] + [0] * 35
            return words[reg - 400:reg - 400 + count]
        raise AssertionError((addr, reg, count))

    read_holding_registers = read_input_registers

    def write_register(self, addr, reg, value, **_kw):
        self.writes.append((reg, value))
        self.code = value
        self.generation += 1
        self.ready = False
        if self.lost_ack:
            raise OSError("ACK lost")


class TestMrRecovery(unittest.TestCase):
    def setUp(self):
        from bridge_serial import (
            FMB_EVT_INPUT,  # optional transport stubs installed by test_pub_error_stale
        )

        self.input_event = FMB_EVT_INPUT
        stack = ExitStack()
        self.addCleanup(stack.close)
        for attr in ("_controls", "_units", "_sensor_types", "_errors",
                     "_sensor_type_confirmations", "_online", "_observed_at"):
            stack.enter_context(mock.patch.object(CACHE, attr, {}))
        stack.enter_context(mock.patch.object(CACHE, "flush_file"))
        self.broker = _Broker()
        pub = _publisher(self.broker)
        pub._unchanged_republish_s = 60
        self.module = Module()
        self.p = MR02mPoller({
            "id": DEVICE, "type": "mr02m", "address": 12, "module_type": 12,
            "channels": {"ai": [{"ch": i, "enabled": i == 1} for i in range(1, 7)]},
        }, pub)
        self.p._mod_type = 12
        self.p._ai = self.p._fmb_ai = 6
        self.p.get_port = lambda: self.module
        self.p._persist_ai_sensor_types = mock.Mock()

    def test_external_disable_updates_type_without_publishing_a_zero(self):
        self.p._poll_ai_ao()
        self.module.code, self.module.ready, self.module.raw = 0, False, 0
        self.module.generation += 1
        self.p._poll_ai_ao()
        self.p.fmb_dispatch(self.input_event, 403, 123)
        self.assertEqual(self.broker.sent(AI1), ["12.0"])
        self.assertEqual(CACHE.get_sensor_type(DEVICE, 1, None), 0)

    def test_confirmed_off_must_not_lock_out_a_later_enabled_input(self):
        self.p._poll_ai_ao()
        self.p._writeback_ai_type(1, 0)
        self.assertEqual(self.module.writes, [(400, 0)])
        self.module.raw = 0
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1), ["12.0"])
        self.module.code, self.module.raw, self.module.ready = 39, 800, True
        self.module.generation += 1
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1), ["12.0", "8.0"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/units")[-1], "mA")

    def lose_write_ack(self):
        self.p._poll_ai_ao()
        self.module.lost_ack = True
        self.p._writeback_ai_type(1, 39)
        self.assertEqual(self.module.writes, [(400, 39)])
        self.assertEqual(self.broker.sent(AI1 + "/meta/error")[-1], "w")

    def test_read_timeout_does_not_overwrite_unconfirmed_write(self):
        self.lose_write_ack()
        with mock.patch.object(self.module, "read_input_registers", side_effect=TimeoutError("disconnected")):
            self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1 + "/meta/error")[-1], "w")
        self.assertEqual(self.broker.sent(AI1), ["12.0"])

    def test_reboot_does_not_overwrite_unconfirmed_write(self):
        self.lose_write_ack()
        self.p.fmb_firmware_invalidate()
        self.p.fmb_dispatch(self.input_event, 403, 1100)
        self.assertEqual(self.broker.sent(AI1 + "/meta/error")[-1], "w")
        self.assertEqual(self.broker.sent(AI1), ["12.0"])

    def check_yaml_failure(self, version):
        self.module.version = version
        self.p._poll_ai_ao()
        persist = self.p._persist_ai_sensor_types
        persist.side_effect = OSError("read-only configuration")
        self.p._writeback_ai_type(1, 39)
        self.assertEqual(self.module.code, 39)
        persist.assert_called_once_with({1: 39})
        errors = self.broker.sent(AI1 + "/meta/error")
        self.assertEqual(errors[-1], "w")

        persist.side_effect = None
        self.module.ready = True
        for raw in (800, 900):
            self.module.raw = raw
            self.p._poll_ai_ao()
            self.assertEqual(self.broker.sent(AI1 + "/meta/error"), errors)
            self.assertEqual(CACHE._errors[DEVICE]["ai_1"], "w")
        self.assertEqual(self.module.writes, [(400, 39)])
        persist.assert_called_once_with({1: 39})
        self.assertNotIn("ai_1", CACHE._sensor_type_confirmations.get(DEVICE, {}))
        self.assertEqual(self.broker.sent(AI1), ["12.0"])

        self.p._writeback_ai_type(1, 39)
        self.assertEqual(persist.call_args_list, [mock.call({1: 39})] * 2)
        self.assertEqual(self.module.writes, [(400, 39)] * 2)
        confirmation = CACHE._sensor_type_confirmations[DEVICE]["ai_1"]
        self.assertEqual(confirmation["code"], 39)
        self.assertTrue(confirmation["receipt"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/error")[-1], "r")
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1 + "/meta/error")[-1], "r")
        self.assertEqual(self.broker.sent(AI1), ["12.0"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/units"), ["V"])
        self.module.ready, self.module.raw = True, 1100
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1), ["12.0", "11.0"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/units"), ["V", "mA"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/error")[-1], "")
        self.assertNotIn("ai_1", CACHE._errors[DEVICE])
        self.assertEqual(self.module.writes, [(400, 39)] * 2)
        self.assertEqual(persist.call_count, 2)

    def test_transition_yaml_failure_requires_explicit_recovery(self):
        self.check_yaml_failure(11)

    def test_published_yaml_failure_requires_explicit_recovery(self):
        self.check_yaml_failure(12)

    def test_first_valid_sample_after_retype_bypasses_numeric_dedup_once(self):
        self.p._poll_ai_ao()
        self.p._writeback_ai_type(1, 39)
        self.module.raw = 0
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1), ["12.0"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/units"), ["V"])
        self.module.ready, self.module.raw = True, 1200
        self.p._poll_ai_ao()
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1 + "/meta/units"), ["V", "mA"])
        self.assertEqual(self.broker.sent(AI1), ["12.0", "12.0"])

    def test_first_valid_sample_after_gap_bypasses_numeric_dedup_once(self):
        self.p._poll_ai_ao()
        self.module.ready, self.module.raw = False, 0
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1), ["12.0"])
        self.module.ready, self.module.raw = True, 1200
        self.p._poll_ai_ao()
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1), ["12.0", "12.0"])

    def test_legacy_constant_value_after_retype_stays_unconfirmed(self):
        self.module.version = 11
        self.p._poll_ai_ao()
        self.p._writeback_ai_type(1, 39)
        for _ in range(2):
            self.p._poll_ai_ao()
            self.p.fmb_dispatch(self.input_event, 403, 1200)
        self.assertEqual(self.broker.sent(AI1), ["12.0"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/units"), ["V"])
        self.module.raw = 800
        self.p._poll_ai_ao()
        self.assertEqual(self.broker.sent(AI1), ["12.0", "8.0"])
        self.assertEqual(self.broker.sent(AI1 + "/meta/units"), ["V", "mA"])
