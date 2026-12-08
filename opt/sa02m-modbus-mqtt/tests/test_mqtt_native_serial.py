"""Offline native serial diagnostics; no broker or Modbus device is opened."""
import tempfile
from pathlib import Path
import unittest
from unittest import mock

from test_fmb_event_parsers import bridge
from bridge_serial import ScanHold
import yaml


class NativeSerialDiagnostics(unittest.TestCase):
    def poller(self):
        return mock.Mock(cfg={}, address=12, device_id="native-12")

    def test_exact_low_then_high_pair_updates_value_and_clears_error(self):
        p = self.poller()
        p.read_input_registers.return_value = [1, 0x80ff]
        bridge.DevicePoller._poll_cyntron_serial(p)
        p.read_input_registers.assert_called_once_with(12, 270, 2)
        p.read_holding_registers.assert_not_called()
        p.pub.pub_control.assert_called_once_with("native-12", "serial", "2164195329")
        p.pub.pub_error.assert_called_once_with("native-12", "serial", "")

    def test_failed_or_invalid_read_only_marks_previous_value_stale(self):
        for words in ([0, 0], [0xffff, 0xffff], [0x10000, 0], [True, 1], [1]):
            with self.subTest(words=words):
                p = self.poller()
                p.read_input_registers.return_value = words
                bridge.DevicePoller._poll_cyntron_serial(p)
                p.pub.pub_control.assert_not_called()
                p.pub.pub_error.assert_called_once_with("native-12", "serial", "r")
        p = self.poller()
        p.read_input_registers.side_effect = TimeoutError()
        bridge.DevicePoller._poll_cyntron_serial(p)
        p.pub.pub_control.assert_not_called()
        p.pub.pub_error.assert_called_once_with("native-12", "serial", "r")

    def test_hold_is_neither_a_serial_nor_an_error(self):
        p = self.poller()
        p.read_input_registers.side_effect = ScanHold()
        with self.assertRaises(ScanHold):
            bridge.DevicePoller._poll_cyntron_serial(p)
        self.assertEqual(p.pub.mock_calls, [])


class NativeSerialProfile(unittest.TestCase):
    # Old APP 1.0.12.40 pairs (observed); the reversed pairs model the .120 APP ABI.
    DUTS = ((11, 0xC35A, 235586394), (12, 0xD70A, 235591434))

    def load_poller(self, cfg):
        # Exercise the shipped YAML loader, fleet admission and real constructor.
        with tempfile.TemporaryDirectory() as work:
            path = Path(work) / "bridge.yaml"
            path.write_text(yaml.safe_dump({"devices": [cfg]}))
            with mock.patch.object(bridge, "CONFIG_PATH", path):
                devices = bridge.load_config()["devices"]
        pub = mock.Mock()
        prepared, refused = bridge.prepare_poller_registration(devices, pub)
        self.assertEqual(refused, [])
        return prepared[0][1], pub

    @staticmethod
    def device(addr, **opts):
        return dict(id=f"native-{addr}", type="mr02m", address=addr,
                    port="/dev/ttyTEST", baudrate=9600, stopbits=2,
                    fast_modbus=False, **opts)

    def test_orders_retain_both_assigned_serials_at_publication(self):
        for addr, low, sn in self.DUTS:
            for opts, pair in (({}, [low, 0x0E0A]),
                               ({"serial_word_order": "legacy-low-high"}, [low, 0x0E0A]),
                               ({"serial_word_order": "wb-high-low"}, [0x0E0A, low])):
                with self.subTest(addr=addr, opts=opts):
                    p, pub = self.load_poller(self.device(addr, expected_serial=sn, **opts))
                    with mock.patch.object(p, "read_input_registers", return_value=pair) as read:
                        p._poll_cyntron_serial()
                    read.assert_called_once_with(addr, 270, 2)
                    pub.pub_control.assert_called_once_with(p.device_id, "serial", str(sn))
                    pub.pub_error.assert_called_once_with(p.device_id, "serial", "")

    def test_invalid_or_unknown_configuration_marks_serial_stale_without_probing(self):
        for opts in ([{"serial_word_order": value} for value in (None, "unknown", "", "auto", True, {})]
                     + [{"expected_serial": value} for value in (None, True, 0, 0xffffffff, "235586394")]
                     + [{"serial_word_order": "wb-high-low"}]):
            with self.subTest(opts=opts):
                p, pub = self.load_poller(self.device(11, **opts))
                with mock.patch.object(p, "read_input_registers") as read:
                    p._poll_cyntron_serial()
                read.assert_not_called()
                pub.pub_control.assert_not_called()
                pub.pub_error.assert_called_once_with(p.device_id, "serial", "r")

    def test_pin_blocks_stale_order_or_foreign_dut_without_fallback_and_allows_recovery(self):
        addr, low, sn = self.DUTS[0]
        p, pub = self.load_poller(self.device(addr, serial_word_order="wb-high-low", expected_serial=sn))
        with mock.patch.object(p, "read_input_registers",
                               side_effect=([low, 0x0E0A], [0x0E0A, self.DUTS[1][1]], [0x0E0A, low])) as read:
            p._poll_cyntron_serial()
            p._poll_cyntron_serial()
            pub.pub_control.assert_not_called()
            self.assertEqual(pub.pub_error.call_args_list, [mock.call(p.device_id, "serial", "r")] * 2)
            p._poll_cyntron_serial()
        self.assertEqual(read.call_count, 3)
        pub.pub_control.assert_called_once_with(p.device_id, "serial", str(sn))
        self.assertEqual(pub.pub_error.call_args, mock.call(p.device_id, "serial", ""))

    def test_each_native_family_reaches_real_publisher_with_unsigned_decimal(self):
        # Fixture only, not a claim that every family has a high-first APP.
        # The Paho client's transport is a recorder, not a broker/PUBACK.
        for kind in ("mr02m", "dtv", "ce02m3", "led"):
            with self.subTest(kind=kind):
                cfg = self.device(12, serial_word_order="wb-high-low", expected_serial=4265597582)
                cfg.update(type=kind, id=f"fixture-{kind}")
                p, _ = self.load_poller(cfg)
                with mock.patch("bridge_mqtt.mqtt.Client") as client:
                    p.pub = bridge.MQTTPublisher({})
                    with mock.patch.object(p, "read_input_registers", return_value=[0xFE3F, 0xDA8E]):
                        p._poll_cyntron_serial()
                    client.return_value.publish.assert_called_once_with(
                        f"/devices/{p.device_id}/controls/serial", "4265597582", qos=1, retain=True)

    def test_bad_profile_does_not_stop_non_serial_diagnostics(self):
        p, pub = self.load_poller(self.device(11, serial_word_order="unknown"))
        with mock.patch.object(p, "_refresh_di_modes"), \
                mock.patch.object(p, "_sys_enabled", side_effect=lambda name: name in {"serial", "mcu_vdd"}), \
                mock.patch.object(p, "read_input_registers") as read, \
                mock.patch.object(p, "read_holding_registers", return_value=[330, 250]):
            p._poll_diag()
        read.assert_not_called()
        pub.pub_error.assert_any_call(p.device_id, "serial", "r")
        pub.pub_control.assert_called_once_with(p.device_id, "mcu_vdd", "3.3")


if __name__ == "__main__":
    unittest.main()

