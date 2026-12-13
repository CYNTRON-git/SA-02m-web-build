"""Offline MQTT scanner regression tests; never opens COM or a gateway."""
import importlib.util
from pathlib import Path
import unittest
from unittest import mock

path = Path(__file__).resolve().parents[1] / "mqtt_bus_scan.py"
spec = importlib.util.spec_from_file_location("mqtt_bus_scan_fast_test", path)
scan = importlib.util.module_from_spec(spec)
spec.loader.exec_module(scan)


def frame(fc, sub, payload=b""):
    body = bytes([0xFD, fc, sub]) + payload
    return body + scan.crc16(body).to_bytes(2, "little")


class Wire:
    def __init__(self, replies, cancel=False):
        self.replies = iter(replies)
        self.writes = []
        self.pending = iter(())
        self.cancel = cancel

    def reset_input_buffer(self):
        pass

    def write(self, data):
        self.writes.append(data)
        self.pending = iter(next(self.replies))

    def read(self, _n):
        if self.cancel:
            scan._cancel_scan(None, None)
        return next(self.pending, b"")

    def close(self):
        pass


class FastScanTest(unittest.TestCase):
    def setUp(self):
        scan._cancelled = False
        self.addCleanup(setattr, scan, "_cancelled", False)

    def gateway(self, wire, **kwargs):
        with mock.patch.object(scan, "RtuTcpLink", return_value=wire), \
                mock.patch.object(scan, "_scan_row", side_effect=lambda _, addr, **kw: {"addr": addr}), \
                mock.patch.object(scan.time, "sleep"):
            return scan._scan_gateway("192.0.2.1", 4001, 32, phase="fast", **kwargs)

    def test_fragmented_frames_and_real_terminal(self):
        payload = bytes.fromhex("00 01 ff 37 0c")
        hit = frame(0x46, 3, payload)
        end = bytes.fromhex("fd 46 04 d3 93")
        for cut in range(1, len(hit)):
            with self.subTest(offset=cut):
                wire = Wire([[b"\xff\xff", hit[:cut], b"", hit[cut:]], [end[:3], end[3:]]])
                result = self.gateway(wire)
                self.assertEqual({"profile": "modern", "status": "complete", "hits": 1},
                                 result["fast_scan"])
                self.assertEqual([{"addr": 12, "fast_serial": 0x0001FF37,
                                   "fast_serial_profile": "modern"}], result["devices"])
                self.assertEqual([b"\xfd\x46\x01", b"\xfd\x46\x02"],
                                 [pkt[:3] for pkt in wire.writes])
        wire = Wire([[hit], [end]])
        self.assertEqual(scan.fast_scan_fmb(wire)[0]["serial"], 0x0001FF37)

    def test_empty_legacy_explicit(self):
        wire = Wire([[frame(0x60, 4)]])
        with mock.patch.object(scan, "poll_lease") as lease, \
                mock.patch.object(scan, "params_path_ok", return_value=True), \
                mock.patch.object(scan, "load_params", return_value={
                    "via": "gateway", "host": "192.0.2.1", "tcp_port": 4001,
                    "phase": "fast", "fast_profile": "legacy"
                }), mock.patch.object(scan.sys, "argv", ["scan", "/tmp/sa02m-mqttscan.abc123"]), \
                mock.patch.object(scan, "_write_json") as output, \
                mock.patch.object(scan, "RtuTcpLink", return_value=wire):
            scan.main()
        done = output.call_args.args[0]
        self.assertEqual(done["event"], "done")
        self.assertEqual({"profile": "legacy", "status": "empty", "hits": 0},
                         done["fast_scan"])
        self.assertEqual([b"\xfd\x60\x01"], [pkt[:3] for pkt in wire.writes])
        lease.return_value.__exit__.assert_called_once()

    def test_modern_and_legacy_publish_same_exact_full_wire_serial(self):
        for profile, fc in (("modern", 0x46), ("legacy", 0x60)):
            events = []
            payload = bytes.fromhex("80 ff 00 01 0c")
            result = self.gateway(Wire([[frame(fc, 3, payload)], [frame(fc, 4)]]),
                                  fast_profile=profile, emit=events.append)
            row = {"addr": 12, "fast_serial": 0x80FF0001, "fast_serial_profile": profile}
            self.assertEqual(result["devices"], [row])
            self.assertEqual(events[0]["device"], row)

    def test_silence_not_protocol_empty(self):
        result = self.gateway(Wire([[b"\xff"]]))
        self.assertEqual(result["fast_scan"]["status"], "timeout")
        self.assertEqual(result["fast_scan"]["reason"], "no_response")

    def test_partial_keeps_hit_and_reason(self):
        hit = frame(0x46, 3, bytes.fromhex("00 01 eb 37 0c"))
        for chunks, reason in (([], "no_response"), ([b"\xfd\x46"], "truncated_frame"),
                               ([b"\xfd\x46\x04\x00\x00"], "crc"),
                               ([frame(0x60, 4)], "unexpected_frame"),
                               ([hit], "repeated_identity")):
            with self.subTest(reason=reason):
                result = self.gateway(Wire([[hit], chunks]))
                self.assertEqual(result["fast_scan"]["status"], "partial")
                self.assertEqual(result["fast_scan"]["reason"], reason)
                self.assertEqual(result["devices"], [{"addr": 12, "fast_serial": 0x0001EB37,
                                                      "fast_serial_profile": "modern"}])

    def test_duplicate_address_keeps_serials_but_never_probes_or_emits_address(self):
        def hit(sn, addr):
            return frame(0x46, 3, sn.to_bytes(4, "big") + bytes([addr]))

        for terminal in ([frame(0x46, 4)], [b"\xfd\x46"]):
            with self.subTest(terminal=terminal):
                wire = Wire([[hit(0x0001FF37, 12)], [hit(0xffffffff, 12)],
                             [hit(5, 15)], terminal])
                events = []
                with mock.patch.object(scan, "RtuTcpLink", return_value=wire), \
                        mock.patch.object(scan, "_scan_row", side_effect=lambda _, addr, **kw: {"addr": addr}) as identify, \
                        mock.patch.object(scan, "gateway_std_scan") as std, \
                        mock.patch.object(scan.time, "sleep"):
                    result = scan._scan_gateway("192.0.2.1", 4001, 32, emit=events.append)
                identify.assert_called_once()
                self.assertEqual(identify.call_args.args[1], 15)
                self.assertEqual(std.call_args.kwargs["skip"], {12, 15})
                self.assertEqual(result["fast_scan"]["address_conflicts"],
                                 [{"addr": 12, "serials": [0x0001FF37, 0xffffffff]}])
                row = {"addr": 15, "fast_serial": 5, "fast_serial_profile": "modern"}
                self.assertEqual(result["devices"], [row])
                self.assertEqual(events, [{"event": "device", "device": row, "phase": "fast"}])

    def test_cancellation_stops_requests(self):
        wire = Wire([[b""]], cancel=True)
        result = self.gateway(wire)
        self.assertEqual(result["fast_scan"]["status"], "cancelled")
        self.assertTrue(result["cancelled"])
        self.assertEqual(len(wire.writes), 1)


if __name__ == "__main__":
    unittest.main()
