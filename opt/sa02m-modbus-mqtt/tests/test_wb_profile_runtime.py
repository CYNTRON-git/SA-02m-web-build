"""Regression tests for built-in WB maps through the template poller."""
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from test_template_poller import FakeSerial, _poller, _write_template


class WbRuntime(unittest.TestCase):
    def test_wb_confirmed_framing_overrides_fast_scan(self):
        import mqtt_bus_scan as scan
        def words(s, length):
            return list(s.encode().ljust(length, b"\x00"))
        for sig, model, fw, addr in (("dali3G15", "WB-DALI", "1.3.0", 146),
                                     ("ledGe", "WB-LED", "3.10.0", 169),
                                     ("mr6cG", "WBMR6C", "1.30.0", 38)):
            for config, expected in (([96,0,2],2), ([96,0,1],1), (None,1), ([96,0,3],1)):
                with self.subTest(addr=addr, config=config), patch.object(
                    scan, "read_holding", side_effect=[words(model,20), words(fw,16), config]
                ) as read, patch.object(scan, "read_input", return_value=[0,addr]):
                    item=scan._wb_row(None, addr, 9600, 1, addr, words(sig,12))
                    self.assertEqual(item["stopbits"], expected)
                    self.assertEqual(read.call_args.args[2:], (110,3))

    def test_strict_8n2_missing_zero(self):
        import mqtt_bus_scan as scan
        from unittest.mock import Mock
        serial=Mock()
        def sweep(ser,max_addr,**kwargs):
            kwargs["on_miss"](146)
        with patch.object(scan.serial, "Serial", return_value=serial, create=True), patch.object(
            scan,"std_scan",side_effect=sweep), patch.object(
            scan,"read_holding",side_effect=[list(b"dali3G15".ljust(12,b"\0")),list(b"WB-DALI".ljust(20,b"\0")),
                                             list(b"1.3.0".ljust(16,b"\0"))]), patch.object(
            scan,"read_input",return_value=[7,0x6dbe]):
            taken=set()
            row,=scan._mtd_stop2_pass("/dev/COM1",9600,146,taken,addr_from=146)
            self.assertEqual((row["template"],row["stopbits"],taken),("wb-dali",2,{146}))

    def test_dali_scan_retains_the_confirmed_serial_without_firmware(self):
        import mqtt_bus_scan as scan
        model = list(map(ord, "WB-DALI".ljust(20, "\0")))
        signature = list(map(ord, "dali3G15".ljust(12, "\0")))
        with patch.object(scan, "read_holding", side_effect=[model, None]), \
                patch.object(scan, "read_input", return_value=[7, 0x6dbe]):
            row = scan._wb_row(None, 146, 9600, 2, 486846, signature)
        self.assertEqual(row["template"], "wb-dali3-diag")
        self.assertEqual(row.get("wb_serial"), 486846)

    def test_dali_rejects_replacement_during_cached_profile(self):
        from test_template_poller import TEMPLATES_DIR, bridge

        for key in ("wb-dali", "wb-dali3-diag"):
            with self.subTest(key=key), patch.object(bridge.DeviceLiveCache, "flush_file"):
                p, pub = _poller(key, TEMPLATES_DIR, wb_serial=486846, poll_s=2)
                regs = {270: 7, 271: 0x6dbe}
                for base, text in ((200, "WB-DALI"), (250, "1.3.0")):
                    regs.update({base+i: ord(c) for i, c in enumerate(text)})
                with patch.object(p, "get_port", return_value=FakeSerial(regs)), \
                        patch.object(p, "_monotonic", return_value=100) as clock:
                    p.poll_io()
                    self.assertTrue(p._online)
                    pub.reset_mock()
                    regs[271] += 1
                    clock.return_value += 2
                    p.poll_io()
                    self.assertEqual(pub.pub_control.call_count, 0)
                    pub.device_online.assert_called_once_with(p.device_id, False)

    def test_dali_binds_every_pass_before_availability_or_publication(self):
        from test_template_poller import TEMPLATES_DIR, bridge
        from bridge_serial import FMB_EVT_DISCRETE, ScanHold

        for key, count in (("wb-dali", 76), ("wb-dali3-diag", 16)):
            with self.subTest(key=key), patch.object(bridge.DeviceLiveCache, "flush_file"):
                p, pub = _poller(key, TEMPLATES_DIR, wb_serial=486846, poll_s=2,
                                 fmb_event_channels=["bus_1_powered"])
                regs = {270: 7, 271: 0x6dbe, 4020: 305}
                for base, text in ((200, "WB-DALI"), (250, "1.3.0")):
                    regs.update({base+i: ord(c) for i, c in enumerate(text)})
                port = FakeSerial(regs)
                tick = 100
                with patch.object(p, "get_port", return_value=port), \
                        patch.object(p, "_monotonic", side_effect=lambda: tick), \
                        patch.object(port, "read_input_registers", wraps=port.read_input_registers) as read:
                    p.poll_io()
                    self.assertEqual(pub.pub_control.call_count, count)
                    self.assertEqual(sum(c.args[1:] == (270, 2) for c in read.call_args_list), 1)
                    self.assertFalse(p.fmb_event_ranges())
                    self.assertTrue(p._online)
                    pub.reset_mock()
                    read.reset_mock()
                    tick += 1
                    p.poll_io()
                    read.assert_not_called()
                    tick += 1
                    for bad in ([7, 0x6dbf], [0x6dbe, 7], [0, 0], [65535, 65535], [7], OSError()):
                        read.side_effect = [bad]
                        p.poll_io()
                        read.assert_called_once_with(p.address, 270, 2)
                        p.fmb_dispatch(FMB_EVT_DISCRETE, 1020, 1)
                        pub.pub_control.assert_not_called()
                        self.assertFalse(p._online)
                        self.assertFalse(p.classic_ready_for_fmb())
                        self.assertFalse(bridge.DeviceLiveCache.observations_snapshot()[p.device_id][0])
                        self.assertFalse(any(c.args[1] for c in pub.device_online.call_args_list))
                        stale = {c.args[1] for c in pub.pub_error.call_args_list if c.args[2] == "r"}
                        self.assertEqual(stale, {ch.name for ch in p._channels})
                        pub.reset_mock()
                        read.reset_mock()
                        tick += 2
                    read.side_effect = ScanHold()
                    with self.assertRaises(ScanHold):
                        p.poll_io()
                    pub.pub_control.assert_not_called()
                    pub.device_online.assert_not_called()
                    read.side_effect = None
                    read.reset_mock()
                    p.poll_io()
                    pub.device_online.assert_called_once_with(p.device_id, True)
                    self.assertEqual(pub.pub_control.call_count, count)
                    pub.pub_control.assert_any_call(p.device_id, "serial", "486846")
                    self.assertEqual(sum(c.args[1:] == (270, 2) for c in read.call_args_list), 1)
                    self.assertFalse(port.writes)

    def test_dali_diagnostic_manual_entry_needs_no_profile_or_serial(self):
        from test_template_poller import TEMPLATES_DIR, bridge
        p, pub = _poller("wb-dali3-diag", TEMPLATES_DIR)
        port = FakeSerial({270: 7, 271: 0x6dbe})
        with patch.object(bridge.DeviceLiveCache, "flush_file"), \
                patch.object(p, "get_port", return_value=port), \
                patch.object(port, "read_holding_registers", side_effect=AssertionError) as holding:
            p.poll_io()
        holding.assert_not_called()
        self.assertEqual(pub.pub_control.call_count, 16)
        pub.pub_control.assert_any_call(p.device_id, "serial", "486846")
        self.assertFalse(port.writes)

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
