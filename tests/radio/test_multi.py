"""USB role separation, explicit ownership and endpoint projection."""
import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
import discovery
from service import Radio


class Profiles(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def usb(self, ids, model, manufacturer, serial="ABCDEF0123", path="1-2"):
        node = self.root / path
        node.mkdir()
        vid, pid = ids.split(":")
        for name, value in dict(product=model, manufacturer=manufacturer, serial=serial,
                                idVendor=vid, idProduct=pid, devnum="28").items():
            (node / name).write_text(value)
        return node

    def test_mg24_has_one_uart_and_keeps_installed_zigbee_database(self):
        self.usb("10c4:ea60", "SONOFF Dongle Plus MG24", "SONOFF")
        with patch.object(discovery, "interfaces", return_value={0: ("ttyUSB2", "")}):
            zb, ot = discovery.scan(self.root)
        legacy = discovery.digest("10c4/ea60/sonoff/sonoff dongle plus mg24/ABCDEF0123")
        self.assertEqual(zb["id"], legacy)
        self.assertNotEqual(ot["id"], legacy)
        self.assertEqual(zb["resource"], ot["resource"])
        self.assertEqual(ot["stack"], "otrcp")
        self.assertTrue(ot["confirm"])

    def test_station_never_uses_sort_order(self):
        self.usb("10c4:ea70", "CP2105 Dual USB to UART Bridge Controller", "Silicon Labs")
        with patch.object(discovery, "interfaces", return_value={
                1: ("ttyUSB0", ""), 0: ("ttyUSB9", "")}):
            adapters = {d["stack"]: d for d in discovery.scan(self.root)}
        self.assertEqual(adapters["zwave"]["port"], "ttyUSB9")
        self.assertEqual(adapters["ember"]["port"], "ttyUSB0")
        self.assertEqual(adapters["otrcp"]["resource"], adapters["ember"]["resource"])
        self.assertNotEqual(adapters["zwave"]["resource"], adapters["ember"]["resource"])
        self.assertEqual(len({d["id"] for d in adapters.values()}), len(adapters))

    def test_nordic_dfu_and_unclassified(self):
        self.usb("1915:521f", "Open DFU Bootloader", "Nordic Semiconductor")
        self.usb("2fe3:0001", "CDC ACM serial", "ZEPHYR", path="1-3")
        rows = discovery.scan(self.root)
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["issue"], "dfu")

    def test_thread_interface(self):
        self.usb("1915:cafe", "nRF528xx OpenThread Device", "Nordic Semiconductor")
        for title, expected in (("OpenThread:CLI", "otcli"),
                                ("ThreadGroup:Spinel:RCP", "otrcp"),
                                ("ThreadGroup:Spinel:NCP", "unknown")):
            with patch.object(discovery, "interfaces", return_value={0: ("ttyACM3", title)}):
                row, = discovery.scan(self.root)
                self.assertEqual(row["stack"], expected)
                self.assertEqual(bool(row["issue"]), expected == "unknown")

    def test_zypher_and_asus(self):
        self.usb("2fe3:0001", "Zigbee NCP", "ZEPHYR")
        self.usb("0b05:190e", "ASUS USB-BT500", "Realtek", "", "2-2")
        with patch.object(discovery, "hci_ports", return_value=["hci3"]):
            zb, bt, mesh = discovery.scan(self.root)
        self.assertEqual(bt["resource"], mesh["resource"])
        self.assertNotEqual(bt["id"], mesh["id"])
        self.assertEqual(zb["stack"], "zboss")
        self.assertEqual(bt["port"], "hci3")
        self.assertEqual(bt["protocol"], "ble")


def profile(kind, uid, bus, generation="41", persistent=True):
    variant = {"zigbee": "station", "zwave": "station", "thread": "station", "ble": "bt500"}[kind]
    return dict(id=uid * 16, protocol=kind, stack={"zigbee": "ember", "zwave": "zwave",
                "thread": "otrcp", "ble": "bluez"}[kind], port="hci0" if kind == "ble" else "ttyUSB1",
                issue="", name=kind, driver="usb", variant=variant, unit=variant, generation=generation,
                persistent=persistent, interface=int(bus == "B"), resource=bus, confirm=kind != "ble")


class Driver:
    def __init__(self, changed, lost):
        self.changed, self.lost = changed, lost
        self.commands = []
        self.saved = False

    async def open(self, adapter, directory):
        self.protocol = adapter["protocol"]
        self.closed = False

    def status(self):
        if self.protocol == "thread":
            return {"devices": []}
        ble = self.protocol == "ble"
        tag = "humidity" if ble else "power"
        return {"devices": [{"id": ("ble_" if ble else "zw_") + "0000000000000001_1",
                             "online": True, "name": "Sample", "model": "Fixture",
                             "controls": [tag], "values": {tag: 1}, "observed": {tag: 1},
                             "saved": self.saved or not ble, "last_seen": 1}]}

    async def command(self, data):
        self.commands.append(data)
        self.saved = data["action"] == "save"

    async def close(self):
        self.closed = True


class Multiplex(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from hub import Hub
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.folder = Path(self.tmp.name)
        self.usb = [profile("zwave", "a", "A"), profile("zigbee", "b", "B"),
                    profile("thread", "c", "B"), profile("ble", "d", "C")]
        self.hub = Hub(self.folder, self.folder, lambda: self.usb[:], drivers=lambda protocol: Driver)
        self.addAsyncCleanup(self.hub.shutdown)
        await self.tick()

    async def tick(self):
        await self.hub.maintain()
        for slot in self.hub.slots.values():
            if slot.opening:
                await asyncio.wait({slot.opening}, timeout=2)
        await self.hub.maintain()
        self.hub.flush()

    async def start(self, protocol, letter):
        result = await self.hub.dispatch({"protocol": protocol, "action": "start",
                                          "adapter": letter*16, "generation": "41", "confirmed": True})
        self.assertEqual(result, {"ok": True})
        await self.tick()
        self.assertTrue(self.hub.slots[protocol].online)

    def home(self):
        return json.loads(self.hub.home.read_text())["devices"]

    async def test_change_of_zwave_owner_fails_closed_in_both_directions(self):
        import zwave_js
        slot = self.hub.slots["zwave"]
        with patch.object(zwave_js, "configured", return_value=False) as configured:
            await self.start("zwave", "a")
            classic = slot.owner
            configured.return_value = True
            await self.tick()
            self.assertTrue(classic.closed)
            self.assertIsNone(slot.owner)
            self.assertEqual(slot.error, "mismatch")
            req = dict(protocol="zwave", action="start", adapter="a"*16,
                       confirmed=True, generation="41")
            self.assertFalse((await self.hub.dispatch(req))["ok"])
            with patch.object(zwave_js, "Driver", Driver):
                self.assertTrue((await self.hub.dispatch(dict(req, backend="zwave-js")))["ok"])
                await self.tick()
                secure = slot.owner
                self.assertTrue(slot.online)
                configured.return_value = False
                await self.tick()
                self.assertTrue(secure.closed)
                self.assertIsNone(slot.owner)
                self.assertEqual(slot.error, "mismatch")
                self.assertEqual(slot.backend, "zwave-js")

    async def test_thread_host_blocks_ember_after_panel_disconnect(self):
        await self.start("zwave", "a")
        self.assertIsNotNone(self.hub.allowed("zigbee", "b"*16))
        with patch("hub.host_claim", return_value="c"*16):
            self.assertIsNone(self.hub.allowed("zigbee", "b"*16))
            self.assertIsNotNone(self.hub.allowed("thread", "c"*16))
        self.assertIsNotNone(self.hub.allowed("zigbee", "b"*16))

    async def test_dual_interfaces_and_collision(self):
        self.assertEqual(self.hub.zigbee()[0]["issue"], "verify_station")
        await self.start("zwave", "a")
        self.assertEqual(self.hub.zigbee()[0]["issue"], "")
        await self.start("thread", "c")
        self.assertEqual(self.hub.zigbee()[0]["issue"], "busy")
        result = await self.hub.dispatch(dict(action="start", adapter="b"*16, confirmed=True))
        self.assertFalse(result["ok"])
        self.assertTrue(self.hub.slots["zwave"].online)
        await self.hub.dispatch(dict(protocol="thread", action="stop", adapter="c"*16))
        self.assertEqual(self.hub.zigbee()[0]["issue"], "")

    async def test_filter_and_private_commands(self):
        await self.start("ble", "d")
        await self.start("zwave", "a")
        self.assertEqual(len(self.home()), 1)
        key = "ble_0000000000000001_1"
        self.assertTrue((await self.hub.dispatch(dict(protocol="ble", action="save", adapter="d"*16,
                                                       id=key)))["ok"])
        self.assertEqual(len(self.home()), 2)
        command = dict(action="set", id="zw_0000000000000001_1", control="power", value=1)
        self.assertTrue((await self.hub.mqtt_dispatch(command))["ok"])
        self.assertEqual(self.hub.slots["zwave"].owner.commands, [command])
        self.usb.pop()
        await self.tick()
        self.assertTrue(self.hub.slots["zwave"].online)
        self.assertFalse(next(d for d in self.home() if d["id"] == key)["online"])

    async def test_reject_implicit_and_stale_actions(self):
        for body in (dict(action="include", adapter="a"*16), dict(action="start", adapter="a"*16),
                     dict(action="start", adapter="b"*16, confirmed=True),
                     dict(action="start", adapter="a"*16, confirmed=1),
                     dict(action="start", adapter="a"*16, confirmed=True, port="/dev/ttyS3")):
            self.assertFalse((await self.hub.dispatch(dict(body, protocol="zwave")))["ok"])
        self.usb[0]["persistent"] = False
        await self.start("zwave", "a")
        self.usb[0] = dict(self.usb[0], generation="42")
        result = await self.hub.dispatch(dict(protocol="zwave", action="scan", adapter="a"*16))
        self.assertFalse(result["ok"])
        await self.tick()
        self.assertIsNone(self.hub.slots["zwave"].owner)
        self.assertFalse(self.hub.slots["zwave"].selected)

    async def test_volatile_failure_needs_fresh_selection(self):
        from network import Refusal
        calls = []
        class Broken(Driver):
            async def open(self, adapter, directory):
                calls.append(adapter["generation"])
                raise Refusal("connection")
        self.usb[0]["persistent"] = False
        self.hub.slots["zwave"].factory = lambda _: Broken
        body = dict(protocol="zwave", action="start", adapter="a"*16, generation="41", confirmed=True)
        self.assertTrue((await self.hub.dispatch(body))["ok"])
        await self.tick()
        self.assertEqual(self.hub.slots["zwave"].error, "connection")
        old = self.usb.pop(0)
        await self.tick()
        self.usb.append(dict(old, generation="99"))
        await self.tick()
        self.assertFalse((await self.hub.dispatch(body))["ok"])
        self.assertEqual(calls, ["41"])

    async def test_negative_child_reply_precedes_eof(self):
        from zboss_worker import Remote
        from network import Refusal
        from unittest.mock import Mock
        import types
        async def execute():
            class Sink:
                def write(self, data):
                    pass
                async def drain(self):
                    pass

            lost = Mock()
            net = Remote(lambda: None, lost)
            reader = asyncio.StreamReader()
            net.process = types.SimpleNamespace(stdin=Sink(), stdout=reader)
            net.reader = asyncio.create_task(net.receive())
            reader.feed_data(b'{"ok":false,"error":"not_formed"}\n')
            reader.feed_eof()
            with self.assertRaisesRegex(Refusal, "not_formed"):
                await net.command({"action": "init"})
            await net.reader
            lost.assert_not_called()
        await asyncio.wait_for(execute(), 2)

    async def test_ownership_until_transport_closed(self):
        start = asyncio.Event()
        allowed = asyncio.Event()
        class Slow(Driver):
            async def close(self):
                start.set()
                await allowed.wait()
        self.hub.slots["ble"].factory = lambda _: Slow
        self.usb.append(dict(self.usb[-1], protocol="mesh", id="e"*16, stack="mesh"))
        await self.start("ble", "d")
        stopper = asyncio.create_task(self.hub.dispatch(dict(protocol="ble", adapter="d"*16, action="stop")))
        await asyncio.wait_for(start.wait(), 1)
        try:
            self.assertIsNone(self.hub.allowed("mesh", "e"*16))
            cmd = dict(action="start", protocol="mesh", adapter="e"*16, generation="41", confirmed=True)
            self.assertFalse((await self.hub.dispatch(cmd))["ok"])
        finally:
            allowed.set()
            await stopper
        self.assertIsNotNone(self.hub.allowed("mesh", "e"*16))

    async def test_queues_and_generations_are_independent(self):
        from bridge import Bridge
        start, release, calls = asyncio.Event(), asyncio.Event(), []
        async def command(req):
            calls.append(req["id"])
            if len(calls) == 1:
                start.set()
                await release.wait()
            return {"ok": True}
        bridge = object.__new__(Bridge)
        bridge.dispatch, bridge.generation = command, self.hub.command_epoch
        bridge.pending = {}
        bridge.queues = {key: asyncio.Queue(8) for key in ("zw", "zb")}
        bridge.accept({"id": "zw_first"})
        await asyncio.wait_for(start.wait(), 1)
        bridge.accept({"id": "zw_queued"})
        bridge.accept({"id": "zb_first"})
        await self.hub.slots["ble"].close()
        await asyncio.wait_for(bridge.pending["zb"], 1)
        self.assertEqual(calls, ["zw_first", "zb_first"])
        await self.hub.slots["zwave"].close()
        release.set()
        await asyncio.wait_for(bridge.pending["zw"], 1)
        self.assertEqual(calls, ["zw_first", "zb_first"])
