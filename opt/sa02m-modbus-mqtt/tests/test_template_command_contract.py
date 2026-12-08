"""Contract checks use synthetic documents and an inert bus only."""
from pathlib import Path
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

from test_template_poller import FakeSerial, TEMPLATES_DIR, _poller, _write_template, bridge
from bridge_serial import ScanHold
from bridge_template_channels import channel_catalog


class TemplateCommandContract(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.directory = Path(directory.name)
        self.cache = patch.object(bridge.DeviceLiveCache, "flush_file")
        self.cache.start()
        self.addCleanup(self.cache.stop)

    def prepare(self, channels, *, setup=None, bus=None, **cfg):
        document = {"channels": channels}
        if setup is not None:
            document["setup"] = setup
        _write_template(self.directory, "contract", document)
        poller, pub = _poller("contract", self.directory, **cfg)
        bus = bus or FakeSerial()
        poller.get_port = lambda: bus
        poller.setup()
        return poller, pub, bus

    @staticmethod
    def row(name="setting", **values):
        return dict({"name": name, "reg_type": "holding", "address": 4,
                     "readonly": False}, **values)

    def test_explicit_bus_types_and_addresses_not_guessed_and_actual_state_confirmed(self):
        class Bank(FakeSerial):
            def write_register(self, unit, reg, value):
                super().write_register(unit, reg, value)
                if reg == 12:
                    self.regs[4] = value    # input status mirrors a *different* command address

            def write_coil(self, unit, reg, value):
                super().write_coil(unit, reg, value)
                if reg == 9:
                    self.discretes[8] = int(value)

        bank = Bank(regs={4: 0}, discretes={8: 0})
        p, pub, _ = self.prepare([
            self.row("Friendly Name", id="stable", reg_type="input", write_reg_type="holding",
                     write_address="0x0C", scale=0.5, units="°C"),
            self.row("flag", reg_type="discrete", address=8, write_reg_type="coil", write_address=9),
        ], bus=bank)
        self.assertEqual([x.args[1] for x in pub.subscribe_writeback.call_args_list], ["stable", "flag"])
        self.assertEqual(p._channels[0].address, 4)
        self.assertEqual(p._channels[0].write_address, 12)
        p._writeback(p._channels[0], "21.4")
        p._writeback(p._channels[1], "1")
        self.assertEqual(bank.writes, [("reg", 12, 43), ("coil", 9, True)])
        pub.pub_control.assert_any_call(p.device_id, "stable", "21.5", force=True)
        pub.pub_control.assert_any_call(p.device_id, "flag", "1", force=True)
        pub.pub_error.assert_any_call(p.device_id, "stable", "")

    def test_unsupported_write_mappings_are_still_readable_but_have_no_command(self):
        rows = [
            self.row("bad_bank", write_reg_type="input"),
            self.row("bad_address", write_address="4:1:1"),
            self.row("wrong_shape", write_reg_type="coil"),
            self.row("must_not_authorize", readonly=True, write_reg_type="holding", write_address=9),
            self.row("unknown_semantics", write_multiplier=2),
        ]
        with self.assertLogs(level="WARNING"):
            p, pub, bus = self.prepare(rows)
        pub.subscribe_writeback.assert_not_called()
        self.assertEqual(len(p._channels), len(rows))
        self.assertTrue(all(not ch.writable for ch in p._channels))
        self.assertTrue(all(row["readonly"] for row in channel_catalog({"device": {"channels": rows}})))
        with self.assertLogs(level="WARNING"):
            for ch in p._channels:
                p._writeback(ch, "1")
        self.assertEqual(bus.writes, [])
        pub.pub_control.assert_not_called()

    def test_setup_coil_bank_signed_holding_and_resume_without_repeating_prefix(self):
        bus = FakeSerial()
        first = True
        real_holding = bus.write_register
        def holding(unit, reg, value):
            nonlocal first
            if first:
                first = False
                raise ScanHold()
            return real_holding(unit, reg, value)
        bus.write_register = holding
        _write_template(self.directory, "contract", {"channels": [self.row()], "setup": [
            {"reg_type":"coil", "address":"0x05", "value":"1"},
            {"reg_type":"holding", "address":6, "format":"s16", "value":"-1"},
        ]})
        p, pub = _poller("contract", self.directory)
        p.get_port = lambda:bus
        with self.assertRaises(ScanHold):
            p.setup()
        pub.subscribe_writeback.assert_not_called()
        p.setup()
        self.assertEqual(bus.writes, [("coil", 5, True), ("reg", 6, 65535)])
        pub.subscribe_writeback.assert_called_once()

    def test_invalid_setup_is_atomic_before_io_and_disables_interactive_writes(self):
        for invalid in (
            {"reg_type":"coil", "address":6, "value":2},
            {"reg_type":"discrete", "address":6, "value":1},
            {"reg_type":"holding", "address":6, "value":1, "condition":"unknown"},
            {"reg_type":"holding", "address":6, "value":True},
            {"reg_type":"holding", "address":6, "value":1.2},
        ):
            with self.subTest(invalid=invalid), self.assertLogs(level="WARNING"):
                p, pub, bus = self.prepare([self.row()], setup=[
                    {"reg_type":"holding", "address":3, "value":2}, invalid,
                ])
                self.assertEqual(bus.writes, [])
                pub.subscribe_writeback.assert_not_called()
                pub.pub_control_meta.assert_any_call(p.device_id, "setting", "readonly", "1")
                catalog = channel_catalog({"device": {"channels":[self.row()], "setup":[invalid]}})
                self.assertTrue(catalog[0]["readonly"])
                p.poll_io()
                pub.pub_control.assert_any_call(p.device_id, "setting", "0")

    def test_failed_setup_neither_retries_nor_writes_following_entries(self):
        class Bank(FakeSerial):
            def write_register(self, unit, reg, value):
                super().write_register(unit, reg, value)
                raise OSError("ambiguous response")
        with self.assertLogs(level="WARNING"):
            p, pub, bus = self.prepare([self.row()], bus=Bank(), setup=[
                {"address":20, "value":1}, {"address":21, "value":2}
            ])
        p.setup()
        self.assertEqual(bus.writes, [("reg", 20, 1)])
        pub.subscribe_writeback.assert_not_called()

    def test_config_error_marker_keeps_last_good_read_classic_and_event(self):
        p, pub, bus = self.prepare([
            self.row("quality", reg_type="input", readonly=True, error_value="0xFFFF")
        ], bus=FakeSerial(regs={4:250}), fmb_event_channels=["quality"])
        p.poll_io()
        pub.pub_control.assert_called_once_with(p.device_id, "quality", "250")
        pub.reset_mock()
        bus.regs[4] = 65535
        p._t_poll = float("-inf")
        p.poll_io()
        p.fmb_dispatch(bridge.FMB_EVT_INPUT, 4, 65535)
        self.assertTrue(p._online)
        pub.pub_control.assert_not_called()
        self.assertEqual([x.args[2] for x in pub.pub_error.call_args_list if x.args[1]=="quality"], ["r", "r"])
        p.fmb_dispatch(bridge.FMB_EVT_INPUT, 4, 600)
        pub.pub_control.assert_called_once_with(p.device_id, "quality", "600")
        pub.pub_error.assert_called_with(p.device_id, "quality", "")

    def test_range_before_and_after_quantization_and_mtd_maker_limits(self):
        p, pub, bus = self.prepare([self.row(min=0.6, max=2.2, scale=1)])
        with self.assertLogs(level="WARNING"):
            for val in ("nan", "0.59", "2.21"):
                p._writeback(p._channels[0], val)
        self.assertEqual(bus.writes, [])
        p2, pub2, bus2 = self.prepare([self.row(min=0.1, max=0.9, scale=1)])
        with self.assertLogs(level="WARNING"):
            p2._writeback(p2._channels[0], "0.85")   # raw 1 would exceed the max
        self.assertEqual(bus2.writes, [])
        pub2.pub_error.assert_any_call(p2.device_id, "setting", "w")
        mtd, mtd_pub = _poller("mtdx62-mb", TEMPLATES_DIR)
        mtd.get_port = lambda: bus
        limits = {c.name: c for c in mtd._channels if c.writable}
        with self.assertLogs(level="WARNING"):
            for ch in limits.values():
                self.assertIsNotNone(ch.max_value)
                mtd._writeback(ch, str(ch.max_value+1))
        self.assertEqual(len(limits), 7)
        self.assertEqual(bus.writes, [])
        mtd._writeback(limits["detection_distance"], "0.60")
        self.assertEqual(bus.writes[-1][2], 60)
        mtd_pub.pub_control.assert_any_call(mtd.device_id, "detection_distance", "0.6", force=True)

    def test_strict_switch_pushbutton_and_mapped_switch_only_go_to_declared_bank(self):
        p, pub, bus = self.prepare([
            self.row("flag", reg_type="coil"),
            self.row("ack", reg_type="coil", address=5, type="pushbutton"),
            self.row("mapped", address=6, type="switch", on_value="0xFF", off_value="0xAA"),
        ])
        with self.assertLogs(level="WARNING"):
            for payload in ("off", "on", "false", "", "2"):
                p._writeback(p._channels[0], payload)
            p._writeback(p._channels[1], "0")
        self.assertEqual(bus.writes, [])
        p._writeback(p._channels[0], "0")
        p._writeback(p._channels[1], "1")
        p._writeback(p._channels[2], "1")
        p._writeback(p._channels[2], "0")
        self.assertEqual(bus.writes, [("coil", 4, False), ("coil", 5, True), ("reg", 6, 255), ("reg", 6, 170)])
        pub.pub_control.assert_any_call(p.device_id, "mapped", "0", force=True)
        self.assertNotIn("ack", [x.args[1] for x in pub.pub_control.call_args_list])

    def test_write_only_or_lost_reply_is_not_replayed_or_falsely_reported(self):
        class Bank(FakeSerial):
            def write_register(self, unit, address, value):
                # Something reached the peripheral but its acknowledgement
                # was not received. Keep the actual register at its own value.
                self.writes.append(("reg", address, value))
                raise OSError("missing acknowledgement")
        p, pub, bus = self.prepare([self.row()], bus=Bank(regs={4:1}))
        cb = pub.subscribe_writeback.call_args.args[2]
        with patch.object(p, "_wb_submit", side_effect=lambda name, callback: callback()):
            cb(None, None, SimpleNamespace(retain=True, payload=b"2"))
            self.assertEqual(bus.writes, [])
            with self.assertLogs(level="WARNING"):
                cb(None, None, SimpleNamespace(retain=False, payload=b"2"))
        self.assertEqual(bus.writes, [("reg",4,2)])
        pub.pub_control.assert_called_once_with(p.device_id, "setting", "1", force=True)
        pub.pub_error.assert_any_call(p.device_id, "setting", "w")

    def test_duplicate_explicit_controls_are_not_subscribed_or_polled(self):
        rows = [self.row("old", id="shared"), self.row("new", id="shared", address=8),
                self.row("good", address=9)]
        with self.assertLogs(level="WARNING") as logged:
            p, pub, _ = self.prepare(rows)
        self.assertTrue(any("duplicate MQTT control ID" in line for line in logged.output))
        self.assertEqual([c.name for c in p._channels], ["good"])
        self.assertEqual(pub.subscribe_writeback.call_args.args[1], "good")

    def test_wb_rounding_step_does_not_replace_command_quantization(self):
        p, pub, bus = self.prepare([self.row(scale=0.01, round_to=0.05)])
        pub.pub_control_meta.assert_any_call(p.device_id, "setting", "precision", "0.05")
        p._writeback(p._channels[0], "0.025")
        # Raw register stores 0.02/0.03 according to inversion rounding;
        # publication is rounded from its observed value, not the command.
        self.assertIn(bus.writes[-1][2], (2,3))
        self.assertNotEqual(pub.pub_control.call_args.args[2], "0.025")
