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

    def test_native_address_reset_requires_fresh_input_match_for_both_app_word_orders(self):
        sn = 0x80FF0001
        device = {"address": 12, "serial": sn, "signature": "12AI", "serial_state": "input_match"}
        h_wb = bytes.fromhex("80 FF 00 01")
        i_native = bytes.fromhex("00 01 80 FF")
        sig = bytes.fromhex("00 31 00 32 00 41 00 49").ljust(2 * runner.fp.REG_SIGNATURE_COUNT, bytes((0,)))
        for holding, inputs, ok in (
            (h_wb, i_native, True), (i_native, i_native, True),
            (h_wb, bytes.fromhex("00 02 80 FF"), False),
            (i_native, None, False), (h_wb, h_wb, False),
            (h_wb, bytes.fromhex("FF FF FF FF"), False),
            (bytes.fromhex("80 FE 00 01"), i_native, False),
        ):
            with self.subTest(holding=holding.hex(), inputs=inputs, ok=ok):
                frames = []
                def reply(request):
                    fc, reg = request[1], int.from_bytes(request[2:4], "big")
                    frames.append((fc, reg))
                    if (fc, reg) == (3, 270):
                        data = holding
                    elif (fc, reg) == (4, 270):
                        if inputs is None:
                            return None
                        data = inputs
                    elif (fc, reg) == (3, 290):
                        data = sig
                    elif (fc, reg) == (16, 129):
                        data = None
                    else:
                        raise AssertionError((fc, reg))
                    response = (request[:6] if data is None else
                                bytes((request[0], fc, len(data))) + data)
                    return response + modbus_rtu.crc16_modbus(response).to_bytes(2, "little")
                flasher = runner.fp.FlasherProtocol(reply)
                cancel = mock.Mock()
                cancel.is_set.return_value = False
                with mock.patch.object(runner, "_make_flasher", return_value=(flasher, mock.Mock())):
                    identity, error = runner._enter_bootloader_on_line(
                        "fixture-only", device, cancel, mock.Mock(), 9600, "N", 1,
                        is_wb_firmware=False, use_fast_modbus=False, image_family="MR-02m")
                if ok:
                    self.assertIsNone(error)
                    self.assertEqual(identity, (sn, "MR-02m"))
                    self.assertEqual(frames, [(3, 270), (4, 270), (3, 290), (16, 129)])
                else:
                    self.assertIsNotNone(error)
                    self.assertEqual(frames, [(3, 270), (4, 270)])

    def test_bootloader_phase_never_reads_input_or_swaps_to_fit_selected_identity(self):
        sn = 0x80FF0001
        device = {"serial": sn, "serial_state": "input_match", "signature": "12AI"}
        f = mock.Mock()
        sig = bytes.fromhex("00 31 00 32 00 41 00 49").ljust(2 * runner.fp.REG_SIGNATURE_COUNT, bytes((0,)))
        for payload, good in ((bytes.fromhex("00 01 80 FF"), True),
                              (bytes.fromhex("80 FF 00 01"), False)):
            with self.subTest(good=good):
                f.reset_mock()
                f.read_holding_registers.side_effect = [(payload, None), (sig, None)]
                identity, error = runner._confirm_flash_identity(
                    f, device, 247, False, image_family="MR-02m", prior=(sn, "MR-02m"))
                self.assertEqual(identity is not None, good)
                self.assertEqual(error is None, good)
                f.read_input_registers.assert_not_called()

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
