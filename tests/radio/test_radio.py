import asyncio
import json
from pathlib import Path
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
import discovery
from service import Radio, validate
from zcl import convert


class USB(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)

    def adapter(self, path, model="SONOFF Dongle Plus MG24", serial="A0234"):
        node = self.root / path
        node.mkdir()
        for key, value in dict(product=model, manufacturer="SONOFF", serial=serial,
                               idVendor="10c4", idProduct="ea60").items():
            (node / key).write_text(value)
        return node

    def test_shared_vid_is_not_a_radio(self):
        self.adapter("1-1", "CP2102 UART bridge")
        self.assertEqual(discovery.scan(self.root), [])

    def test_ambiguous_and_missing_driver(self):
        self.adapter("1-2")
        self.assertEqual(discovery.scan(self.root)[0]["issue"], "driver")
        self.adapter("1-3")
        self.assertEqual([d["issue"] for d in discovery.scan(self.root)], ["ambiguous"]*2)
        self.adapter("1-4", serial="")
        self.assertIn("identity", [d["issue"] for d in discovery.scan(self.root)])


class Frames(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        import zigpy.types as t
        from network import controller
        from zcl import Endpoint
        app = controller("ember")({"device": {"path": "/dev/null"}})
        dev = app.add_device(t.EUI64.convert("00:11:22:33:44:55:66:77"), t.NWK(0x1234))
        self.ep = dev.add_endpoint(1)
        for cid in (6, 8, 0x402, 0x500):
            self.ep.add_input_cluster(cid)
        self.point = Endpoint(self.ep, lambda: None, asyncio.create_task, 1)

    async def test_zcl_air_reports_and_unsubscribe(self):
        cluster = self.ep.in_clusters[0x402]
        def send(frame):
            header, attrs = cluster.deserialize(bytes.fromhex(frame))
            cluster.handle_message(header, attrs)
        send("18 01 0A 00 00 29 CA 08")
        self.assertEqual(self.point.values["temperature"], 22.5)
        first = self.point.observed["temperature"]
        send("18 02 0A 00 00 29 CA 08")
        self.assertGreater(self.point.observed["temperature"], first)
        self.point.detach()
        send("18 03 0A 00 00 29 00 00")
        self.assertEqual(self.point.values["temperature"], 22.5)

    async def test_ias(self):
        cluster = self.ep.in_clusters[0x500]
        cluster.update_attribute(1, 42)
        header, args = cluster.deserialize(bytes.fromhex("19 01 00 01 00 00 01 00 00"))
        cluster.handle_message(header, args)
        self.assertEqual(self.point.values["leak"], 1)

    async def test_ias_enrollment_requires_ack_and_readback(self):
        from unittest.mock import AsyncMock, Mock
        from zigpy.zcl import foundation
        zone = self.ep.in_clusters[0x500]
        self.point.clusters = {0x500: zone}
        record = foundation.WriteAttributesStatusRecord(status=foundation.Status.READ_ONLY, attrid=0x10)
        zone.write_attributes = AsyncMock(return_value=[[record]])
        cie = self.ep.device.application.state.node_info.ieee
        zone.read_attributes = AsyncMock(return_value=({0: 1, 0x10: cie, 1: 42, 2: 0}, {}))
        with self.assertRaises(RuntimeError):
            await self.point.refresh(True)
        self.assertFalse(self.point.configured)
        zone.write_attributes.return_value = [[Mock(status=0)]]
        zone.read_attributes.return_value = ({0: 0, 0x10: cie}, {})
        with self.assertRaises(RuntimeError):
            await self.point.refresh(True)
        zone.read_attributes.return_value = ({0: 1, 0x10: cie, 1: 42, 2: 0}, {})
        await self.point.refresh(True)
        self.assertTrue(self.point.configured)

    async def test_identify_only_when_advertised(self):
        from unittest.mock import Mock, AsyncMock
        cluster = self.ep.add_input_cluster(3)
        self.assertTrue(self.point.snapshot("")["identify"])
        cluster.identify = AsyncMock(return_value=Mock(status=0))
        await self.point.identify()
        cluster.identify.assert_awaited_once_with(5)
        cluster.identify.return_value = Mock(status=1)
        with self.assertRaises(RuntimeError):
            await self.point.identify()

    async def test_units_and_sentinels(self):
        for tag, raw, result in [("temperature", -32768, None), ("temperature", -1000, -10),
                                 ("battery", 201, None), ("battery", 77, 38.5),
                                 ("humidity", 5010, 50.1), ("pressure", 1013, 101.3),
                                 ("brightness", 127, 50), ("linkquality", 300, None),
                                 ("energy", 120, 1.2), ("voltage", 2300, 230)]:
            self.assertEqual(convert(tag, raw, {0x300: 0, 0x301: 1, 0x302: 100,
                                                0x600: 1, 0x601: 10}.get), result)


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        from simulator import Simulator, ADAPTER, MID
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.devices = [ADAPTER]
        self.radio = Radio(self.directory, self.directory, lambda: list(self.devices), Simulator)
        self.uid, self.mid = ADAPTER["id"], MID
        self.addAsyncCleanup(self.radio.close)

    async def action(self, verb, **fields):
        result = await self.radio.dispatch(dict(action=verb, **fields))
        self.assertTrue(result["ok"], result)

    async def settle(self):
        if self.radio.opening:
            await asyncio.wait({self.radio.opening}, timeout=35)
        await self.radio.maintain()
        self.radio.flush()

    async def start(self):
        await self.action("start", adapter=self.uid)
        await self.settle()
        self.assertEqual(self.radio.state, "online")

    async def test_hotplug_and_identity(self):
        await self.start()
        await self.action("rename", id=self.mid, name="Спальня")
        await self.action("join", seconds=120)
        self.assertTrue(self.radio.status()["join"])
        orig = self.devices.pop()
        await self.settle()
        self.assertEqual(self.radio.state, "missing")
        self.assertFalse(self.radio.status()["join"])
        self.assertFalse(json.loads(self.radio.home.read_bytes())["devices"][0]["online"])
        self.devices.append(dict(orig, id="0" * 16))
        await self.settle()
        self.assertIsNone(self.radio.network)
        self.devices[:] = [dict(orig, port="ttyUSB7")]
        await self.settle()
        await self.settle()
        self.assertEqual(self.radio.snapshot()[0]["name"], "Спальня")
        self.assertEqual(self.radio.state, "online")
        await self.action("stop")
        await self.settle()
        self.assertFalse(self.radio.selected)
        self.assertIsNone(self.radio.network)
        self.assertFalse(json.loads(self.radio.config.read_bytes())["selected"])

    async def test_explicit_form_only(self):
        from simulator import Blank
        self.radio.factory = Blank
        req = dict(action="form", adapter=self.uid, channel=19)
        self.assertFalse((await self.radio.dispatch(req))["ok"])
        await self.action("start", adapter=self.uid)
        await self.settle()
        self.assertEqual(self.radio.error, "not_formed")
        self.assertTrue((await self.radio.dispatch(req))["ok"])
        await self.settle()
        self.assertEqual(self.radio.channel, 19)

    async def test_command_readback_and_removal(self):
        await self.start()
        await self.action("set", id=self.mid, control="power", value=1)
        await self.action("set", id=self.mid, control="brightness", value=55)
        await self.action("set", id=self.mid, control="brightness", value=0)
        self.assertEqual(self.radio.snapshot()[0]["values"]["power"], 0)
        await self.action("set", id=self.mid, control="brightness", value=55)
        self.assertEqual(self.radio.snapshot()[0]["values"]["power"], 1)
        await self.action("read", id=self.mid)
        row, = self.radio.snapshot()
        self.assertEqual(row["values"]["power"], 1)
        self.assertEqual(row["values"]["brightness"], 55)
        self.assertEqual(row["values"]["temperature"], 21.5)
        self.radio.network.points[self.mid].ep.in_clusters[6].off.side_effect = None
        reply = await self.radio.dispatch(dict(action="set", id=self.mid, control="power", value=0))
        self.assertFalse(reply["ok"])
        await self.action("remove", id=self.mid)
        self.assertFalse(self.radio.snapshot())

    async def test_expiry_and_lost(self):
        await self.start()
        await self.action("join", seconds=120)
        self.radio.deadline = -1
        await self.settle()
        self.radio.network.app.permit.assert_awaited_with(0)
        self.radio.lost()
        await self.settle()
        self.assertEqual(self.radio.error, "connection")
        self.assertFalse(self.radio.snapshot()[0]["online"])

    async def test_invalid_actions(self):
        for item in (None, {}, {"action": "join", "seconds": 255},
                     {"action": "join", "seconds": True},
                     {"action": "set", "id": self.mid, "control": "power", "value": 2},
                     {"action": "stop", "other": 10},
                     {"action": "rename", "id": self.mid, "name": "a\n"},
                     {"action": "start", "adapter": "../../dev/ttyS3"}):
            self.assertFalse((await self.radio.dispatch(item))["ok"])

    async def test_non_coordinator_never_formed(self):
        from network import initialize, Refusal
        from unittest.mock import AsyncMock, Mock
        from zigpy.exceptions import NetworkNotFormed
        app = Mock()
        app.backups.most_recent_backup.return_value = None
        app.connect = AsyncMock()
        app.load_network_info = AsyncMock(side_effect=NetworkNotFormed("Device not configured as coordinator"))
        app.form_network = AsyncMock()
        with self.assertRaisesRegex(Refusal, "mismatch"):
            await initialize(app, "ember", 15)
        app.form_network.assert_not_called()
