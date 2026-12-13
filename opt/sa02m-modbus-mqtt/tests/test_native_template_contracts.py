"""Native device profiles against firmware register and transport contracts."""
import json
import unittest
from pathlib import Path
from unittest import mock

from test_entry_surface import bridge
import bridge_bus
import bridge_tcp
from bridge_serial import FMB_EVT_INPUT
from bridge_template_channels import channel_catalog, resolve_template_path
from mbap_fake import Bank, FakeMbapServer

ROOT = Path(__file__).resolve().parents[3]


def published(pub):
    return {c.args[1]: c.args[2] for c in pub.pub_control.call_args_list}


class NativeRtuTcp(unittest.TestCase):
    def test_setup_through_gateway_has_no_local_port(self):
        for kind, constructor in (("dtv", bridge.DTVPoller), ("ce02m3", bridge.CE02M3Poller),
                                  ("led", bridge.LedPoller)):
            for named in (True, False):
                with self.subTest(kind=kind, named=named):
                    cfg = dict(id="gateway-test", type=kind, address=17, transport="rtu_tcp",
                               host="192.0.2.1", tcp_port=4005, sensors_present=["temp_ext"])
                    if named:
                        cfg["name"] = "Field unit"
                    device = constructor(cfg, mock.Mock())
                    device.read_holding_registers = mock.Mock(return_value=[1, 0, 8, 5])
                    self.assertIsNone(device.port_path)
                    device.setup()
                    name = next(c.args[2] for c in device.pub.pub_meta.call_args_list if c.args[1] == "name")
                    if named:
                        self.assertEqual(name, cfg["name"])
                    else:
                        self.assertIn("192.0.2.1:4005 addr=17", name)


class DtvQuality(unittest.TestCase):
    def test_dtv_factory_defaults(self):
        profile = json.loads((ROOT / "etc/sa02m-device-templates/dtv-sensor.json").read_text())
        self.assertEqual(profile["baudrate"], 115200)

    def test_auto_uses_boot_inventory_for_absent_i2c_parts_only(self):
        for inventory, all_present in ((0x8002, False), (2, True), (0xffff, True)):
            with self.subTest(inventory=inventory):
                p = bridge.DTVPoller(dict(id="dtv"), mock.Mock())
                p.read_holding_registers = mock.Mock(side_effect=[[1, 0, 3, 6], list(b"SENSOR\0")])
                p.read_input_registers = mock.Mock(side_effect=[[0] * 30, [inventory]])
                p.setup()
                self.assertIn("temp_hdc1080", p._sensors_present)
                self.assertIn("humidity_hdc1080", p._sensors_present)
                self.assertIn("temp_ds18b20", p._sensors_present)
                self.assertIn("presence", p._sensors_present)
                self.assertEqual("temp_bme680" in p._sensors_present, all_present)
                self.assertEqual("tvoc_zmod" in p._sensors_present, all_present)
                p.read_input_registers.assert_any_call(1, 65516, 1)

    def test_uptime_reset_rechecks_identity_and_sensors_without_fast_modbus(self):
        p = bridge.DTVPoller(dict(id="dtv", fast_modbus=False), mock.Mock())
        p._fw_version = (1, 0, 3, 6)
        p._sensor_model_confirmed = True
        p._detect_pending = False
        p.read_input_registers = mock.Mock(side_effect=[[65535, 1], [3, 0]])
        p._poll_uptime()
        p._poll_uptime()
        self.assertIsNone(p._fw_version)
        self.assertIsNone(p._sensor_model_confirmed)
        self.assertTrue(p._detect_pending)

    def test_nonzero_bank_after_freshness_loss_and_recovery(self):
        p = bridge.DTVPoller(dict(id="dtv", sensors_present=[
            "temp_ds18b20", "temp_hdc1080", "humidity_hdc1080", "pressure_bme680_kpa",
            "eco2_zmod", "input_pb2"]), mock.Mock())
        p._fw_version = (1, 0, 3, 6)
        p.read_holding_registers = mock.Mock(return_value=list(b"SENSOR\0"))
        words = [0] * 30
        words[0], words[2], words[6], words[12], words[20], words[25] = 201, 234, 543, 10135, 415, 1
        p.read_input_registers = mock.Mock(side_effect=[words, [0x8002], words, [0x811f]])
        p._poll_sensors()
        self.assertEqual(published(p.pub), {"temp_hdc1080": "23.4", "humidity_hdc1080": "54.3",
                                             "input_pb2": "1.0"})
        for key in ("temp_ds18b20", "pressure_bme680_kpa", "eco2_zmod"):
            p.pub.pub_error.assert_any_call("dtv", key, "r")
        p._poll_sensors()
        self.assertEqual(published(p.pub)["pressure_bme680_kpa"], "101.35")
        self.assertEqual(published(p.pub)["eco2_zmod"], "415.0")
        self.assertEqual(p.read_input_registers.call_args_list,
                         [mock.call(1, 1, 30), mock.call(1, 65517, 1)] * 2)
        p.read_holding_registers.assert_called_once_with(1, 200, 7)

    def test_failure_to_read_bank_status_is_not_a_fresh_sample(self):
        p = bridge.DTVPoller(dict(id="dtv", sensors_present=["temp_hdc1080"]), mock.Mock())
        p._fw_version = (1, 0, 3, 6)
        p.read_holding_registers = mock.Mock(return_value=list(b"SENSOR\0"))
        p.read_input_registers = mock.Mock(side_effect=[[234], IOError("status timeout")])
        p._poll_sensors(from_reg=3, upto_reg=3)
        p.pub.pub_control.assert_not_called()
        p.pub.pub_error.assert_called_with("dtv", "temp_hdc1080", "r")


    def test_stale_or_unreadable_bank_blocks_events_until_verified_reread(self):
        for model, status in ((IOError("model timeout"), None), ([], None),
                              (list(b"OTHER\0\0"), None), (list(b"SENSOR\0"), [0x8000]),
                              (list(b"SENSOR\0"), IOError("mask timeout")),
                              (list(b"SENSOR\0"), [0xffff]), (list(b"SENSOR\0"), [2])):
            with self.subTest(model=model, status=status):
                p = bridge.DTVPoller(dict(id="dtv", sensors_present=["temp_hdc1080"]), mock.Mock())
                p._fw_version = (1, 0, 3, 6)
                p.read_holding_registers = mock.Mock(side_effect=[model, list(b"SENSOR\0")])
                responses = [[234]] + ([] if status is None else [status]) + [[235], [0x8002]]
                p.read_input_registers = mock.Mock(side_effect=responses)
                p._poll_sensors(from_reg=3, upto_reg=3)
                p.fmb_dispatch(FMB_EVT_INPUT, 3, 234)
                p.pub.pub_control.assert_not_called()
                p.pub.pub_error.assert_called_with("dtv", "temp_hdc1080", "r")
                self.assertEqual(p.read_input_registers.call_count, 1 if status is None else 2)
                p._poll_sensors(from_reg=3, upto_reg=3)
                p.pub.pub_control.assert_called_with("dtv", "temp_hdc1080", "23.5")
                p.pub.pub_error.assert_called_with("dtv", "temp_hdc1080", "")
                p.fmb_dispatch(FMB_EVT_INPUT, 3, 236)
                p.pub.pub_control.assert_called_with("dtv", "temp_hdc1080", "23.6")

    def test_failed_block_does_not_allow_unverified_event_recovery(self):
        p = bridge.DTVPoller(dict(id="dtv", sensors_present=["temp_hdc1080"]), mock.Mock())
        p._fw_version = (1, 0, 2, 14)
        p.read_input_registers = mock.Mock(side_effect=IOError("input timeout"))
        p._poll_sensors(from_reg=3, upto_reg=3)
        p.fmb_dispatch(FMB_EVT_INPUT, 3, 234)
        p.pub.pub_control.assert_not_called()
        p.pub.pub_error.assert_called_with("dtv", "temp_hdc1080", "r")

    def test_pre_bank_firmware_keeps_classic_and_event_delivery(self):
        p = bridge.DTVPoller(dict(id="dtv", sensors_present=["temp_hdc1080"]), mock.Mock())
        p._fw_version = (1, 0, 2, 13)
        p.read_holding_registers = mock.Mock()
        p.read_input_registers = mock.Mock(return_value=[234])
        p._poll_sensors(from_reg=3, upto_reg=3)
        p.fmb_dispatch(FMB_EVT_INPUT, 3, 235)
        self.assertEqual([call.args[2] for call in p.pub.pub_control.call_args_list], ["23.4", "23.5"])
        p.read_input_registers.assert_called_once_with(1, 3, 1)
        p.read_holding_registers.assert_not_called()


class CeMeter(unittest.TestCase):
    def setUp(self):
        self.p = bridge.CE02M3Poller(dict(id="ce", publish_per_phase_energy=True), mock.Mock())
        self.p._fw_version = (1, 0, 8, 5)
        self.p._read_power_input_block = mock.Mock(return_value=[0] * 48)
        self.status = 0xa000
        self.p.read_input_registers = mock.Mock(side_effect=self.registers)
        self.p._t_diag = self.p._t_uptime = 100
        self.enterContext(mock.patch.object(bridge.DeviceLiveCache, "flush_file"))

    def registers(self, addr, start, count):
        if start == 680:
            self.assertEqual(count, 1)
            return [self.status]
        if start in (580, 600):
            return [0xffff] * count
        self.fail("Unexpected register %s" % start)

    def test_nonzero_restored_counters_cannot_hide_meter_link_loss(self):
        self.p.poll_slow_if_due(100)
        self.assertTrue(self.p._meter_link_lost)
        self.p.fmb_dispatch(FMB_EVT_INPUT, 500, 2300)
        self.p.pub.pub_control.assert_not_called()
        self.p.pub.pub_error.assert_any_call("ce", "energy_active_import", "r")
        self.status = 0x8000
        self.p._poll_power()
        self.assertFalse(self.p._meter_link_lost)
        self.assertEqual(published(self.p.pub)["voltage_a"], "0.0")

    def test_unknown_energy_version_consumes_only_one_retry_per_cycle(self):
        self.p._fw_version = None
        self.p.read_holding_registers = mock.Mock(side_effect=IOError("no version"))
        self.p.poll_slow_if_due(100)
        self.p.read_holding_registers.assert_called_once_with(1, 320, 4)
        self.p.read_input_registers.assert_not_called()

    def test_prepublication_and_status_timeout_do_not_publish_zeros(self):
        self.status = 0
        self.p._poll_power()
        self.p.read_input_registers.side_effect = IOError("no status")
        self.p._poll_power()
        self.p.pub.pub_control.assert_not_called()

    def test_held_sample_is_not_lost_and_wh_preserves_all_64_bits(self):
        self.status = 0x9000
        self.p.poll_slow_if_due(100)
        values = published(self.p.pub)
        for name in ("energy_active_import", "energy_reactive_export", "energy_active_import_c"):
            self.assertEqual(values[name], "18446744073709551615.000")


class PiGateway(unittest.TestCase):
    entry = dict(id="pi02m-tcp-192_0_2_1-1", type="template", template="pi02m",
                 host="192.0.2.1", transport="tcp")

    def test_pi_default_endpoint_and_limit(self):
        self.assertEqual(bridge_bus.device_bus(self.entry).tcp_port, 9999)
        self.assertEqual(bridge_bus.device_bus(dict(self.entry, template="other")).tcp_port, 502)
        self.assertEqual(bridge_bus.validate_devices([dict(self.entry, address=248)]), [])
        self.assertEqual(bridge_bus.validate_devices([dict(self.entry, address=249)])[0]["reason"],
                         "unit_invalid")

    def test_pi_diagnostics_do_not_bind_to_a_serial_or_gateway_line(self):
        for bad, reason in ((dict(transport="rtu", port="/dev/COM5"), "transport_unknown"),
                            (dict(transport="rtu_tcp", tcp_port=4005), "transport_unknown"),
                            (dict(transport=None), "transport_unknown"),
                            (dict(template=" pi02m ", transport="rtu"), "transport_unknown"),
                            (dict(template="config-pi02m", transport="rtu"), "transport_unknown"),
                            (dict(port="/dev/COM5"), "serial_keys_on_tcp"),
                            (dict(tcp_port=0), "tcp_port_invalid"),
                            (dict(address=0), "unit_invalid"), (dict(address=249), "unit_invalid"),
                            (dict(host=""), "host_missing")):
            with self.subTest(bad=bad):
                cfg = dict(self.entry, **bad)
                if cfg["transport"] is None:
                    del cfg["transport"]
                refused = [{"index": 0, "reason": reason, "id": cfg["id"]}]
                self.assertEqual(bridge_bus.validate_devices([cfg]), refused)
                pub = mock.Mock()
                with mock.patch.object(bridge, "_pollers", []):
                    buses, managers, rejected = bridge.compose_pollers([cfg], pub)
                self.assertEqual(rejected, refused)
                self.assertFalse(buses)
                self.assertFalse(managers)
                pub.register_device.assert_not_called()

    def test_pi_template_over_real_tcp_framing(self):
        cfg = self.entry
        doc = json.loads(resolve_template_path("pi02m").read_text())
        self.assertFalse(doc["device"].get("setup"))
        channels = channel_catalog(doc)
        names = {c["name"] for c in channels}
        self.assertEqual(len(names), len(doc["device"]["channels"]))
        self.assertTrue(all(c["readonly"] for c in channels))
        bank = Bank({("i", 105): 3, ("i", 106): 1, ("i", 121): 2421, ("i", 123): 331,
                     ("i", 124): 65532, ("i", 270): 1, ("i", 271): 0xf000,
                     ("h", 50): 3, ("h", 51): 96, ("h", 54): 4005,
                     ("i", 65478): 7, ("i", 65516): 11, ("i", 65526): 42})
        server = FakeMbapServer(bank)
        self.addCleanup(server.stop)
        client = bridge_tcp.ModbusTcpClient("127.0.0.1", server.port, timeout=1, refuse_self=False)
        self.addCleanup(client.close)
        pub = mock.Mock()
        with mock.patch.dict(bridge_tcp._tcp_pool, {(cfg["host"], 9999): client}, clear=True), \
                mock.patch.object(bridge, "_pollers", []), mock.patch.object(bridge.DeviceLiveCache, "flush_file"):
            buses, events, refused = bridge.compose_pollers([cfg], pub)
            self.assertEqual(refused, [])
            self.assertFalse(events)
            poller, = buses["tcp:192.0.2.1:9999"]
            poller.setup()
            poller.poll_io()
        pub.subscribe_writeback.assert_not_called()
        self.assertEqual(set(server.fcs()), {3, 4})
        self.assertEqual({unit for _, unit, _, _ in server.requests}, {1})
        self.assertLessEqual(len(server.requests), 16)
        values = published(pub)
        self.assertEqual(set(values), names)
        expected = dict(uptime_s=65539, supply_24v=24.21, mcu_vdd=3.31, mcu_temp=-4,
                        serial_number=0xf0000001, com5_mode=3, com5_baud=9600,
                        com5_tcp_port=4005, com5_line_errors=7, com5_queue_drops=11,
                        com5_rx_overflows=42)
        for key, value in expected.items():
            self.assertEqual(float(values[key]), value, key)
