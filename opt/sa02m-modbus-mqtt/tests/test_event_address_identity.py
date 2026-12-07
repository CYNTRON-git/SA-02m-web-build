"""No device with an ambiguous config route is registered; no foreign ACK."""
import unittest
from unittest import mock

from test_fmb_event_parsers import bridge, wb_record
from bridge_serial import _append_crc


class EventAddressIdentity(unittest.TestCase):
    def test_com_duplicate_blocks_both_rows_not_other_port(self):
        rows = [
            dict(id="left", type="dtv", port="/dev/COM2", address=12, baudrate=115200),
            dict(id="right", type="dtv", port="/dev/COM2", address="12", baudrate=19200),
            dict(id="other", type="dtv", port="/dev/COM3", address=12, baudrate=115200),
        ]
        admitted, refused = bridge.prepare_poller_registration(rows, mock.Mock())
        self.assertEqual(list(admitted), [2])
        self.assertEqual([x["reason"] for x in refused],
                         ["duplicate_modbus_address", "duplicate_modbus_address"])

    def test_gateway_duplicate_is_per_route_and_unit(self):
        def row(i, port, unit):
            return dict(id=i, type="dtv", transport="rtu_tcp", host="192.0.2.1",
                        tcp_port=port, address=unit)
        issues = bridge.bridge_bus.validate_devices([
            row("a", 4001, 12), row("b", 4001, 12),
            row("c", 4002, 12), row("d", 4001, 13)])
        self.assertEqual([x["id"] for x in issues], ["a", "b"])

    def test_foreign_data_does_not_dispatch_or_claim_ack(self):
        mgr = bridge.FastModbusEventPortManager("/dev/COM1", 115200)
        cb = mock.Mock()
        mgr.register_device(15, "known", [(bridge.FMB_EVT_DISCRETE, 18, 1)], cb)
        mgr._devices[15]["configured"] = True
        mgr._wb_frame_slaves[15] = True
        body = wb_record(2, 18, 1)

        def data(address, flag):
            return _append_crc(bytes([address, 0x46, 0x11, flag, 1, len(body)]) + body)

        link = mock.Mock(spec=["fmb_send_recv"])
        link.fmb_send_recv.side_effect = [data(16, 5), data(15, 7), b""]
        self.assertEqual(mgr._poll_once(link), (False, []))
        useful, events = mgr._poll_once(link)
        self.assertTrue(useful)
        self.assertEqual(events, [(15, bridge.FMB_EVT_DISCRETE, 18, 1)])
        for event in events:
            mgr._dispatch(*event)
        cb.assert_called_once_with(bridge.FMB_EVT_DISCRETE, 18, 1)
        mgr._poll_once(link)
        ack = [c.args[0][5:7] for c in link.fmb_send_recv.call_args_list]
        self.assertEqual(ack, [b"\x00\x00", b"\x00\x00", b"\x0f\x07"])


if __name__ == "__main__":
    unittest.main()
