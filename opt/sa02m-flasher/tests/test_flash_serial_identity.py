"""Offline regression for register word order and firmware route identity."""
import unittest
from unittest import mock

from sa02m_flasher import modbus_io, modbus_rtu, runner


class FlashSerialIdentity(unittest.TestCase):
    def test_rtu_low_word_is_always_first_in_supported_register_map(self):
        self.assertEqual(modbus_io.uint32_from_modbus_reg_pair_be(
            bytes.fromhex("00 01 80 FF")), 0x80FF0001)
        self.assertEqual(modbus_io.uint32_from_modbus_reg_pair_be(
            bytes.fromhex("AF 69 00 05")), 0x0005AF69)

    def test_by_serial_frame_validates_full_uint32_not_only_low_28_bits(self):
        sn = 0xF1FF0001
        req = modbus_rtu.build_fast_modbus_request(sn, bytes.fromhex("03 01 0E 00 02"))
        self.assertEqual(req[:7], bytes.fromhex("FD 46 08 F1 FF 00 01"))
        reply = bytes.fromhex("FD 46 09 F1 FF 00 01 03 04 00 01 F1 FF")
        reply += modbus_rtu.crc16_modbus(reply).to_bytes(2, "little")
        accepted, _, err = modbus_rtu.parse_fast_modbus_response(reply, expected_serial=sn)
        self.assertIsNone(err)
        self.assertEqual(accepted, sn)
        self.assertIsNotNone(modbus_rtu.parse_fast_modbus_response(
            reply, expected_serial=0x01FF0001)[2])

    def test_address_only_update_with_collision_stops_before_reset_or_uart(self):
        with mock.patch.object(runner, "_enter_bootloader_from_application_line",
                               return_value=(None, "unexpected reset")) as enter, \
                mock.patch.object(runner, "_open_bootloader_serial") as serial:
            error = runner._run_bootloader_flash_session(
                "/dev/COM1", {"address": 12, "serial": 0x80FF0001}, mock.Mock(),
                mock.Mock(), mock.Mock(), use_fast_modbus=False, is_wb_firmware=True,
                is_bootloader_firmware=False, duplicate_on_line=True, recovery=False,
                image=b"", file_signature="", image_family=None)
        self.assertIn("заблокировано", error)
        enter.assert_not_called()
        serial.assert_not_called()


if __name__ == "__main__":
    unittest.main()
