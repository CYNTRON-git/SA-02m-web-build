"""Matter 1.3+ attributes, independent controls, stale and late responses."""
import asyncio
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import AsyncMock, patch

SOURCE = Path(__file__).resolve().parents[2] / "opt/sa02m-radio"
sys.path[:0] = [str(SOURCE), str(SOURCE / "vendor")]
import matter
from network import Refusal


def point(kind, attrs, write=False):
    data = {"1/29/0": [{"0": kind, "1": 1}], **attrs}
    return matter.Point(3, 42, 1, ("2026-12-01T10:00:00", write), data)


class Measurements(unittest.TestCase):
    def test_boolean_state_polarity_depends_on_device_type(self):
        for kind, tag, true, false in [(0x43, "leak", 1, 0), (0x15, "contact", 0, 1)]:
            p = point(kind, {"1/69/0": False})
            self.assertEqual(p.paths, {"1/69/0": tag})
            for raw, expected in ((True, true), (False, false), (1, None), (0, None), (None, None)):
                p.observe("1/69/0", raw)
                self.assertEqual(p.row()["values"].get(tag), expected)
        for other in (0x41, 0x44, 0x45, 0, "67", None):
            self.assertFalse(point(other, {"1/69/0": True}).paths)

    def test_smoke_does_not_turn_co_or_fault_into_a_smoke_alarm(self):
        attrs = {"1/92/0": 2, "1/92/1": None, "1/92/2": 2, "1/92/6": True}
        p = point(0x76, attrs)
        self.assertEqual(p.paths, {"1/92/1": "smoke"})
        for raw, expected in ((0, 0), (1, 1), (2, 1), (True, None), (-1, None), (3, None), (None, None)):
            p.observe("1/92/1", raw)
            self.assertEqual(p.row()["values"].get("smoke"), expected)
        self.assertFalse(point(0x15, attrs).paths)

    def test_millivolts_milliwatts_and_imported_milliwatt_hours(self):
        # A plug must not receive switch capabilities merely because it reports OnOff.
        attrs = {"1/6/0": True, "1/8/0": 127, "1/144/4": 230400, "1/144/8": -84500,
                 "1/145/1": {"0": 2560000, "1": 1, "2": 3}, "1/145/2": {"0": 123456}}
        p = point(0x010A, attrs, True)
        self.assertEqual(set(p.paths.values()), {"voltage", "electrical_power", "energy"})
        for path in p.paths:
            p.observe(path, attrs[path])
        self.assertEqual(p.row()["values"], {"voltage": 230.4, "electrical_power": -84.5, "energy": 2.56})
        self.assertEqual(p.row()["device_type"], 0x010A)
        self.assertNotIn("123456", json.dumps(p.row()))
        p.observe("1/145/1", None)
        self.assertNotIn("energy", p.row()["observed"])
        self.assertIn("voltage", p.row()["observed"])

    def test_electrical_measurement_null_overflow_and_unknown_layout(self):
        for raw in (None, {}, 123, True, {"1":2}, {"0":-1}, {"0":True}, {"0":1.5},
                    {"0":"123"}, {"energy":3}, {"0":(1<<62)+1}):
            self.assertIsNone(matter.engineering("energy", raw))
        self.assertEqual(matter.engineering("energy", {"0":0}), 0)
        self.assertAlmostEqual(matter.engineering("energy", {"0":1}), .000001)
        for tag in ("voltage", "electrical_power"):
            for raw in (True, -2**62-1, 2**62+1, "1200", {}, None, 1.5):
                self.assertIsNone(matter.engineering(tag, raw))
            self.assertEqual(matter.engineering(tag, 0), 0)


class Freshness(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.driver = matter.Driver(lambda: None, lambda: None)
        self.driver.digest = "fixture"
        self.driver.fabric = 3
        self.driver.rules = {(42, 1): ("2026-12-01T10:00:00", True), (43, 1): ("2026-12-01T10:00:00", False)}
        self.enterContext(patch.object(matter, "configuration", return_value=(3,self.driver.rules,"fixture")))
        self.driver.link.schema = 15
        self.attrs = {"1/29/0":[{"0":0x101}], "1/6/0":True, "1/8/0":100, "1/144/4":240000}
        self.node = dict(node_id=42, date_commissioned=self.driver.rules[(42,1)][0], is_bridge=False,
                         available=True, attributes=self.attrs)
        self.driver._admit(self.node)
        self.p, = self.driver.points.values()

    def test_summary_contains_only_counts_and_approved_endpoints(self):
        view = self.driver.status()
        self.assertEqual(view["configured_endpoints"], 2)
        self.assertEqual(view["active_endpoints"], 1)
        self.assertNotIn("2026-12-01", json.dumps(view))

    async def test_fresh_voltage_cannot_authorize_an_expired_light_control(self):
        self.p.observe("1/6/0", True)
        self.p.ticks["power"] -= matter.FRESH_FOR
        self.p.observe("1/144/4", 230000)
        self.assertTrue(self.p.row()["online"])
        self.driver.link.call = AsyncMock()
        with self.assertRaisesRegex(Refusal, "offline"):
            await self.driver.command(dict(action="set", id=self.p.id, control="power", value=0))
        self.driver.link.call.assert_not_awaited()

    async def test_reconnect_discards_read_from_previous_online_session(self):
        async def bounce(*args, **kwargs):
            self.driver._event("node_updated", dict(self.node, available=False))
            self.driver._event("node_updated", self.node)
            return {"attributes": self.attrs}
        self.driver.link.call = bounce
        with self.assertRaisesRegex(Refusal, "offline"):
            await self.driver._refresh(self.p)
        self.assertFalse(self.driver.status()["devices"][0]["values"])

    async def test_policy_change_during_read_invalidates_projection(self):
        async def revoke(*args, **kwargs):
            self.driver.digest = "replaced"
            return {"attributes": self.attrs}
        self.driver.link.call = revoke
        with self.assertRaisesRegex(Refusal, "identity"):
            await self.driver._refresh(self.p)
        self.assertFalse(self.driver.status()["devices"][0]["values"])
        self.assertTrue(self.driver.failed)

    async def test_failed_read_retries_with_bounded_backoff(self):
        self.driver.link.call = AsyncMock(side_effect=Refusal("timeout"))
        for delay in (5,10,20,40,80,90,90):
            with self.assertRaises(Refusal):
                await self.driver._refresh(self.p)
            self.assertAlmostEqual(self.p.next_read-time.monotonic(), delay, delta=.5)
        self.driver.link.call = AsyncMock(return_value={"attributes":self.attrs})
        await self.driver._refresh(self.p)
        self.assertTrue(self.p.row()["online"])
        self.assertAlmostEqual(self.p.next_read-time.monotonic(),90,delta=.5)
        self.driver.link.call = AsyncMock(side_effect=Refusal("timeout"))
        with self.assertRaises(Refusal):
            await self.driver._refresh(self.p)
        self.assertAlmostEqual(self.p.next_read-time.monotonic(),5,delta=.5)
