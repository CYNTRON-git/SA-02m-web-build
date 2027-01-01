"""Matter fabric boundary and actual AF_UNIX WebSocket exchanges; no radios."""
import asyncio
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

SOURCE = Path(__file__).resolve().parents[2] / "opt/sa02m-radio"
sys.path[:0] = [str(SOURCE), str(SOURCE / "vendor")]
import matter
from matter_link import Refusal, policy
from aiohttp import web

FABRIC = 18446744069414581867
NODE = 9007199254741899
DATE = "2026-12-31T09:00:00.123000"
NODE_RULE = dict(node=str(NODE), endpoint=1, commissioned=DATE, write=True)
CONFIG = dict(compressed_fabric_id=str(FABRIC), endpoints=[NODE_RULE])


class ConfigTests(unittest.TestCase):
    def test_unicast_only(self):
        self.assertEqual(policy(CONFIG)[0], FABRIC)
        for case in (dict(node="0"), dict(node=str(0xfffffffe00000001)), dict(endpoint=0),
                     dict(endpoint=65535), dict(write=1), dict(commissioned=""), dict(extra=0)):
            with self.assertRaises(Refusal):
                policy(dict(CONFIG, endpoints=[dict(NODE_RULE, **case)]))
        for doc in (dict(CONFIG, url="http://example.invalid"), dict(CONFIG, endpoints=[NODE_RULE]*2),
                    dict(CONFIG, compressed_fabric_id=0), dict(CONFIG, compressed_fabric_id="01")):
            with self.assertRaises(Refusal):
                policy(doc)


class DriverTests(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        if sys.platform == "darwin":
            self.enterContext(patch("matter_link.verify_peer"))
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        root = Path(self.tmp.name)
        # Darwin AF_UNIX path length is smaller than Linux's.
        self.path = root / "m"
        self.config = root / "policy"
        self.config.write_text(json.dumps(CONFIG))
        self.enterContext(patch("matter_link.CONFIG", self.config))
        self.enterContext(patch("matter_link.SOCKET", self.path))
        self.enterContext(patch("matter_link.OWNER", os.getuid()))
        self.node = dict(node_id=NODE, date_commissioned=DATE, is_bridge=False, available=True, attributes={
            "0/40/1": "Fixture", "0/40/3":"Light", "1/29/0":[{"0":257,"1":4}],
            "1/6/0":False, "1/8/0":1, "1/1026/0":2200, "1/1029/0":6300,
            "1/47/12":125, "2/6/0":True})
        self.sent = []
        self.fail_write = self.hold = False
        self.greeting = dict(schema_version=15, min_supported_schema_version=11,
                             compressed_fabric_id=FABRIC, sdk_version="matter-server/1.6.2 (matter.js/0.18.2)")
        self.driver = matter.Driver(lambda: None, self.lost)
        self.closed = asyncio.Event()
        async def handle(request):
            ws = self.ws = web.WebSocketResponse()
            await ws.prepare(request)
            await ws.send_json(self.greeting)
            async for msg in ws:
                body = msg.json()
                self.sent.append(body)
                command, args = body["command"], body["args"]
                result = None
                if command in ("start_listening", "get_nodes"):
                    result = [self.node,dict(self.node,node_id=8)]
                elif command == "get_node":
                    result = self.node
                elif command == "read":
                    if self.hold:
                        continue
                    self.assertTrue(args["fabric_filtered"])
                    result = {"attributes":{p:self.node["attributes"].get(p) for p in args["attribute_paths"]}}
                elif command == "device_command":
                    self.assertEqual(args["node_id"], NODE)
                    if not self.fail_write:
                        value = args["payload"].get("level")
                        if value is not None:
                            self.assertEqual(args["payload"]["optionsMask"], 0)
                            self.assertEqual(args["payload"]["optionsOverride"], 0)
                        self.node["attributes"]["1/6/0"] = args["command_name"].lower() != "off"
                        if value is not None:
                            self.node["attributes"]["1/8/0"] = value
                elif command == "discover":
                    result = [dict(device_name="Bench", addresses=["ignored"], long_discriminator=1)]
                else:
                    self.fail(command)
                await ws.send_json({"message_id":body["message_id"],"result":result})
            return ws
        app = web.Application()
        app.router.add_get("/ws",handle)
        self.runner = web.AppRunner(app)
        await self.runner.setup()
        self.addAsyncCleanup(self.runner.cleanup)
        await web.UnixSite(self.runner,str(self.path)).start()
        self.path.chmod(0o660)
        self.addAsyncCleanup(self.driver.close)

    def lost(self):
        self.closed.set()

    async def open(self):
        await self.driver.open(matter.profile(),self.config.parent)
        return self.driver.status()["devices"]

    async def wait(self, predicate):
        async with asyncio.timeout(2):
            while not predicate():
                await asyncio.sleep(.02)

    async def test_identity_policy(self):
        self.config.chmod(0o666)
        self.assertEqual(matter.profile()["issue"], "mismatch")
        self.config.unlink()
        self.assertIsNone(matter.profile())

    async def test_wrong_fabric_or_schema_never_subscribes(self):
        self.greeting["compressed_fabric_id"] += 1
        with self.assertRaises(Refusal):
            await self.open()
        self.assertFalse(self.sent)

    async def test_projection_and_feedback(self):
        row, = await self.open()
        key = row["id"]
        self.assertRegex(key,r"^mt_[0-9a-f]{16}_1$")
        self.assertEqual(row["node"], str(NODE))
        await self.wait(lambda: self.driver.status()["devices"][0]["online"])
        row, = self.driver.status()["devices"]
        self.assertEqual(row["values"]["battery"],62.5)
        self.assertEqual(row["values"]["temperature"],22)
        self.assertNotIn("2/6/0",str(row))
        self.assertNotIn(str(FABRIC),str(self.driver.status()))
        await self.driver.command(dict(action="set", id=key, control="power", value=1))
        self.assertEqual(self.driver.status()["devices"][0]["values"]["power"],1)
        await self.driver.command(dict(action="set", id=key, control="brightness",value=50))
        self.assertEqual(self.driver.status()["devices"][0]["values"]["brightness"],50)
        self.fail_write = True
        with self.assertRaises(Refusal):
            await self.driver.command(dict(action="set",id=key,control="power",value=0))
        self.assertEqual(len([r for r in self.sent if r["command"]=="device_command"]),3)

    async def test_off_is_effective_zero_even_if_level_is_retained(self):
        row, = await self.open()
        await self.wait(lambda: self.driver.status()["devices"][0]["online"])
        for n in (50, 0):
            await self.driver.command(dict(action="set", id=row["id"],control="brightness",value=n))
        self.assertEqual(self.node["attributes"]["1/8/0"], 127)
        self.assertEqual(self.driver.status()["devices"][0]["values"]["brightness"], 0)

    async def test_first_dimming_target_after_nullable_level(self):
        self.node["attributes"]["1/8/0"] = None
        self.node["attributes"]["1/6/0"] = True
        row, = await self.open()
        await self.wait(lambda: self.driver.status()["devices"][0]["online"])
        self.assertNotIn("brightness", self.driver.status()["devices"][0]["values"])
        await self.driver.command(dict(action="set", id=row["id"], control="brightness", value=65))
        self.assertEqual(self.driver.status()["devices"][0]["values"]["brightness"], 65)
        self.assertEqual([r["command"] for r in self.sent].count("device_command"), 1)

    async def test_dynamic_bridge_rejected(self):
        self.node["is_bridge"] = True
        self.assertEqual(await self.open(), [])

    async def test_socket_must_not_be_public(self):
        self.path.chmod(0o666)
        with self.assertRaises(Refusal):
            await self.open()
        self.assertFalse(self.sent)

    async def test_cache_not_a_confirmation(self):
        self.hold = True
        row, = await self.open()
        self.assertFalse(row["online"])
        self.assertEqual(row["values"],{})
        await self.ws.send_json(dict(event="attribute_updated",data=[NODE,"1/1026/0",2300]))
        await self.wait(lambda: self.driver.status()["devices"][0]["values"].get("temperature")==23)
        await self.ws.close()
        await self.wait(self.closed.is_set)
        self.assertFalse(self.driver.status()["devices"][0]["online"])

    async def test_readonly_never_becomes_command(self):
        self.config.write_text(json.dumps(dict(CONFIG,endpoints=[dict(NODE_RULE,write=False)])))
        row, = await self.open()
        self.assertNotIn("power",row["controls"])
        with self.assertRaises(Refusal):
            await self.driver.command(dict(action="set", id=row["id"],control="power",value=1))
        self.assertFalse(any(r["command"]=="device_command" for r in self.sent))

    async def test_role_change_before_write(self):
        row, = await self.open()
        await self.wait(lambda: self.driver.status()["devices"][0]["online"])
        self.node["attributes"]["1/29/0"]=[{"0":10}]
        with self.assertRaises(Refusal):
            await self.driver.command(dict(action="set", id=row["id"],control="power",value=1))
        self.assertFalse(any(r["command"]=="device_command" for r in self.sent))

    async def test_recommissioned_node_is_not_automatically_rebound(self):
        await self.open()
        other = dict(self.node,date_commissioned="2026-12-31T09:00:01.123000")
        await self.ws.send_json(dict(event="node_updated",data=other))
        await self.wait(lambda: not self.driver.status()["devices"])

    async def test_discovery_does_not_export_unadmitted_properties(self):
        await self.open()
        await self.driver.command({"action":"scan"})
        await self.wait(lambda: self.driver.status()["discovered"])
        self.assertNotIn("addresses",str(self.driver.status()))
        self.assertNotIn("long_discriminator",str(self.driver.status()))

    async def test_policy_replacement_cancels_access(self):
        row, = await self.open()
        await self.wait(lambda: self.driver.status()["devices"][0]["online"])
        self.config.write_text(json.dumps(dict(CONFIG, endpoints=[])))
        with self.assertRaises(Refusal):
            await self.driver.command(dict(action="set", id=row["id"],control="power",value=1))
        self.assertTrue(self.closed.is_set())
        self.assertFalse(any(r["command"] == "device_command" for r in self.sent))

    async def test_schema_rejection(self):
        self.greeting["schema_version"] = 12
        with self.assertRaisesRegex(Refusal, "unsupported"):
            await self.open()
        self.assertFalse(self.sent)

    async def test_encrypted_or_unknown_server_fields_are_not_relayed(self):
        self.node["attributes"]["0/99/98"] = "private-data"
        await self.open()
        self.assertNotIn("private-data",json.dumps(self.driver.status()))

    async def test_attribute_loss_invalidates_cached_measurement(self):
        await self.open()
        await self.wait(lambda: self.driver.status()["devices"][0]["online"])
        await self.ws.send_json(dict(event="attribute_updated",data=[NODE,"1/1026/0",None]))
        await self.wait(lambda: "temperature" not in self.driver.status()["devices"][0]["values"])
        await self.ws.send_json(dict(event="node_updated",data=dict(self.node,available=False)))
        await self.wait(lambda: not self.driver.status()["devices"][0]["online"])
        self.assertFalse(self.driver.status()["devices"][0]["values"])

    async def test_missing_location_is_an_opt_out(self):
        self.config.unlink()
        self.assertIsNone(matter.profile())
        with self.assertRaises(Refusal):
            await self.driver.open(None, self.config.parent)

    async def test_no_write_after_recommission_when_event_is_delayed(self):
        row, = await self.open()
        await self.wait(lambda: self.driver.status()["devices"][0]["online"])
        self.node["date_commissioned"] = "2026-12-31T09:00:01.123000"
        with self.assertRaises(Refusal):
            await self.driver.command(dict(action="set", id=row["id"],control="power",value=1))
        self.assertFalse(any(r["command"] == "device_command" for r in self.sent))
