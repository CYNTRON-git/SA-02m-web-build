"""Z-Wave Serial API and ZCL-independent integration tests."""
import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
from network import Refusal
from zwave_link import ACK, CAN, NAK, Serial, packet
from zwave_cc import decode
from zwave import Driver


class Wire(unittest.IsolatedAsyncioTestCase):
    async def test_serial_api_frame(self):
        self.assertEqual(packet(0x07), bytes.fromhex("01 03 00 07 fb"))
        self.assertEqual(packet(0x02), bytes.fromhex("01 03 00 02 fe"))

    async def test_partial_bad_and_unsolicited(self):
        events = []
        conn = Serial(lambda *args: events.append(args), lambda: None)
        transport = Stub(conn)
        msg = packet(4, bytes.fromhex("00 07 03 25 03 ff"))
        for b in msg:
            conn.data_received(bytes([b]))
        conn.data_received(msg[:-1] + b"\x01" + msg)
        self.assertEqual(transport.sent, [ACK, NAK, ACK])
        self.assertEqual(events, [(4, msg[4:-1])] * 2)

    async def test_cancel_never_retries(self):
        conn = Serial(lambda *_: None, lambda: None)
        t = Stub(conn)
        for signal in (NAK, CAN):
            t.answer = lambda _: conn.data_received(signal)
            with self.assertRaises(Refusal):
                await conn.call(0x13, b"test")
        self.assertEqual(t.sent, [packet(0x13, b"test")] * 2)


class Stub:
    def __init__(self, conn):
        self.sent = []
        self.answer = lambda _: None
        self.connected = True
        conn.connection_made(self)

    def close(self):
        self.connected = False

    def write(self, b):
        self.sent.append(b)
        if len(b) > 1:
            self.answer(b)


class Values(unittest.TestCase):
    def test_units(self):
        for data, result in (
            ("31 05 01 22 ff 9c", {"temperature": -10.0}),
            ("31 05 01 09 44", {"temperature": 20.0}),
            ("31 05 03 0a 07 d0", {"illuminance": 2000}),
            ("31 05 03 01 22", {}),
            ("31 05 05 01 43", {"humidity": 67}),
            ("31 05 05 01 7f", {}),
            ("31 05 08 22 03 f5", {"pressure": 101.3}),
            ("31 05 0f 0a 0c e4", {"voltage": 3.3}),
            ("31 05 04 02 00 64", {"electrical_power": 100}),
            ("32 02 01 42 05 6e", {"energy": 13.9}),
            ("32 02 01 12 00 69", {"electrical_power": 105}),
            ("32 02 81 02 00 e6", {"voltage": 230}),
            ("32 02 02 42 05 6e", {}),
            ("32 02 41 42 05 6e", {}),
            ("71 05 00 00 00 ff 07 08 00", {"occupancy": 1}),
            ("71 05 00 00 00 ff 07 00 01 08", {"occupancy": 0}),
            ("71 05 00 00 00 ff 06 17 00", {"contact": 0}),
            ("71 05 00 00 00 ff 05 01 00", {"leak": 1}),
            ("71 05 00 00 00 ff 01 02 00", {"smoke": 1}),
            ("71 05 00 00 00 ff 01 00 01", {}),
            ("71 05 00 00 00 ff 06 01 00", {}),
            ("80 03 ff", {}),
            ("80 03 00", {"battery": 0}),
            ("80 03 64", {"battery": 100}),
            ("25 03 fe", {}),
            ("26 03 63", {"brightness": 100, "power": 1}),
            ("26 03 00", {"brightness": 0, "power": 0}),
            ("31 05 01 44 ff", {}),
        ):
            self.assertEqual(decode(bytes.fromhex(data)), result, data)

    def test_nif_direction_and_short_frame(self):
        from zwave_cc import parse_nif
        self.assertIsNone(parse_nif(bytes.fromhex("02 05 01 10 01 25")))
        self.assertEqual(parse_nif(bytes.fromhex("02 08 01 10 01 25 f2 26 ef 31")), (16, 1, {37}))


def bitmask(numbers, length):
    b = bytearray(length)
    for n in numbers:
        b[(n - 1) // 8] |= 1 << ((n - 1) % 8)
    return bytes(b)


class Controller:
    """NCP fixture with a different node for every supported role."""

    def __init__(self):
        self.serial_id = bytes.fromhex("01 15 04 00 00 01")
        self.version = b"Z-Wave 6.81\x00\x01"
        self.chip = 5
        self.region = 7
        self.bridge = False
        self.identity = bytes.fromhex("ab 01 03 42 01")
        self.nodes = {1, 2, 4}
        self.power = 0
        self.level = 80
        self.commands = []
        self.access = []
        self.announce = False
        self.ignore = False
        self.tx_status = 0
        self.secondary = 0
        self.nif = {2: bytes.fromhex("03 10 01 25 72"), 4: bytes.fromhex("03 11 01 26"),
                    7: bytes.fromhex("03 10 01 25")}

    def pair(self, fn, token):
        msg = packet(fn, bytes([token, 1]))
        if self.announce:
            msg += packet(fn, bytes([token, 2]))
            if fn == 0x4A:
                body = bytes([token, 3, 7, len(self.nif[7])]) + self.nif[7]
                msg += packet(fn, body) + packet(fn, bytes([token, 5]))
            else:
                msg += packet(fn, bytes([token, 3, 2])) + packet(fn, bytes([token, 6]))
                self.nodes.discard(2)
        return msg

    def process(self, request):
        function, payload = request[3], request[4:-1]
        self.commands.append((function, payload))
        def reply(data):
            return ACK + packet(function, data, response=True)
        if function == 7:
            calls = [2, 7, 11, 0x15, 0x20, 0x4a, 0x4b, 0x60]
            calls.extend([0xa8, 0xa9] if self.bridge else [4, 0x13])
            return reply(b"\x05\x27" + self.serial_id + bitmask(calls, 32))
        if function == 0x15:
            return reply(self.version)
        if function == 0x20:
            return reply(self.identity)
        if function == 0x02:
            return reply(bytes([9, self.secondary, 29]) + bitmask(self.nodes, 29)
                         + bytes([self.chip, 0]))
        if function == 0x0B:
            return reply({b"\x01": b"\x01\x21", b"\x20": bytes([0x20,self.region])}[payload])
        if function == 0x60:
            number = payload[0]
            if number not in self.nif:
                return reply(b"\x01") + packet(0x49, b"\x81")
            body = self.nif[number]
            return reply(b"\x01") + packet(0x49, bytes([0x84, number, len(body)]) + body)
        if function in (0x4a, 0x4b):
            if payload[0] == 0xC1:
                return ACK + self.pair(function, payload[1])
            if payload[0] == 5 and payload[1] != 0:
                self.nodes.add(7)
                return ACK + packet(0x4a, bytes([payload[1], 6, 7]))
            if payload == b"\x05\x00":
                return ACK
            raise AssertionError(payload)
        if function in (0x13, 0xA9):
            if self.bridge:
                assert function == 0xA9 and payload[0:1] == self.identity[-1:]
                assert payload[-6:-1] == bytes.fromhex("25 00 00 00 00")
                payload = payload[1:-5] + payload[-1:]
            else:
                assert function == 0x13
            node, length = payload[:2]
            data = payload[2:-2]
            assert length == len(data) and payload[-2] == 0x25
            self.access.append((node, data))
            tx = reply(b"\x01") + packet(function, bytes([payload[-1], self.tx_status]))
            if self.tx_status:
                return tx
            if data[1] == 1:
                if not self.ignore:
                    if data[0] == 0x25:
                        self.power = data[2]
                    else:
                        self.level = data[2]
                return tx
            reports = {
                b"\x72\x04": b"\x72\x05\x00\x01\x00\x02\x00\x03",
                b"\x25\x02": bytes([0x25, 3, self.power]),
                b"\x26\x02": bytes([0x26, 3, self.level]),
            }
            rep = reports[data]
            if self.bridge:
                return tx + packet(0xA8, bytes([0, self.identity[-1], node, len(rep)]) + rep + b"\x00")
            return tx + packet(4, bytes([0, node, len(rep)]) + rep)
        raise AssertionError(f"unexpected NCP call {function:02x}")


class Integration(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.ncp = Controller()
        self.device = dict(id="a" * 16, port="ttyACM0", variant="uzb", stack="zwave", issue="")
        td = tempfile.TemporaryDirectory()
        self.addCleanup(td.cleanup)
        self.store = Path(td.name)
        self.events = []
        self.driver = Driver(lambda: self.events.append("changed"), lambda: self.events.append("lost"))
        self.addAsyncCleanup(self.driver.close)
        self.path = patch("zwave.stable_port", return_value="/dev/synthetic")
        self.path.start()
        self.addCleanup(self.path.stop)

    async def start(self, driver=None):
        async def connect(loop, build, path, speed, exclusive):
            self.assertEqual((speed, path, exclusive), (115200, "/dev/synthetic", True))
            conn = build()
            self.transport = Stub(conn)
            self.transport.answer = lambda data: loop.call_soon(conn.data_received, self.ncp.process(data))
            return self.transport, conn
        with patch("serialx.create_serial_connection", connect):
            await (driver or self.driver).open(self.device, self.store)

    async def action(self, op, **kw):
        await self.driver.command(dict(action=op, **kw))

    async def finish(self):
        await asyncio.wait_for(self.driver.job, 3)
        self.assertEqual(self.driver.status()["mode"], "")

    async def test_passive_start_scan_set_readback(self):
        await self.start()
        self.assertEqual([fn for fn, payload in self.ncp.commands], [7, 0x15, 0x20, 2, 11, 11])
        self.assertEqual([n["node"] for n in self.driver.status()["devices"]], [2, 4])
        self.assertIn("RF RU", self.driver.status()["info"])
        await self.action("scan")
        await self.finish()
        relay, dimmer = self.driver.status()["devices"]
        self.assertEqual(relay["values"]["power"], 0)
        self.assertEqual(relay["manufacturer"], "0x0001")
        self.assertEqual(dimmer["values"]["brightness"], 81)
        await self.action("set", id=relay["id"], control="power", value=1)
        self.assertEqual(self.ncp.access[-2:], [(2, b"\x25\x01\xff"), (2, b"\x25\x02")])
        await self.action("set", id=dimmer["id"], control="brightness", value=25)
        self.assertEqual(self.ncp.level, 25)
        self.ncp.ignore = True
        with self.assertRaisesRegex(Refusal, "failed"):
            await self.action("set", id=relay["id"], control="power", value=0)
        self.ncp.tx_status = 1
        with self.assertRaisesRegex(Refusal, "offline"):
            await self.action("set", id=relay["id"], control="power", value=0)

    async def test_never_treat_valve_or_motor_as_light(self):
        self.ncp.nif[2] = bytes.fromhex("03 10 06 25")
        self.ncp.nif[4] = bytes.fromhex("03 11 03 26")
        await self.start()
        await self.action("scan")
        await self.finish()
        for row in self.driver.status()["devices"]:
            self.assertEqual(row["controls"], [])
            with self.assertRaises(Refusal):
                await self.action("set", id=row["id"], control="power", value=1)
        self.assertFalse(self.ncp.access)

    async def test_prewrite_rejects_node_role_change(self):
        await self.start()
        await self.action("scan")
        await self.finish()
        row = self.driver.status()["devices"][0]
        self.ncp.nif[2] = bytes.fromhex("03 10 05 25")
        with self.assertRaises(Refusal):
            await self.action("set", id=row["id"], control="power", value=1)
        self.assertEqual(self.ncp.power, 0)

    async def test_controller_not_cloned(self):
        await self.start()
        initial = self.driver.status()["devices"][0]["id"]
        await self.driver.close()
        d = Driver(lambda: None, lambda: None)
        self.addAsyncCleanup(d.close)
        await self.start(d)
        self.assertEqual(d.status()["devices"][0]["id"], initial)
        self.ncp.identity = b"\x12\x11\x11\x11\x01"
        with self.assertRaisesRegex(Refusal, "mismatch"):
            await d.command({"action": "scan"})
        self.assertFalse(self.ncp.access)
        self.assertEqual(d.status()["devices"], [])

    async def test_identify_station(self):
        self.ncp.serial_id = bytes.fromhex("01 47 04 01 03 01")
        self.ncp.chip = 7
        self.device.update(port="ttyUSB3", variant="station")
        await self.start()
        self.assertTrue(self.driver.status()["can_include"])

    async def test_bridge_mode_on_z_station(self):
        self.ncp.serial_id = bytes.fromhex("01 47 04 01 03 01")
        self.ncp.chip = 7
        self.device.update(port="ttyUSB3", variant="station")
        self.ncp.version = b"Z-Wave 7.99\x00\x07"
        self.ncp.bridge = True
        await self.start()
        await self.action("scan")
        await self.finish()
        row = self.driver.status()["devices"][0]
        self.assertIn("Bridge", self.driver.status()["info"])
        self.assertEqual(row["values"]["power"], 0)
        await self.action("set", id=row["id"], control="power", value=1)
        posted = [frame for fn, frame in self.ncp.commands if fn == 0xA9]
        self.assertEqual(posted[-2][:-1], bytes.fromhex("01 02 03 25 01 ff 25 00 00 00 00"))
        self.assertEqual(posted[-1][:-1], bytes.fromhex("01 02 02 25 02 25 00 00 00 00"))
        self.assertFalse(any(fn == 0x13 for fn, data in self.ncp.commands))
        self.driver.link.data_received(packet(0xA8, bytes.fromhex("00 03 02 03 25 03 00 00")))
        self.assertEqual(self.driver.nodes[2].values["power"], 1)
        self.driver.link.data_received(packet(0xA8, bytes.fromhex("00 01 02 03 25 03 00 00")))
        self.assertEqual(self.driver.nodes[2].values["power"], 0)

    async def test_bridge_rejects_wrong_api_and_node_id_width(self):
        self.ncp.serial_id = bytes.fromhex("01 47 04 01 03 01")
        self.ncp.chip = 7
        self.device.update(port="ttyUSB3", variant="station")
        self.ncp.version = b"Z-Wave 7.99\x00\x07"
        with self.assertRaisesRegex(Refusal, "unsupported"):
            await self.start()
        d = Driver(lambda: None, lambda: None)
        self.addAsyncCleanup(d.close)
        self.ncp.identity = bytes.fromhex("ab 01 03 42 00 01")
        self.ncp.bridge = True
        with self.assertRaisesRegex(Refusal, "mismatch"):
            await self.start(d)
        self.assertFalse(self.ncp.access)

    async def test_deny_unknown_controller(self):
        self.ncp.serial_id = b"\x00" * 6
        with self.assertRaisesRegex(Refusal, "mismatch"):
            await self.start()
        self.assertEqual(len(self.ncp.commands), 1)
        self.assertFalse(self.transport.connected)

    async def test_no_hidden_bridge_switch(self):
        self.ncp.version = b"Z-Wave 7.90\x00\x07"
        with self.assertRaisesRegex(Refusal, "unsupported"):
            await self.start()
        self.assertEqual([fn for fn, _ in self.ncp.commands], [7, 0x15])

    async def test_secondary_read_only_network(self):
        self.ncp.secondary = 4
        await self.start()
        self.assertFalse(self.driver.status()["can_include"])
        for op in ("include", "exclude"):
            with self.assertRaisesRegex(Refusal, "unsupported"):
                await self.action(op)
        self.assertFalse(any(fn in (0x4A, 0x4B) for fn, _ in self.ncp.commands))

    async def test_secure_not_written(self):
        self.ncp.nif[2] += b"\x9f"
        await self.start()
        await self.action("scan")
        await self.finish()
        row = self.driver.status()["devices"][0]
        self.assertTrue(row["secure"])
        self.assertEqual(row["controls"], [])
        with self.assertRaises(Refusal):
            await self.action("set", id=row["id"], control="power", value=1)
        self.assertFalse(any(n == 2 for n, _ in self.ncp.access))

    async def test_include_then_exclude(self):
        self.ncp.announce = True
        await self.start()
        await self.action("include")
        await self.finish()
        self.assertEqual(self.driver.status()["result"], "included")
        self.assertEqual(list(self.driver.nodes), [2, 4, 7])
        self.assertIn((0x4A, b"\x05\x00"), self.ncp.commands)
        await self.action("exclude")
        await self.finish()
        self.assertEqual(self.driver.status()["result"], "excluded")
        self.assertEqual(list(self.driver.nodes), [4, 7])
        self.assertIn((0x4B, b"\x05\x00"), self.ncp.commands)

    async def test_no_reuse_after_changed_network_or_exclusion(self):
        await self.start()
        old = self.driver.nodes[2].uid
        self.ncp.nodes.discard(2)
        await self.action("scan")
        await self.finish()
        self.ncp.nodes.add(2)
        await self.action("scan")
        await self.finish()
        self.assertNotEqual(self.driver.nodes[2].uid, old)
        with self.assertRaisesRegex(Refusal, "offline"):
            await self.action("set", id=old, control="power", value=1)

    async def test_resume_requires_same_identity_region_and_topology(self):
        self.device.update(persistent=True)
        await self.start()
        self.assertIsNone(self.driver.job)
        await self.action("scan")
        await self.finish()
        await self.driver.close()
        d = Driver(lambda: None, lambda: None)
        self.addAsyncCleanup(d.close)
        await self.start(d)
        await asyncio.wait_for(d.job, 3)
        self.assertEqual(d.status()["result"], "done")
        await d.close()
        for change in ("region", "nodes", "network", "volatile"):
            with self.subTest(change=change):
                if change == "region":
                    self.ncp.region = 0
                elif change == "nodes":
                    self.ncp.nodes.add(7)
                elif change == "network":
                    self.ncp.identity = b"\x01\x02\x03\x04\x01"
                else:
                    self.device.update(persistent=False)
                client = Driver(lambda: None, lambda: None)
                self.addAsyncCleanup(client.close)
                await self.start(client)
                self.assertIsNone(client.job)
                await client.command({"action": "scan"})
                await client.job
                await client.close()

    async def test_unknown_region_blocks_resume(self):
        self.ncp.region = 0xFE
        self.device["persistent"] = True
        await self.start()
        await self.action("scan")
        await self.finish()
        await self.driver.close()
        other = Driver(lambda: None, lambda: None)
        self.addAsyncCleanup(other.close)
        await self.start(other)
        self.assertIsNone(other.job)
        self.assertIn("RF ?", other.info)

    async def test_inclusion_deadline_actually_stops_controller(self):
        await self.start()
        with patch("zwave.WINDOW", 0.1):
            await self.action("include")
            await self.finish()
        self.assertEqual(self.driver.status()["result"], "timeout")
        self.assertIn((0x4A, b"\x05\x00"), self.ncp.commands)

    async def test_security_abort(self):
        self.ncp.announce = True
        self.ncp.nif[7] += b"\x98"
        await self.start()
        await self.action("include")
        await self.finish()
        self.assertEqual(self.driver.status()["result"], "secure")
        self.assertIn((0x4A, b"\x05\x00"), self.ncp.commands)
        self.assertEqual(self.ncp.access, [])

    async def test_cancel_and_disconnect(self):
        await self.start()
        for op in ("exclude", "include"):
            await self.action(op)
            await asyncio.sleep(0.05)
            with self.assertRaisesRegex(Refusal, "busy"):
                await self.action("scan")
            if op == "exclude":
                await self.action("cancel")
            else:
                await self.driver.close()
            self.assertIn((0x4B if op == "exclude" else 0x4A, b"\x05\x00"), self.ncp.commands)
        self.assertFalse(self.transport.connected)

    async def test_passive_report_integrity(self):
        await self.start()
        await self.action("scan")
        await self.finish()
        node = self.driver.nodes[2]
        for case in ("40 02 03 25 03 ff", "00 02 06 25 03 ff", "00 04 03 25 03 ff"):
            self.driver.link.data_received(packet(4, bytes.fromhex(case)))
        self.assertEqual(node.values["power"], 0)
        self.driver.link.data_received(packet(4, bytes.fromhex("00 02 03 25 03 ff")))
        self.assertEqual(node.values["power"], 1)


class VirtualPort(unittest.IsolatedAsyncioTestCase):
    async def test_real_serialx_pty(self):
        await self._roundtrip(False)

    async def test_real_serialx_bridge_pty(self):
        await self._roundtrip(True)

    async def _roundtrip(self, bridge):
        import os
        import pty
        import tty
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        tty.setraw(slave)
        path = os.ttyname(slave)
        loop = asyncio.get_running_loop()
        buf = bytearray()
        controller = Controller()
        if bridge:
            controller.bridge = True
            controller.version = b"Z-Wave 7.99\x00\x07"
            controller.chip = 7
            controller.serial_id = bytes.fromhex("01 47 04 01 03 01")
        observed = []
        def peer():
            buf.extend(os.read(master, 1024))
            while buf:
                if buf[0] != 1:
                    buf.pop(0)
                    continue
                if len(buf) < 2 or len(buf) < buf[1] + 2:
                    return
                request = bytes(buf[:2 + buf[1]])
                del buf[:len(request)]
                observed.append(request)
                os.write(master, controller.process(request))
        driver = Driver(lambda: None, lambda: None)
        loop.add_reader(master, peer)
        try:
            with tempfile.TemporaryDirectory() as tmp, patch("zwave.stable_port", return_value=path):
                variant = "station" if bridge else "uzb"
                await driver.open(dict(id="0" * 16, stack="zwave", variant=variant), Path(tmp))
                await driver.command(dict(action="scan"))
                await asyncio.wait_for(driver.job, 6)
                relay = driver.status()["devices"][0]
                self.assertEqual(relay["values"]["power"], 0)
                await driver.command(dict(action="set", id=relay["id"], control="power", value=1))
                self.assertEqual(driver.status()["devices"][0]["values"]["power"], 1)
                self.assertEqual(observed[0], bytes.fromhex("01 03 00 07 fb"))
                self.assertTrue(all(msg[2] == 0 for msg in observed))
        finally:
            await driver.close()
            loop.remove_reader(master)
