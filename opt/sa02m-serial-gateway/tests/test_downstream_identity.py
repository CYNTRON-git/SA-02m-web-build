"""Gateway transports preserve the wire SN; status observes, not identifies a model."""
import asyncio
from pathlib import Path
import sys
import threading
from unittest.mock import patch
from types import SimpleNamespace
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import serial_gateway as sg  # noqa: E402


SN = 0xFEFF0001


def scan(outer, sub=1):
    return sg._append_crc(bytes((0xFD, outer, sub)))


def scan_reply(outer, sn=SN, unit=6):
    return sg._append_crc(bytes((0xFD, outer, 3)) + sn.to_bytes(4, "big") + bytes((unit,)))


class GatewayDownstreamIdentityTests(unittest.TestCase):
    def test_fragmented_legacy_echo_arbitration_and_payload(self):
        request = scan(0x60)
        response = scan_reply(0x60)
        self.assertIsNone(sg._extract_rtu_response(request, request))
        self.assertIsNone(sg._extract_rtu_response(request, request + b"\xff" * 8 + response[:7]))
        self.assertEqual(sg._extract_rtu_response(request, request + b"\xff" * 8 + response), response)
        self.assertIsNone(sg._extract_rtu_response(request, request + scan_reply(0x46)))
        self.assertEqual(sg._extract_rtu_response(request, request + scan(0x60, sub=4)), scan(0x60, sub=4))

    def test_scan_waits_past_generic_silence_between_echo_and_reply(self):
        request, response = scan(0x60), scan_reply(0x60)
        clock = [0.0]
        chunks = [request, b"\xff" * 6 + response]
        written = []

        class FakeSerial:
            is_open = True
            reset_input_buffer = flush = lambda self: None

            def write(self, data):
                written.append(data)

            @property
            def in_waiting(self):
                if len(chunks) == 1 and clock[0] < 0.075:
                    return 0
                return len(chunks[0]) if chunks else 0

            def read(self, _count):
                return chunks.pop(0)

        worker = sg.SerialWorker.__new__(sg.SerialWorker)
        worker._ser, worker._cfg, worker._def_baud = FakeSerial(), {"baudrate": 9600}, 9600
        worker._lock, worker._gap = threading.Lock(), 0.0

        def sleep(seconds):
            clock[0] += seconds

        with patch.object(sg.time, "monotonic", side_effect=lambda: clock[0]), patch.object(sg.time, "sleep", side_effect=sleep):
            self.assertEqual(worker.exchange(request, response_timeout=0.1), response)
        self.assertEqual(written, [request])

    def test_status_uses_verified_response_does_not_guess_from_registers(self):
        stats = sg.PortStats()
        request = scan(0x60)
        response = scan_reply(0x60)
        for not_identity in (
            request, scan(0x60, sub=4), response[:-1],
            scan_reply(0x46), scan_reply(0x60, sn=0),
            scan_reply(0x60, sn=0xFFFFFFFF), scan_reply(0x60, unit=0),
            response[:-1] + bytes((response[-1] ^ 1,)),
        ):
            stats.observe_downstream_identity(request, not_identity)
            self.assertNotIn("last_downstream_identity", stats.to_dict())
        stats.observe_downstream_identity(request, b"\xff\xff" + response)
        result = stats.to_dict()["last_downstream_identity"]
        self.assertEqual(result["serial"], SN)
        self.assertEqual(result["serial_decimal"], str(SN))
        self.assertEqual(result["serial_hex"], "0xFEFF0001")
        self.assertEqual(result["unit"], 6)
        self.assertEqual(result["outer_fc"], 0x60)
        self.assertNotIn("ip", result)
        self.assertNotIn("model", result)

    def test_legacy_serial_read_allowed_but_write_still_not_framed(self):
        head = b"\xfd\x60\x08" + SN.to_bytes(4, "big")
        good = sg._append_crc(head + b"\x03\x01\x0e\x00\x02")
        self.assertEqual(sg._rtu_request_length(good), len(good))
        write = sg._append_crc(head + b"\x06\x01\x0e\x00\x02")
        with self.assertRaises(sg.RtuFramingError):
            sg._rtu_request_length(write)
        with self.assertRaises(sg.RtuFramingError):
            sg._rtu_request_length(sg._append_crc(b"\xfd\x46\x60"))


class Writer:
    def __init__(self):
        self.frames = []

    def write(self, data):
        self.frames.append(data)

    async def drain(self):
        pass

    def close(self):
        pass

    async def wait_closed(self):
        pass

    def get_extra_info(self, name):
        return ("127.0.0.1", 23000) if name == "peername" else None


class GatewayRoutesIdentityTests(unittest.IsolatedAsyncioTestCase):
    async def test_mbap_and_raw_rtu_paths_forward_identical_full_serial(self):
        for Gateway, mbap in ((sg.ModbusTcpGateway, True), (sg.RtuOverTcpGateway, False)):
            for outer in (0x46, 0x60):
                with self.subTest(route=Gateway.__name__, outer=outer):
                    request, response = scan(outer), scan_reply(outer)
                    stats = sg.PortStats()
                    def exchange(req, _timeout):
                        self.assertEqual(req, request)
                        return response

                    gw = Gateway("COM1", {"bind": "127.0.0.1"}, SimpleNamespace(exchange=exchange), stats, None)
                    async def inline(fn, *args):
                        return fn(*args)

                    gw._io = inline
                    reader, writer = asyncio.StreamReader(), Writer()
                    if mbap:
                        reader.feed_data(sg._build_mbap_response(5, request[0], request[1:-2]))
                    else:
                        reader.feed_data(request)
                    reader.feed_eof()
                    await gw._handle_client(reader, writer)
                    if mbap:
                        length = int.from_bytes(writer.frames[0][4:6], "big")
                        self.assertEqual(length, len(response) - 2)
                        self.assertEqual(writer.frames[0][6:], response[:-2])
                    else:
                        self.assertEqual(writer.frames, [response])
                    self.assertEqual(stats.to_dict()["last_downstream_identity"]["serial"], SN)

    async def test_pipelined_modern_and_legacy_requests_have_separate_boundaries(self):
        reader = asyncio.StreamReader()
        first, second = scan(0x60), scan(0x46, sub=2)
        reader.feed_data(first + second)
        reader.feed_eof()
        self.assertEqual(await sg._read_rtu_request(reader), first)
        self.assertEqual(await sg._read_rtu_request(reader), second)
