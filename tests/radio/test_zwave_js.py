"""S2 policy, wire-bound identity and real-observation tests without any key material."""
import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import AsyncMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
from network import Refusal
import zwave_js as js
from zwave_js_values import describe


ADAPTER = dict(id="c" * 16, variant="station", protocol="zwave", stack="zwave",
               persistent=True, port="ttyUSB0", issue="", generation="34")
TTY = "/dev/serial/by-id/usb-Mock-if00-port0"
PROFILE = {"port": 3045, "peer_uid": 990, "home_id": 123, "controller_id": 1, "serial": TTY}
CONTROLLER = dict(homeId=123, ownNodeId=1, status=0, manufacturerId=0x147, productType=0x401,
                  productId=0x301, inclusionState=0, rfRegion=7)


def value(cc, prop, writable=False, **metadata):
    return dict(commandClass=cc, endpoint=0, property=prop,
                metadata=dict(readable=not writable, writeable=writable, **metadata))


def lamp(number=3):
    return dict(nodeId=number, name="Hall", ready=True, status=4, protocol=0,
                interviewStage="Complete", manufacturerId=123, productType=45, productId=67,
                highestSecurityClass=1, isSecure=True, dsk="-".join(["00001"] * 8),
                deviceClass={"generic": {"key": 17}, "specific": {"key": 1}},
                endpoints=[{"index": 0, "commandClasses": [{"id": 38, "isSecure": True}]}],
                values=[value(38, "currentValue"), value(38, "targetValue", True)])


class Policy(unittest.TestCase):
    def test_classic_only_without_profile(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(js, "CONFIG", Path(tmp)), \
                patch.object(js, "ADMIN", os.getuid()):
            path = Path(tmp) / (ADAPTER["id"] + ".json")
            self.assertIs(js.choose(ADAPTER, object), object)
            path.write_text("[]")
            self.assertTrue(js.configured(ADAPTER))
            self.assertIs(js.choose(ADAPTER, object), js.Driver)
            with self.assertRaises(Refusal):
                js.profile(ADAPTER)
            path.write_text(json.dumps(PROFILE))
            self.assertEqual(js.profile(ADAPTER), PROFILE)
            path.chmod(0o666)
            with self.assertRaises(Refusal):
                js.profile(ADAPTER)
            path.unlink()
            path.symlink_to(Path(tmp) / "missing")
            self.assertIs(js.choose(ADAPTER, object), js.Driver)
            with self.assertRaises(Refusal):
                js.profile(ADAPTER)

    def test_unsafe_config_never_selects_the_serial_owner(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(js, "CONFIG", Path(tmp)), \
                patch.object(js, "ADMIN", os.getuid()):
            path = Path(tmp) / (ADAPTER["id"] + ".json")
            examples = (dict(PROFILE, host="example.invalid"), dict(PROFILE, peer_uid=0),
                        dict(PROFILE, port=False), dict(PROFILE, serial="/dev/ttyUSB0"),
                        dict(PROFILE, serial="/dev/serial/by-id/.."), dict(PROFILE, controller_id=233))
            for bad in examples:
                path.write_text(json.dumps(bad))
                with self.assertRaises(Refusal):
                    js.profile(ADAPTER)
                self.assertIs(js.choose(ADAPTER, object), js.Driver)
            path.write_text('{"port":4000,'+json.dumps(PROFILE)[1:])
            with self.assertRaises(Refusal):
                js.profile(ADAPTER)

    def test_fresh_sensor_and_dimmer_boundaries(self):
        device = lamp()
        device["endpoints"][0]["commandClasses"].append({"id":49, "isSecure":True})
        device["values"].append(value(49, "Air temperature", ccSpecific={"sensorType":1,"scale":1},unit="°F"))
        routed = describe(ADAPTER["id"], 123, device)
        self.assertEqual(routed.routes["temperature"].normalize(77), {"temperature":25})
        for raw in (True, None, float("nan"), float("inf")):
            with self.assertRaises(Refusal):
                routed.routes["temperature"].normalize(raw)
        device["values"][-1]["metadata"]["unit"] = "°C"
        self.assertNotIn("temperature", describe(ADAPTER["id"], 123, device).routes)

    def test_conflicting_security_reports_denied(self):
        device = lamp()
        device["endpoints"][0]["commandClasses"].append({"id":38, "isSecure":False})
        self.assertFalse(describe(ADAPTER["id"], 123, device).routes)
        node = lamp()
        node["values"][0]["metadata"]["secret"] = True
        self.assertFalse(describe(ADAPTER["id"], 123, node).routes)

    def test_security_is_per_cc_not_only_per_node(self):
        for field, invalid in (("highestSecurityClass", 0), ("highestSecurityClass", 7),
                               ("highestSecurityClass", True), ("isSecure", False),
                               ("dsk", None), ("protocol", 1), ("ready", False)):
            device = lamp()
            device[field] = invalid
            self.assertFalse(describe(ADAPTER["id"], 123, device).routes)
        device = lamp()
        device["endpoints"][0]["commandClasses"][0]["isSecure"] = False
        self.assertFalse(describe(ADAPTER["id"], 123, device).routes)

    def test_unsafe_class_cannot_be_switched(self):
        device = lamp()
        device["deviceClass"]["specific"]["key"] = 7
        self.assertFalse(describe(ADAPTER["id"], 123, device).routes)
        device = lamp()
        device["values"][1]["metadata"]["writeable"] = False
        self.assertFalse(describe(ADAPTER["id"], 123, device).routes)

    def test_dsk_and_home_change_identity(self):
        node = lamp()
        one = describe(ADAPTER["id"], 123, node)
        self.assertNotIn(node["dsk"], str(one))
        self.assertNotIn(node["dsk"], json.dumps(one.row()))
        self.assertNotEqual(one.uid, describe(ADAPTER["id"], 777, node).uid)
        node["dsk"] = "-".join(["19999"] * 8)
        self.assertNotEqual(one.uid, describe(ADAPTER["id"], 123, node).uid)

    def test_peer_requires_accepted_tcp_tuple(self):
        row = "  0: 0100007F:0BE5 0100007F:F111 01 0:0 00:0 0 990 0 76543"
        self.assertTrue(js.peer_matches([row], 3045, 0xF111, 990))
        self.assertFalse(js.peer_matches([row], 3045, 0xF111, 991))
        self.assertFalse(js.peer_matches([row], 3046, 0xF111, 990))
        self.assertFalse(js.peer_matches([row.replace(" 01 ", " 0A ")], 3045, 0xF111, 990))


class Verified(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.server = Server()
        self.enterContext(patch.object(js, "stable_port", return_value=TTY))
        self.enterContext(patch.object(js, "profile", return_value=PROFILE))
        self.enterContext(patch.object(js, "Client", return_value=self.server))
        self.lost = []
        self.driver = js.Driver(lambda: None, lambda: self.lost.append(True))
        self.addAsyncCleanup(self.driver.close)
        await self.driver.open(ADAPTER, Path("/dev/null"))
        self.mid = self.driver.status()["devices"][0]["id"]

    async def read(self):
        await self.driver.command({"action":"read", "id":self.mid})

    async def set(self, level=50):
        await self.driver.command(dict(action="set", id=self.mid, control="brightness", value=level))

    async def test_cold_snapshot_cannot_confirm(self):
        self.assertFalse(self.driver.status()["devices"][0]["online"])
        with self.assertRaises(Refusal):
            await self.set()
        self.assertEqual(self.server.writes, [])

    async def test_quantization_and_fresh_poll(self):
        await self.read()
        for level in (0, 1, 49, 50, 51, 100):
            await self.set(level)
            row = self.driver.status()["devices"][0]
            self.assertEqual(row["values"]["brightness"], round(round(level*99/100)*100/99))
            self.assertEqual(self.server.writes[-1], round(level*99/100))
        self.server.refuse_write = True
        with self.assertRaises(Refusal):
            await self.set(30)
        self.assertEqual(len(self.server.writes), 7)

    async def test_poll_keeps_other_node_updates_and_ignores_own_echo(self):
        self.driver.nodes[4] = describe(ADAPTER["id"], PROFILE["home_id"], lamp(4))
        original = self.server.call
        async def report(cmd, **args):
            if cmd == "node.poll_value":
                for number in (3, 4):
                    self.driver.event(dict(source="node", nodeId=number, event="value updated",
                                           args=dict(endpoint=0, commandClass=38,
                                                     property="currentValue", newValue=70)))
            return await original(cmd, **args)
        self.server.call = report
        await self.read()
        self.assertEqual(self.driver.dirty, {4})
        self.assertIsNone(self.driver.in_flight)
        self.assertFalse(self.driver.nodes[4].values)
        self.assertIs(self.driver._next_refresh(), self.driver.nodes[4])

    async def test_restored_listening_node_requires_live_read_without_event(self):
        import asyncio
        self.server.device["isListening"] = True
        self.driver._snapshot(await self.server.connect(PROFILE, None, None))
        node = self.driver.nodes[3]
        self.assertFalse(node.row()["online"])
        self.assertFalse(node.row()["controls"])
        async with asyncio.timeout(4):
            while not node.row()["online"]:
                await asyncio.sleep(.05)
        self.assertGreater(node.seen, 0)
        self.assertIn("brightness", node.row()["controls"])
        self.assertEqual(self.server.writes, [])

    async def test_quiet_listening_node_revalidated_before_expiry(self):
        import asyncio
        self.server.device['isListening'] = True
        await self.read()
        node = self.driver.nodes[3]
        node.seen -= 1201
        self.assertFalse(node.row()['online'])
        async with asyncio.timeout(4):
            while not node.row()['online']:
                await asyncio.sleep(.05)
        self.assertTrue(node.seen == node.observed['brightness'])
        await self.set()
        self.assertEqual(len(self.server.writes), 1)

    async def test_cold_poll_timeout_recovers_without_event_or_write(self):
        import asyncio
        import time
        self.server.device["isListening"] = True
        self.driver._snapshot(await self.server.connect(PROFILE, None, None))
        node = self.driver.nodes[3]
        call = self.server.call

        async def timeout_once(cmd, **fields):
            if cmd == "node.poll_value":
                self.server.call = call
                raise TimeoutError
            return await call(cmd, **fields)

        self.server.call = timeout_once
        async with asyncio.timeout(4):
            while 3 not in self.driver.retry_after:
                await asyncio.sleep(.05)
        self.assertFalse(node.row()["online"])
        self.assertFalse(node.seen)
        self.assertGreater(self.driver.retry_after[3], time.monotonic() + 55)
        self.assertIsNone(self.driver._next_refresh())
        self.driver.retry_after[3] = time.monotonic() - 1
        self.assertIs(self.driver._next_refresh(), node)
        async with asyncio.timeout(4):
            while not node.row()["online"]:
                await asyncio.sleep(.05)
        self.assertNotIn(3, self.driver.retry_after)
        self.assertEqual(self.server.writes, [])

    async def test_scan_failure_defers_until_retry_and_sleep_cancels_it(self):
        self.server.device["isListening"] = True
        self.server.raw = None
        await self.driver._scan()
        node = self.driver.nodes[3]
        self.assertEqual(self.driver.result, "failed")
        self.assertFalse(node.row()["online"])
        self.assertIn(3, self.driver.retry_after)
        self.assertIsNone(self.driver._next_refresh())
        self.driver.retry_after[3] = 0
        self.assertIs(self.driver._next_refresh(), node)
        self.driver.event(dict(source="node", event="sleep", nodeId=3))
        self.assertIsNone(self.driver._next_refresh())
        self.server.raw = 45
        self.driver.event(dict(source="node", event="wake up", nodeId=3))
        self.assertIs(self.driver._next_refresh(), node)
        await self.read()
        self.assertTrue(node.row()["online"])

    async def test_readback_failure_only_schedules_reads_on_trusted_listening_nodes(self):
        self.server.device["isListening"] = True
        await self.read()
        node = self.driver.nodes[3]
        self.server.refuse_write = True
        with self.assertRaises(Refusal):
            await self.set()
        self.assertIn(3, self.driver.retry_after)
        self.assertFalse(node.row()["online"])
        self.driver.retry_after[3] = 0
        self.assertIs(self.driver._next_refresh(), node)
        self.server.device["highestSecurityClass"] = 0
        with self.assertRaises(Refusal):
            await self.driver._read(node)
        self.assertNotIn(3, self.driver.nodes)
        self.assertNotIn(3, self.driver.retry_after)
        self.assertEqual(len(self.server.writes), 1)

    async def test_idle_refresh_fairness_backoff_and_sleep(self):
        import copy
        import time
        node = self.driver.nodes[3]
        node.listening = True
        self.assertIs(self.driver._next_refresh(), node)
        node.ready = False
        self.assertIsNone(self.driver._next_refresh())
        node.ready = True
        node.seen = time.time() - 610
        node.listening = False
        self.assertIsNone(self.driver._next_refresh())
        node.listening = True
        other = copy.deepcopy(node)
        other.number = 4
        self.driver.nodes[4] = other
        self.driver.dirty.add(4)
        self.assertIs(self.driver._next_refresh(), other)
        self.driver.dirty.add(4)
        self.assertIs(self.driver._next_refresh(), node)
        self.driver.retry_after[4] = time.monotonic() + 60
        self.assertIs(self.driver._next_refresh(), node)

    async def test_downgrade_after_selection(self):
        await self.read()
        self.server.device["highestSecurityClass"] = 0
        with self.assertRaises(Refusal):
            await self.set()
        self.assertEqual(self.server.writes, [])

    async def test_wrong_controller_and_replaced_node(self):
        await self.read()
        self.server.controller["homeId"] = 456
        with self.assertRaises(Refusal):
            await self.set()
        self.assertEqual(self.server.writes, [])

    async def test_no_device_reuse_or_local_join(self):
        await self.read()
        self.server.device["dsk"] = "-".join(["12000"]*8)
        with self.assertRaises(Refusal):
            await self.set()
        self.assertEqual(self.server.writes, [])
        for op in ("include", "exclude"):
            with self.assertRaises(Refusal):
                await self.driver.command(dict(action=op))
        status = self.driver.status()
        self.assertFalse(status["can_include"])
        self.assertFalse(status["can_exclude"])

    async def test_optimistic_event_has_no_authority(self):
        await self.read()
        self.driver.event(dict(source="node",event="value updated",nodeId=3,
                               args=dict(endpoint=0,commandClass=38,property="currentValue",newValue=99)))
        self.assertNotEqual(self.driver.status()["devices"][0]["values"]["brightness"],100)

    async def test_per_node_grant_revoked(self):
        await self.read()
        original = self.server.call
        async def revoke(command, **body):
            if command == "node.has_security_class":
                return {"hasSecurityClass": False}
            return await original(command, **body)
        self.server.call = revoke
        with self.assertRaises(Refusal):
            await self.set()
        self.assertEqual(self.server.writes, [])
        self.assertFalse(self.driver.status()["devices"])

    async def test_non_numeric_readback_goes_offline(self):
        await self.read()
        self.server.raw = None
        with self.assertRaises(Refusal):
            await self.read()
        self.assertFalse(self.driver.status()["devices"][0]["online"])

    async def test_inclusion_in_progress_blocks_commands(self):
        await self.read()
        self.server.controller["inclusionState"] = 1
        with self.assertRaises(Refusal):
            await self.set()
        self.assertEqual(self.server.writes, [])
        self.driver.event({"source":"controller", "event":"node removed", "node":{"nodeId":3}})
        self.assertTrue(self.lost)
        self.assertFalse(self.driver.status()["devices"])

    async def test_external_peer_and_wrong_profile_fail(self):
        with patch.object(js, "profile", return_value=dict(PROFILE, serial=TTY+"-other")):
            with self.assertRaises(Refusal):
                await self.read()
        self.assertTrue(self.lost)
        self.assertFalse(self.driver.status()["devices"])

    async def test_unplug_clears_write_capability(self):
        await self.read()
        with patch.object(js, "stable_port", return_value="/dev/ttyUSB9"):
            with self.assertRaises(Refusal):
                await self.set()
        self.assertEqual(self.server.writes, [])


class Server:
    def __init__(self):
        self.device = lamp()
        self.controller = CONTROLLER.copy()
        self.raw, self.writes = 1, []
        self.refuse_write = False
        self.close = AsyncMock()

    async def connect(self, settings, changed, lost):
        return dict(controller=self.controller.copy(), driver=dict(ready=True,serialPort=TTY),
                    nodes=[self.device])

    async def call(self, cmd, **fields):
        if cmd == "start_listening":
            return {"state": await self.connect(PROFILE, None, None)}
        if cmd == "controller.get_state":
            return {"state": self.controller}
        self.assert_node(fields)
        if cmd == "node.get_state":
            return {"state": self.device}
        if cmd == "node.has_security_class":
            return {"hasSecurityClass": fields["securityClass"]==self.device["highestSecurityClass"]}
        if cmd == "node.set_value":
            self.writes.append(fields["value"])
            if not self.refuse_write:
                self.raw = fields["value"]
            return {"result":{"status":255}}
        if cmd == "node.poll_value":
            return {"value":self.raw}
        raise AssertionError(cmd)

    def assert_node(self, fields):
        if fields["nodeId"] != 3:
            raise AssertionError("wrong node")
