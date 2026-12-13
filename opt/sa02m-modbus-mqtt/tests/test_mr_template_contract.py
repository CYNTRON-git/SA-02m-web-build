"""MR 1.0.13.6 physical profiles, per-channel masks and register scaling."""
from __future__ import annotations

import json
from pathlib import Path
import types
import unittest
from unittest import mock

from test_mr02m_ai_register_truth import FakeModule, RecordingPub, _poller
from bridge_mr02m import MR02mPoller, MR02M_MODULE_TYPES
from bridge_mqtt import DeviceLiveCache
from bridge_serial import FMB_EVT_INPUT


class MrTemplateContract(unittest.TestCase):
    def setUp(self):
        for patch in (mock.patch.object(DeviceLiveCache, "flush_file"),
                      mock.patch.object(DeviceLiveCache, "_sensor_types", {}),
                      mock.patch.object(DeviceLiveCache, "_units", {})):
            patch.start()
            self.addCleanup(patch.stop)

    def test_all_physical_layouts_match_the_bridge_and_the_json(self):
        # mp02_io_bounds_for(), reordered as DO/DI/AO/AI. Dry-contact AI
        # terminals are not a second set of independently wired DIs.
        layouts = {
            1: (6, 8, 0, 0), 2: (16, 0, 0, 0), 3: (0, 0, 12, 0),
            4: (6, 0, 0, 0), 5: (0, 14, 0, 0), 6: (0, 0, 6, 6),
            7: (0, 0, 0, 12), 8: (4, 6, 0, 0), 9: (0, 0, 0, 0),
            10: (0, 10, 0, 0), 11: (6, 5, 2, 0), 12: (0, 0, 2, 6),
            15: (4, 6, 4, 0),
        }
        self.assertEqual(MR02M_MODULE_TYPES, layouts)
        base = Path(__file__).resolve().parents[3] / "etc/sa02m-device-templates"
        seen = []
        for path in base.glob("mr02m-*.json"):
            row = json.loads(path.read_text(encoding="utf-8"))
            code = row["device_type_id"]
            seen.append(code)
            self.assertEqual(row["device_type"], path.stem)
            for kind, count in zip(("do", "di", "ao", "ai"), layouts[code]):
                entries = row["channels"].get(kind, [])
                self.assertEqual([e["ch"] for e in entries], list(range(1, count + 1)))
                self.assertTrue(all(e["enabled"] is True for e in entries))
                if kind == "di":
                    self.assertTrue(all(e.get("counter", True) is True for e in entries))
        self.assertCountEqual(seen, layouts)

    def test_slow_counters_use_input_pairs_and_only_the_current_mode(self):
        pub = RecordingPub()
        p = MR02mPoller({"id": "mr", "module_type": 11, "address": 2,
                         "channels": {"di": [{"ch": 2, "enabled": False},
                                             {"ch": 3, "counter": False}],
                                      "do": [{"ch": 4, "enabled": False}]}}, pub)
        p._mod_type = 11
        p._do, p._di, p._ao, p._ai = MR02M_MODULE_TYPES[11]
        modes = [1, 1, 0, 0, 0]
        def holding(addr, start, count):
            return modes[:] if start == 630 else [0] * count
        def inputs(addr, start, count):
            return [{45: 0xfffe, 46: 0xabcd, 55: 5, 56: 1, 743: 9, 763: 33,
                     695: 5, 270: 1, 271: 2}.get(k, 0) for k in range(start, start + count)]
        p.read_coils = lambda addr, start, count: [0] * count
        p.read_input_registers = inputs
        p.read_holding_registers = holding
        p._refresh_di_modes()
        p._publish_channel_meta()
        p._poll_do_di()
        p._poll_diag()
        values = dict(pub.controls)
        self.assertEqual(values["serial"], "131073")
        self.assertEqual(values["do_1_count"], str(0xabcdfffe))
        self.assertEqual(values["do_6_count"], "65541")
        self.assertEqual(values["di_1_shortlong"], "9")
        self.assertEqual(values["di_5_freq"], "33")
        self.assertEqual(pub.units["di_5_freq"], "Hz")
        for key in ("do_1_count", "di_1_shortlong", "di_5_freq"):
            self.assertEqual(pub.meta[key, "readonly"], "1")
        for key in ("do_4_count", "di_1_freq", "di_2_short", "di_3_freq", "di_5_shortlong"):
            self.assertNotIn(key, values)
        modes[0], modes[4] = 0, 1
        p._poll_diag()
        self.assertEqual(dict(pub.controls)["di_1_short"], "")
        self.assertEqual(dict(pub.controls)["di_5_freq"], "")

    def test_disabled_channels_emit_neither_metadata_nor_press_samples(self):
        pub = RecordingPub()
        p = MR02mPoller({"id": "mr", "channels": {
            kind: [{"ch": 1, "enabled": False}] for kind in ("di", "do", "ai", "ao")}}, pub)
        p._di = p._do = p._ai = p._ao = 1
        p.read_holding_registers = lambda *a: [1]
        p.read_input_registers = lambda *a: [2]
        p._refresh_di_modes()
        p._publish_channel_meta()
        p._poll_di_press_counters()
        self.assertFalse(any(n.startswith(("di_", "do_", "ai_", "ao_")) for n, _ in pub.meta))
        self.assertEqual(pub.controls, [])

    def test_invalid_input_words_never_become_edges(self):
        pub = RecordingPub()
        pub.pub_error = mock.Mock()
        p = MR02mPoller({"id": "mr", "module_type": 5}, pub)
        p.fmb_event_ranges()
        p._di = 1
        p.read_input_registers = lambda addr, start, count: [0xffff] * count
        p._poll_do_di()
        p.fmb_dispatch(FMB_EVT_INPUT, 18, 2)
        self.assertNotIn("di_1", dict(pub.controls))
        pub.pub_error.assert_any_call("mr", "di_1", "r")
        p.fmb_dispatch(FMB_EVT_INPUT, 18, 1)
        self.assertEqual(dict(pub.controls)["di_1"], "1")
        pub.pub_error.assert_called_with("mr", "di_1", "")

    def test_write_callbacks_refuse_coercion_and_unconfirmed_profile(self):
        pub = RecordingPub()
        callbacks = {}
        pub.subscribe_writeback = lambda did, n, cb: callbacks.update({n: cb})
        p = MR02mPoller({"id": "mr", "module_type": 12, "address": 2}, pub)
        p._wb_submit = mock.Mock()
        p._setup_writeback()
        def send(name, value):
            callbacks[name](None, None, types.SimpleNamespace(payload=value, retain=False))
        send("ao_1", b"100")
        p._mod_type = 6
        send("ao_1", b"100")
        p._mod_type = 12
        for value in (b"1001", b"-1", b"99.9", b"0.00001", b"1e-9999"):
            send("ao_1", value)
        for value in (b"1.5", b"-0.2", b"42.01"):
            send("ai_type_1", value)
        p._wb_submit.assert_not_called()
        send("ao_1", b"1000")
        send("ai_type_1", b"42")
        self.assertEqual(p._wb_submit.call_count, 2)

    def test_profile_mismatch_blocks_yaml_type_application(self):
        p, pub = _poller([{"ch": 1, "sensor_type": 40}], FakeModule({1: 3}))
        p.read_input_registers = mock.Mock(return_value=[7])
        p._apply_ai_types = mock.Mock()
        self.assertTrue(p._init_module())
        self.assertEqual(dict(pub.controls)["module_type"], "12AI")
        p._apply_ai_types.assert_not_called()

    def test_dry_contact_publishes_binary_values_and_refuses_bad_samples(self):
        module = FakeModule({1: 42})
        p, pub = _poller([], module)
        pub.pub_error = mock.Mock()
        module.set_value(1, 1)
        p._poll_ai_ao()
        self.assertEqual(dict(pub.controls)["ai_1"], "1")
        module.set_value(1, 0xffff)
        p._poll_ai_ao()
        self.assertEqual(dict(pub.controls)["ai_1"], "1")
        pub.pub_error.assert_any_call(p.device_id, "ai_1", "r")

    def test_disabled_ai_rejects_direct_type_command(self):
        module = FakeModule({1: 3})
        p, _ = _poller([{"ch": 1, "enabled": False}], module)
        p._apply_ai_types = mock.Mock()
        p._writeback_ai_type(1, 41)
        p._apply_ai_types.assert_not_called()

    def test_custom_ai_limits_apply_to_poll_event_and_confirmed_write(self):
        module = FakeModule({1: 40})
        module.regs.update({403: 0xff9c, 405: 0xff38, 406: 600})
        p, pub = _poller([], module)
        p._persist_ai_sensor_types = mock.Mock()
        p.fmb_event_ranges()
        p._poll_ai_ao()
        self.assertEqual(dict(pub.controls)["ai_1"], "-100")
        self.assertEqual(pub.units["ai_1"], "raw")
        p.fmb_empty_observed(query_started_at=p._ai_read_floor[1] + 0.1, context=0)
        p.fmb_dispatch_observed(FMB_EVT_INPUT, 403, 0xff9b,
                                query_started_at=p._ai_read_floor[1] + 0.1, context=0)
        self.assertEqual(dict(pub.controls)["ai_1"], "-101")
        p._writeback_ai_type(1, 37)
        self.assertEqual(dict(pub.controls)["ai_1"], "-100")
        self.assertEqual(pub.units["ai_1"], "raw")
        module.regs.update({403: 1200, 405: 0xf830, 406: 2000})
        p._ai_event_floor.clear()
        p._poll_ai_ao()
        self.assertEqual(dict(pub.controls)["ai_1"], "1.2")
        self.assertEqual(pub.units["ai_1"], "V")
        self.assertTrue(p.fmb_needs_own_empty())


if __name__ == "__main__":
    unittest.main()
