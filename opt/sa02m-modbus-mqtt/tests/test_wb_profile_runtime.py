"""Regression tests for built-in WB maps through the template poller."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_template_poller import FakeSerial, _poller, _write_template


class WbRuntime(unittest.TestCase):
    def poller(self, channels, **device):
        with tempfile.TemporaryDirectory() as path:
            _write_template(Path(path), "wb-test", dict(
                wb_profile=True, channels=channels, max_read_registers=20, **device))
            poller, pub = _poller("wb-test", Path(path), poll_s=0)
        self.assertFalse(poller._load_error)
        return poller, pub

    def test_real_wire_formats(self):
        poller, pub = self.poller([
            dict(name="energy", reg_type="input", address=12, format="u64", word_order="little_endian"),
            dict(name="energy_fine", reg_type="input", address=12, format="u64", scale=1e-5, round_to=1e-6),
            dict(name="error", reg_type="input", address=12, format="s16", error_value=65535),
            dict(name="state", reg_type="input", address=13, bit_offset=3, bit_width=1),
            dict(name="text", reg_type="input", address=16, format="string", words=3),
        ])
        port = FakeSerial({12:65535, 13:8, 14:0, 15:65535, 16:65, 17:66, 18:255})
        with patch.object(poller, "get_port", return_value=port):
            poller.poll_io()
        values = {c.args[1]:c.args[2] for c in pub.pub_control.call_args_list}
        self.assertEqual(values, dict(state="1", energy=str(65535 << 48 | 8 << 16 | 65535),
                                      energy_fine="184464626330926.44863", text="AB"))
        pub.pub_error.assert_any_call(poller.device_id, "error", "r")

    def test_mode_guard(self):
        poller, pub = self.poller([
            dict(name="input_1", reg_type="discrete", address=0),
            dict(name="strip", reg_type="coil", address=9, condition="(mode==256)"),
            dict(name="relay", reg_type="coil", address=2, condition="isDefined(mode)&&mode!=256")],
            parameters=[dict(id="mode", reg_type="holding", address=4000)])
        port = FakeSerial({4000:256}, {9:1, 2:1})
        with patch.object(poller, "get_port", return_value=port):
            poller.poll_io()
            self.assertEqual([c.args[1] for c in pub.pub_control.call_args_list], ["input_1", "strip"])
            port.regs[4000] = 0
            poller.fmb_firmware_invalidate()
            pub.reset_mock()
            poller.poll_io()
            self.assertEqual([c.args[1] for c in pub.pub_control.call_args_list], ["input_1", "relay"])
            pub.pub_error.assert_any_call(poller.device_id, "strip", "r")

    def test_condition_grammar(self):
        from wb_profile import condition
        params = {"mode": 4609}
        self.assertTrue(condition("isDefined(mode)&&(mode==2||(mode>=4608&&mode<=4658))", params))
        self.assertFalse(condition("other!=3", params))
        self.assertFalse(condition("isDefined(other)==0||other==0", {"other":None}))
        self.assertTrue(condition("isDefined(other)==0||other==0", {}))
        for bad in ("evil()", "mode[1]", "mode==1 or 5/0", "mode.__class__"):
            self.assertFalse(condition(bad, params))

    def test_scanned_serial_guards_poll_events_and_write(self):
        from test_template_poller import TEMPLATES_DIR
        from bridge_serial import FMB_EVT_COIL
        from bridge_template_channels import channel_catalog, resolve_template_path
        import json
        doc = json.loads(resolve_template_path("wb-mr6c").read_text())
        self.assertFalse(any(ch["fast_eligible"] for ch in channel_catalog(doc)))
        p, pub = _poller("wb-mr6c", TEMPLATES_DIR, wb_serial=123, poll_s=0,
                         fmb_event_channels=["relay_1"])
        self.assertFalse(p.fmb_event_ranges())
        regs = {270:0, 271:456}
        for start, text in ((200, "WBMR6C"), (250, "1.30.0")):
            regs.update({start+i: ord(c) for i,c in enumerate(text)})
        port = FakeSerial(regs)
        ch = next(ch for ch in p._channels if ch.name == "relay_1")
        with patch.object(p, "get_port", return_value=port):
            p.poll_io()
            self.assertFalse(p._online)
            self.assertFalse(p.classic_ready_for_fmb())
            p.fmb_dispatch(FMB_EVT_COIL, 0, 1)
            pub.pub_control.assert_not_called()
            regs[271] = 123
            p.poll_io()
            self.assertTrue(p._online)
            for bad in ("nan", "2", "off", "0.5"):
                p._writeback(ch, bad)
            regs[1280] = 1
            p._writeback(ch, "1")
            regs[1280] = 0
            regs[271] = 124
            p._writeback(ch, "1")
            self.assertFalse(port.writes)
            regs[271] = 123
            pub.reset_mock()
            p._writeback(ch, "1")
            self.assertEqual(len(port.writes), 1)
            pub.pub_control.assert_not_called()
            pub.pub_error.assert_called_with(p.device_id, "relay_1", "w")
            port.coils[0] = 1
            p._writeback(ch, "1")
            pub.pub_control.assert_called_once_with(p.device_id, "relay_1", "1", force=True)

    def test_mode_firmware_boundary(self):
        from wb_profile import _mode_values
        rows = [dict(id="mode", address=10), dict(id="mode", address=11, fw="2.6.0")]
        for fw, expected in (((2, 5, 0), 10), ((2, 6, 0), 11)):
            self.assertEqual(_mode_values(rows, {"mode"}, fw, lambda k, a, n: [a], {}), {"mode":expected})

    def test_mode_dependencies_are_resolved_before_inputs(self):
        from bridge_template_channels import resolve_template_path, parse_channels
        from wb_profile import _mode_values, parameter_names
        import json
        for model, key in (("wb-mcm8-fw-1.12", "in1_mode"), ("wb-mdm3", "inputs12_mode")):
            dev = json.loads(resolve_template_path(model).read_text())["device"]
            names = parameter_names(parse_channels(dev, self.fail))
            for params in (dev["parameters"], list(reversed(dev["parameters"]))):
                values = _mode_values(params, names, (9, 0, 0), lambda *a:[0], {})
                self.assertEqual(values[key], 0)

    def test_discontinued_wb_never_falls_through_to_mr_input_zero(self):
        import mqtt_bus_scan as scan
        for model in ("WB-MAI11", ""):
            def hold(_ser, _addr, reg, *args, **kw):
                return list(map(ord, model.ljust(20, "\0"))) if reg == 200 and model else None
            words = list(map(ord, "mr6c_other".ljust(12, "\0")))
            with patch.object(scan, "read_holding", side_effect=hold), patch.object(scan, "read_input", return_value=[1]):
                row = scan._scan_row(None, 72, baudrate=9600, stopbits=2, wb_sig_words=words)
            self.assertEqual(row["type"], "unknown")
            self.assertIn("identity_error", row)
