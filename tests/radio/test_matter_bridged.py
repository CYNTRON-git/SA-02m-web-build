"""Explicit bridged sensors. No controller reconfiguration or serial devices."""
from copy import deepcopy
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

SOURCE = Path(__file__).resolve().parents[2] / "opt/sa02m-radio"
sys.path[:0] = [str(SOURCE), str(SOURCE / "vendor")]
import matter
import matter_link
from network import Refusal

STAMP = "2027-01-02T03:04:05.000001"
NODE = 9007199254741023
FABRIC = 18446744069414581867
UID = "fixture-PMG24-child"
ENTRY = dict(node=str(NODE), endpoint=6, commissioned=STAMP, write=False, bridged_unique_id=UID)


def policy(*entries):
    return matter_link.policy(dict(compressed_fabric_id=str(FABRIC), endpoints=list(entries)))


def node():
    return dict(node_id=NODE, date_commissioned=STAMP, is_bridge=True, available=True, attributes={
        "0/40/1":"hub vendor", "0/40/3":"hub product", "0/40/5":"hub label",
        "6/57/1":"sensor vendor", "6/57/3":"sensor model", "6/57/5":"sensor name",
        "6/57/17":True, "6/57/18":UID, "6/29/0":[{"0":770,"1":3},{"0":19,"1":3}],
        "6/1026/0":2344, "6/1029/0":5500, "6/6/0":True, "6/8/0":82, "7/57/18":"another-id",
        "7/1026/0":9900})


class Policy(unittest.TestCase):
    def test_direct_mode_is_unchanged(self):
        direct = {k:v for k,v in ENTRY.items() if k != "bridged_unique_id"}
        fabric, rules = policy(direct)
        self.assertEqual(fabric, FABRIC)
        self.assertEqual(rules[NODE, 6], (STAMP, False))
        with self.assertRaises(Refusal):
            policy(ENTRY, dict(direct, endpoint=7))

    def test_child_uid_and_timestamp_are_mandatory(self):
        for uid in ("", 1, True, None, {}, [], " ", " abc", "abc\n", "a\x00", "a"*33,
                    "Б"*17, "\ud800", "a\u2063b"):
            with self.subTest(uid=uid), self.assertRaises(Refusal):
                policy(dict(ENTRY, bridged_unique_id=uid))
        child = dict(ENTRY, endpoint=7, bridged_unique_id="child-7")
        self.assertEqual(policy(ENTRY, child)[1][NODE, 7], (STAMP, False, "child-7"))
        for record in (dict(child, write=True), dict(child, commissioned="2027-02-01T00:00:00"),
                       dict(child, node="0"),dict(child, endpoint=0),dict(child, extra="unknown"),
                       dict(child, bridged_unique_id=UID),dict(child, node="2",bridged_unique_id=UID)):
            with self.subTest(record=record), self.assertRaises(Refusal):
                policy(ENTRY, record)

    def test_pair_identity_never_aliases_direct_or_replaced_child(self):
        attrs = node()["attributes"]
        ids = {matter.Point(fabric, nid, ep, rule, attrs).id for fabric, nid, ep, rule in
               [(FABRIC, NODE, 6, (STAMP, False)), (FABRIC, NODE, 6, (STAMP, False, UID)),
                (FABRIC, NODE, 6, (STAMP, False, "other")), (FABRIC, NODE, 7, (STAMP, False, UID)),
                (FABRIC, 2, 6, (STAMP, False, UID)), (2, NODE, 6, (STAMP, False, UID)),
                (FABRIC, NODE, 6, ("2027-01-02T03:04:07", False, UID))]}
        self.assertEqual(len(ids), 7)

    def test_utility_type_order_and_contact_ambiguity(self):
        self.assertEqual(matter.child_type([{"0":19},{"0":21}]), 21)
        self.assertEqual(matter.child_type([{"0":67},{"0":19}]), 67)
        for items in (None, {}, [], [{}], [{"0":19}], [{"0":True}],
                      [{"0":67},{"0":21}], [{"0":-1}]):
            self.assertIsNone(matter.child_type(items))


class Sensors(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.node = node()
        self.live = deepcopy(self.node["attributes"])
        self.driver = matter.Driver(lambda:None, lambda:None)
        self.driver.fabric, self.driver.rules = policy(ENTRY)
        self.driver.digest = "fixture"
        self.policy = self.enterContext(patch.object(matter, "configuration",
            return_value=(FABRIC, self.driver.rules, "fixture")))
        self.driver.link.schema = 15
        self.driver._admit(self.node)
        self.point, = self.driver.points.values()
        self.driver.link.call = AsyncMock(side_effect=self.answer)

    async def answer(self, command, args, **kwargs):
        self.assertEqual(args["node_id"], NODE)
        if command == "get_node":
            return deepcopy(self.node)
        self.assertEqual(command, "read")
        self.assertTrue(args["fabric_filtered"])
        self.assertEqual(set(args["attribute_paths"]), {"6/1026/0", "6/1029/0", "6/29/0", "6/57/17", "*/57/18"})
        return {"attributes": {p:v for p,v in self.live.items()
                               if p in args["attribute_paths"] or p.endswith("/57/18")}}

    def row(self):
        row, = self.driver.status()["devices"]
        return row

    async def refresh(self):
        await self.driver.command(dict(action="read", id=self.point.id))

    async def test_only_matching_uid_and_real_reachable(self):
        self.assertFalse(self.row()["online"])
        await self.refresh()
        row = self.row()
        self.assertTrue(row["online"])
        self.assertEqual(row["model"], "sensor model")
        self.assertEqual(row["manufacturer"], "sensor vendor")
        self.assertEqual(row["name"], "sensor name")
        self.assertEqual(row["device_type"], 770)
        self.assertEqual(row["values"], {"temperature":23.44,"humidity":55})
        for protected in (UID, "another-id", STAMP, "hub label", str(FABRIC)):
            self.assertNotIn(protected, json.dumps(self.driver.status()))
        for control in ("power","brightness"):
            with self.assertRaisesRegex(Refusal,"denied"):
                await self.driver.command(dict(action="set", id=row["id"], control=control, value=1))
        self.assertEqual(self.driver.link.call.await_count, 2)

    def test_untrusted_cached_attributes_do_not_create_endpoints(self):
        for key,bad in (("6/57/18", 8), ("6/57/18","other"), ("7/57/18", UID),
                        ("6/57/17",1), ("6/57/17", None), ("6/29/0", [{"0":19}])):
            data = node()
            data["attributes"][key] = bad
            self.driver._admit(data)
            self.assertFalse(self.driver.points)
        for change in (dict(date_commissioned="2027-01-02T03:04:06"),dict(is_bridge=False),dict(is_bridge=1)):
            self.driver._admit(dict(node(), **change))
            self.assertFalse(self.driver.points)

    async def test_previously_trusted_measurement_cannot_follow_replaced_child(self):
        for path, bad in (("6/57/18","other"), ("7/57/18",UID), ("6/29/0",[{"0":67}]),
                          ("6/57/18",None), ("6/57/17",1), ("6/57/17",False)):
            self.live = deepcopy(self.node["attributes"])
            self.driver._admit(self.node)
            await self.refresh()
            self.live[path] = bad
            with self.subTest(path=path,bad=bad), self.assertRaises(Refusal):
                await self.refresh()
            self.assertFalse(self.row()["online"])
            self.assertEqual(self.row()["values"], {})

    async def test_recommissioned_unavailable_or_retyped_bridge_fails_before_read(self):
        for change in (dict(date_commissioned="2027-02-02T00:00:00"), dict(is_bridge=False),
                       dict(node_id=27), dict(available=1),dict(available=False), dict(attributes={})):
            self.driver._admit(self.node)
            self.driver.link.call = AsyncMock(return_value=dict(self.node,**change))
            with self.subTest(change=change), self.assertRaises(Refusal):
                await self.refresh()
            self.driver.link.call.assert_awaited_once()
            self.assertFalse(self.row()["online"])

    async def test_reachable_recovery_requires_new_joint_read(self):
        await self.refresh()
        self.driver._event("attribute_updated",[NODE,"6/57/17",False])
        self.assertFalse(self.row()["online"])
        self.assertFalse(self.row()["values"])
        self.driver._event("attribute_updated",[NODE,"6/1026/0",9000])
        self.driver._event("attribute_updated",[NODE,"6/57/17",True])
        self.assertFalse(self.row()["online"])
        self.live["6/1026/0"] = 1650
        await self.refresh()
        self.assertEqual(self.row()["values"]["temperature"], 16.5)
        self.driver._event("attribute_updated",[NODE,"6/1026/0",None])
        self.assertFalse(self.row()["online"])

    async def test_reachable_event_expires_but_never_creates_data(self):
        await self.refresh()
        for value in (False, True):
            self.driver._event("node_event",dict(node_id=NODE, endpoint_id=6, cluster_id=57,
                                                 event_id=3, data={"0":value}))
            self.assertFalse(self.row()["online"])
            self.assertEqual(self.row()["values"],{})
        await self.refresh()
        self.assertTrue(self.row()["online"])
        self.driver._event("endpoint_added",dict(node_id=NODE,endpoint_id=19))
        self.assertFalse(self.row()["online"])

    async def test_child_event_cannot_upgrade_a_dimmer(self):
        self.node["attributes"]["6/29/0"] = [{"0":0x101},{"0":19}]
        self.live = deepcopy(self.node["attributes"])
        self.driver._admit(self.node)
        await self.refresh()
        self.assertEqual(set(self.row()["controls"]),{"temperature","humidity"})
        with self.assertRaisesRegex(Refusal,"denied"):
            await self.driver.command(dict(action="set", id=self.row()["id"], control="power", value=1))

    async def test_unsolicited_events_never_extend_freshness(self):
        await self.refresh()
        for tag in self.point.ticks:
            self.point.ticks[tag] = time.monotonic() - matter.FRESH_FOR
        self.driver._event("attribute_updated",[NODE,"6/1026/0",4400])
        self.assertFalse(self.row()["online"])
        self.assertEqual(self.row()["values"], {})

    async def test_uid_events_and_descriptor_collisions_revoke(self):
        for path,value in (("7/57/18",UID), ("6/57/18","replacement"), ("6/29/0",[{"0":67}])):
            self.driver._admit(self.node)
            await self.refresh()
            self.driver._event("attribute_updated",[NODE,path,value])
            self.assertFalse(self.row()["online"])
            with self.assertRaisesRegex(Refusal,"offline"):
                await self.refresh()

    async def test_disappearing_endpoint_ignores_inflight_read(self):
        async def swap(command, args, **kwargs):
            if command == "read":
                self.driver._event("endpoint_removed",dict(node_id=NODE,endpoint_id=6))
                self.driver._event("node_updated", self.node)
            return await self.answer(command, args, **kwargs)
        self.driver.link.call = swap
        with self.assertRaisesRegex(Refusal, "offline"):
            await self.refresh()
        self.assertFalse(self.row()["online"])
        self.assertIsNot(self.driver.points[self.point.id], self.point)

    async def test_reachable_bounce_ignores_inflight_read(self):
        async def bounce(command, args, **kwargs):
            if command == "read":
                self.driver._event("attribute_updated",[NODE,"6/57/17",False])
                self.driver._event("attribute_updated",[NODE,"6/57/17",True])
            return await self.answer(command, args, **kwargs)
        self.driver.link.call = bounce
        with self.assertRaisesRegex(Refusal, "offline"):
            await self.refresh()
        self.assertFalse(self.row()["online"])

    async def test_policy_revocation_during_read(self):
        async def replaced(command,args,**kwargs):
            if command == "read":
                self.policy.return_value = (FABRIC, {}, "changed")
            return await self.answer(command,args,**kwargs)
        self.driver.link.call = replaced
        with self.assertRaisesRegex(Refusal, "identity"):
            await self.refresh()
        self.assertTrue(self.driver.failed)
        self.assertFalse(self.row()["online"])
