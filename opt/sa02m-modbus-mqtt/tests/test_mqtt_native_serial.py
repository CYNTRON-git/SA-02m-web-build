"""Offline native serial diagnostics; no broker or Modbus device is opened."""
import unittest
from unittest import mock

from test_fmb_event_parsers import bridge
from bridge_serial import ScanHold


class NativeSerialDiagnostics(unittest.TestCase):
    def poller(self):
        return mock.Mock(address=12, device_id="native-12")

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


if __name__ == "__main__":
    unittest.main()

