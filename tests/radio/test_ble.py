"""Checks both discovery boundaries and live data conversion without touching a host bus."""
import asyncio
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))

import ble
from ble_codec import BTHOME, ESS, BAS, decode_advertisement, decode_gatt, uuid
from network import Refusal


class Codecs(unittest.TestCase):
    def test_bthome_reference(self):
        self.assertEqual(decode_advertisement(bytes.fromhex("4002c40903bf13")),
                         (None, {"temperature": 25, "humidity": 50.55}))
        self.assertEqual(decode_advertisement(bytes.fromhex("4400ff01000218fc2e2a")),
                         (255, {"temperature": -10, "humidity": 42, "battery": 0}))

    def test_open_measurements_only(self):
        for packet in ("", "40", "410101", "420101", "800101", "40010102", "4001fe",
                       "402102", "4001100111", "4002ffff020000", "4010013b0001"):
            with self.subTest(packet=packet), self.assertRaises(ValueError):
                decode_advertisement(bytes.fromhex(packet))

    def test_units(self):
        _, values = decode_advertisement(bytes.fromhex("4004138a0105138a140a138a140b021b000c020c1101210029012f02"))
        self.assertEqual(values, dict(pressure=100.883, illuminance=13460.67,
                                      energy=1346.067, electrical_power=69.14,
                                      voltage=3.074, contact=1, occupancy=0, smoke=1))

    def test_gatt(self):
        self.assertEqual(decode_gatt(BAS, uuid(0x2a19), b"\x64"), ("battery", 100))
        self.assertEqual(decode_gatt(ESS, uuid(0x2a6d), (1013250).to_bytes(4, "little")),
                         ("pressure", 101.325))
        for args in [(BAS, uuid(0x2a19), b"\xff"), (ESS, uuid(0x2a6e), b"\x00\x80"),
                     (BAS, uuid(0x2a6e), b"\x00\x01"), (ESS, uuid(0x2a6f), b"\xfe")]:
            with self.assertRaises(ValueError):
                decode_gatt(*args)


ADAPTER = dict(id="0011223344556677", stack="bluez", protocol="ble", port="hci2", issue="")
ADDRESS = "A0:01:02:03:04:05"
META = {"AddressType": "public", "Name": "Room", "UUIDs": []}
PAYLOAD = bytes.fromhex("400007026609")


class Lifecycle(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.scan = self.enterContext(patch.object(ble, "scan", return_value=[ADAPTER]))
        self.transport = self.enterContext(patch.object(ble, "Client", autospec=True))
        self.changed, self.lost = Mock(), Mock()
        self.driver = await self.create()
        self.client = self.driver.client
        self.addAsyncCleanup(self.driver.close)

    async def create(self):
        driver = ble.Driver(self.changed, self.lost)
        await driver.open(ADAPTER, self.root)
        return driver

    async def action(self, action, **parts):
        await self.driver.command(dict(action=action, **parts))

    def row(self):
        found, = self.driver.status()["devices"]
        return found

    def beacon(self, data=PAYLOAD, address=ADDRESS, meta=META):
        self.driver._report(address, meta, -61, data)

    async def test_pairing_is_explicit_and_restore_needs_new_data(self):
        self.beacon()
        self.assertEqual(self.driver.status()["devices"], [])
        await self.action("scan")
        self.assertEqual(self.driver.status()["mode"], "scan")
        with self.assertRaisesRegex(Refusal, "busy"):
            await self.action("scan")
        self.beacon()
        self.assertEqual(self.row()["values"], {"temperature": 24.06})
        self.assertFalse(self.row()["saved"])
        self.assertTrue(self.row()["can_save"])
        key = self.row()["id"]
        await self.action("save", id=key)
        await self.action("cancel")
        self.client.discover.assert_awaited_with("monitor")
        self.beacon(address="B0:01:02:03:04:06")
        self.assertEqual(self.row()["id"], key)
        self.assertEqual(self.driver.file.stat().st_mode & 0o777, 0o600)
        self.assertNotIn("24.06", self.driver.file.read_text())
        await self.driver.close()
        self.driver = await self.create()
        self.addAsyncCleanup(self.driver.close)
        self.assertFalse(self.row()["online"])
        self.assertEqual(self.row()["values"], {})
        self.beacon()
        self.assertEqual(self.row()["id"], key)
        self.assertTrue(self.row()["online"])
        await self.action("remove", id=key)
        self.client.discover.assert_awaited_with("")
        self.beacon()
        self.assertEqual(self.driver.status()["devices"], [])

    async def test_encrypted_mesh_and_private_are_not_saved(self):
        await self.action("scan")
        for n, (address_type, packet, uuids, kind) in enumerate((
                ("public", b"\x41\x01", [], "encrypted"),
                ("random", PAYLOAD, [], "bthome"),
                ("public", None, [uuid(0x1827)], "mesh-provisioning"),
                ("public", None, [uuid(0x1828)], "mesh-proxy"),
                ("public", None, [], "unknown"))):
            self.beacon(packet, ADDRESS[:-1] + str(n), dict(AddressType=address_type, UUIDs=uuids))
            live = self.driver.status()["devices"][-1]
            self.assertEqual(live["kind"], kind)
            self.assertFalse(live["can_save"])
            self.assertFalse(live["can_read"])
            with self.assertRaisesRegex(Refusal, "denied"):
                await self.action("save", id=live["id"])
        self.assertFalse(self.driver.file.exists())
        self.assertTrue(ble.stable("C1:11:22:33:44:55", "random"))

    async def test_replay_and_timeout(self):
        await self.action("scan")
        self.beacon()
        key = self.row()["id"]
        await self.action("save", id=key)
        seen = self.row()["observed"]
        self.beacon()
        self.assertEqual(seen, self.row()["observed"])
        self.beacon(None)
        self.assertEqual(seen, self.row()["observed"])
        task = asyncio.create_task(self.action("read", id=key))
        await asyncio.sleep(0)
        self.beacon()
        await asyncio.sleep(0)
        self.assertFalse(task.done())
        self.beacon(bytes.fromhex("40000802c409"))
        await task
        self.assertEqual(self.row()["values"]["temperature"], 25)
        self.driver.expires[key]["temperature"] = 0
        self.assertFalse(self.row()["values"])
        self.driver.deadline = -1
        await asyncio.sleep(0.55)
        self.assertEqual(self.driver.status()["seconds"], 0)
        self.client.discover.assert_awaited_with("monitor")

    async def test_identity_and_transport_loss(self):
        self.scan.return_value = [dict(ADAPTER, port="hci0")]
        with self.assertRaisesRegex(Refusal, "identity"):
            await self.create()
        with self.assertRaisesRegex(Refusal, "offline"):
            await self.action("scan")
        self.scan.return_value = [ADAPTER]
        self.client.discover.side_effect = Refusal("denied")
        with self.assertRaisesRegex(Refusal, "denied"):
            await self.action("scan")
        self.lost.assert_called_once()

    async def test_scan_is_bounded_and_clears_stale_neighbours(self):
        await self.action("scan")
        for n in range(240):
            self.beacon(address=ADDRESS[:-2] + f"{n:02X}")
        self.assertEqual(len(self.driver.status()["devices"]), ble.MAX_DISCOVERED)
        await self.action("cancel")
        await self.action("scan")
        self.assertFalse(self.driver.status()["devices"])

    async def test_poll_requires_saved_and_recent_advertisement(self):
        await self.action("scan")
        self.beacon(None, meta=dict(META, UUIDs=[BAS]))
        key = self.row()["id"]
        self.assertNotIn(key, self.driver.due)
        await self.action("save", id=key)
        self.client.read.return_value = {"battery": 59}
        self.assertFalse(self.row()["online"])
        await self.action("cancel")
        self.driver.due[key] = 0
        await asyncio.sleep(2.2)
        self.client.read.assert_awaited_once_with(ADDRESS, "public")
        self.assertTrue(self.row()["online"])
        self.assertEqual(self.row()["values"]["battery"], 59)
        await self.action("remove", id=key)
        self.assertNotIn(key, self.driver.due)

    async def test_gatt_requires_selected_stable_device(self):
        await self.action("scan")
        self.beacon(None, meta=dict(META, UUIDs=[ESS]))
        key = self.row()["id"]
        with self.assertRaisesRegex(Refusal, "denied"):
            await self.action("read", id=key)
        await self.action("save", id=key)
        self.client.read.return_value = dict(temperature=19.5)
        await self.action("read", id=key)
        self.client.read.assert_awaited_once_with(ADDRESS, "public")
        self.assertEqual(self.row()["values"], dict(temperature=19.5))


class BlueZ(unittest.IsolatedAsyncioTestCase):
    async def test_no_foreign_disconnect(self):
        from ble_bluez import Client
        client = Client("hci2", Mock(), Mock(), lambda: True)
        def value(data):
            return Mock(value=data)
        client._call = AsyncMock(side_effect=[
            dict(Connected=value(True), Address=value(ADDRESS),
                 Adapter=value(client.path), AddressType=value("public")), value(True), {}])
        with self.assertRaisesRegex(Refusal, "unsupported"):
            await client.read(ADDRESS, "public")
        self.assertEqual([c.args[2] for c in client._call.call_args_list], ["GetAll", "Get", "GetManagedObjects"])

    async def test_old_or_foreign_snapshot_not_a_beacon(self):
        from ble_bluez import Client
        report = Mock()
        client = Client("hci2", report, Mock(), lambda: True)
        client.discovery = "scan"
        own = client.path + "/dev_" + ADDRESS.replace(":", "_")
        data = dict(META, Adapter=client.path, Address=ADDRESS, RSSI=-61, ServiceData={BTHOME: Mock(value=PAYLOAD)})
        client._remember(own, data, False)
        client._remember(own, {"Name": "other"}, True)
        client._remember(own.replace("/hci2/", "/hci9/"), data, True)
        report.assert_not_called()
        client._remember(own, {"RSSI": -55}, True)
        self.assertIsNone(report.call_args.args[3])
        client._remember(own, {"ServiceData": data["ServiceData"]}, True)
        self.assertEqual(report.call_args.args[3], PAYLOAD)
