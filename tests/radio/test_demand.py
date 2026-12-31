"""Deterministic USB snapshots and service transitions without systemd or hardware."""
from itertools import pairwise
import os
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
import demand

CORE = "sa02m-radio.service"
BLUE = "bluetooth.service"
THREAD = "sa02m-thread.service"
PROXY = "sa02m-matter-proxy.socket"
ZW_ID, MESH_ID, OT_ID = "1"*16, "2"*16, "3"*16
ZJS = f"sa02m-zjs@{ZW_ID}.service"
MESH = f"sa02m-mesh@{MESH_ID}.service"


def radio(uid, protocol, stack, resource, **attrs):
    item = dict(id=uid, protocol=protocol, stack=stack, resource=resource,
                issue="", persistent=True, generation="41", port="ttyUSB0")
    return {**item, **attrs}


ZW = radio(ZW_ID, "zwave", "zwave", "a"*16, variant="uzb")
RCP = radio(OT_ID, "thread", "otrcp", "b"*16, variant="sonoff")
ZIGBEE = radio("4"*16, "zigbee", "ember", RCP["resource"], variant="sonoff")
BLE = radio("5"*16, "ble", "bluez", "c"*16, variant="bt500", port="hci1")
BEACON = dict(BLE, id=MESH_ID, protocol="mesh", stack="mesh")


class Policy(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.file = Path(tmp.name) / "policy.json"
        self.enterContext(patch.object(demand, "POLICY", self.file))

    def policy(self, owner=0):
        # Keep real file permissions, link count, type and size on unprivileged CI.
        fstat = os.fstat

        def credentials(fd):
            fields = list(fstat(fd))
            fields[4] = owner
            return os.stat_result(fields)

        with patch.object(demand.os, "fstat", side_effect=credentials):
            return demand.policy()

    def write(self, data):
        self.file.write_bytes(data)
        self.file.chmod(0o644)

    def rejected(self, owner=0):
        cfg = self.policy(owner)
        self.assertEqual(cfg, {"disabled": ["all"]})
        self.assertEqual(demand.targets([BLE, RCP, ZW], cfg), set())

    def test_only_absent_or_explicit_empty_policy_uses_defaults(self):
        self.assertEqual(self.policy(), {})
        self.write(b"{}")
        self.assertEqual(self.policy(), {})
        self.write(b'{"matter":"network","disabled":["usb","mesh"]}')
        self.assertEqual(self.policy(), dict(matter="network", disabled=["usb", "mesh"]))

    def test_malformed_duplicate_and_unauthorized_fields_fail_closed(self):
        for data in (b"", b"null", b"[]", b"{", b"{}{}", b'{"matter":"\xff"}',
                     b'{"disabled":["all"],"disabled":[]}',
                     b'{"matter":"thread","matter":"network"}',
                     b'{"disabled":"all"}', b'{"disabled":null}', b'{"disabled":[false]}',
                     b'{"disabled":["zigbe"]}', b'{"matter":[]}', b'{"matter":"on"}',
                     b'{"zjs":[]}', b'{"thread":""}', b'{"mesh":""}', b'{"start":"nginx.service"}'):
            with self.subTest(data=data):
                self.write(data)
                self.rejected()

    def test_size_owner_and_write_permissions(self):
        self.write(b"{}" + b" " * 4094)
        self.assertEqual(self.policy(), {})
        self.write(b"{}" + b" " * 4095)
        self.rejected()
        self.write(b'{"matter":"network"}')
        self.rejected(owner=1001)
        for mode in (0o664, 0o606):
            with self.subTest(mode=mode):
                self.file.chmod(mode)
                self.rejected()

    def test_reject_regular_and_dangling_symlinks_and_multiple_links(self):
        target = self.file.with_name("alternate.json")
        target.write_bytes(b'{"matter":"network"}')
        target.chmod(0o600)
        self.file.symlink_to(target)
        self.rejected()
        self.file.unlink()
        self.file.hardlink_to(target)
        self.rejected()
        self.file.unlink()
        self.file.symlink_to(target.with_name("missing"))
        self.rejected()


class Targets(unittest.TestCase):
    def test_default_and_diagnostic_visibility(self):
        self.assertEqual((demand.CORE, demand.BLUE, demand.THREAD), (CORE, BLUE, THREAD))
        self.assertEqual(demand.targets([], {}), set())
        dfu = radio("6"*16, "usb", "dfu", "d"*16, issue="dfu", variant="nordic")
        for item in (dfu, ZIGBEE, RCP, ZW, dict(BLE, issue="driver", port="")):
            with self.subTest(profile=item["stack"]):
                self.assertEqual(demand.targets([item], {}), {CORE})
                self.assertEqual(demand.targets([item], {"disabled": ["all"]}), set())

    def test_exact_zwave_owner_only(self):
        cfg = {"zjs": [ZW_ID]}
        self.assertEqual(demand.targets([ZW], cfg), {CORE, ZJS})
        for altered in (dict(persistent=False), dict(issue="ambiguous"),
                        dict(issue="driver"), dict(id="e"*16), dict(protocol="zigbee")):
            with self.subTest(altered=altered):
                self.assertEqual(demand.targets([dict(ZW, **altered)], cfg), {CORE})
        for uid in ("x"*16, "A"*16, "", "012", ZW_ID+"\n", ZW_ID+".service", "../nginx"):
            with self.subTest(uid=uid):
                self.assertEqual(demand.targets([dict(ZW, id=uid)], {"zjs": [uid]}), {CORE})

    def test_mesh_claim_suppresses_only_the_same_hci(self):
        self.assertEqual(demand.targets([BLE, BEACON], {}), {CORE, BLUE})
        cfg = {"mesh": MESH_ID}
        for pair in ([BLE, BEACON], [BEACON, BLE]):
            self.assertEqual(demand.targets(pair, cfg), {CORE, MESH})
            other = dict(BLE, resource="d"*16, id="7"*16, port="hci0")
            self.assertEqual(demand.targets([*pair, other], cfg), {CORE, MESH, BLUE})

    def test_matter_network_and_thread_are_distinct(self):
        self.assertEqual(demand.targets([], {"matter": "network"}), {CORE, PROXY})
        cfg = {"matter": "thread", "thread": OT_ID}
        self.assertEqual(demand.targets([], cfg), set())
        self.assertEqual(demand.targets([ZIGBEE, RCP], cfg), {CORE, THREAD, PROXY})
        self.assertEqual(demand.targets([RCP], {"thread": OT_ID}), {CORE, THREAD})
        for altered in (dict(stack="otcli"), dict(issue="busy"), dict(id="8"*16)):
            with self.subTest(altered=altered):
                self.assertEqual(demand.targets([dict(RCP, **altered)], cfg), {CORE})

    def test_disable_is_scoped_and_overrides_selection(self):
        cfg = dict(matter="thread", thread=OT_ID, mesh=MESH_ID, zjs=[ZW_ID])
        items = [RCP, ZIGBEE, ZW, BLE, BEACON]
        self.assertEqual(demand.targets(items, dict(cfg, disabled=["all"])), set())
        self.assertEqual(demand.targets(items, dict(cfg, disabled=["thread"])), {CORE, MESH, ZJS})
        self.assertEqual(demand.targets(items, dict(cfg, disabled=["matter"])), {CORE, MESH, ZJS, THREAD})
        for row in items:
            with self.subTest(protocol=row["protocol"]):
                self.assertEqual(demand.targets([row], dict(cfg, disabled=[row["protocol"]])), set())
        self.assertEqual(demand.targets([], dict(matter="network", disabled=["matter"])), set())


class Schedule(unittest.TestCase):
    def setUp(self):
        self.clock = demand.Scheduler()

    def check(self, now, wanted, active, *expected):
        self.assertCountEqual(self.clock.tick(now, set(wanted), set(active)), expected)

    def test_never_issues_commands_for_arbitrary_units(self):
        invalid = {"nginx.service", "sa02m-radio.socket", "sa02m-matter.service",
                   "sa02m-zjs@.service", "sa02m-mesh@abcd.service", ZJS + ".bak", MESH + "\n"}
        self.check(0, invalid, {})
        self.check(2, invalid, {})
        self.check(200, invalid, {})
        self.check(201, {}, invalid)
        self.check(220, {}, invalid)

    def test_core_starts_first_and_stops_last(self):
        units = {CORE, THREAD, PROXY, ZJS}
        self.check(0, units, {})
        starts = self.clock.tick(2, units, set())
        self.assertCountEqual(starts, [("start", unit) for unit in units])
        self.assertEqual(starts[0], ("start", CORE))
        self.check(3, {}, units)
        stops = self.clock.tick(15, set(), units)
        self.assertCountEqual(stops, [("stop", unit) for unit in units])
        self.assertEqual(stops[-1], ("stop", CORE))

    def test_debounce_loss_and_reappearance(self):
        self.check(0, {CORE}, {})
        self.check(1, {}, {})
        self.check(2, {CORE}, {})
        self.check(3.99, {CORE}, {})
        self.check(4, {CORE}, {}, ("start", CORE))
        self.check(5, {CORE}, {CORE})
        self.check(6, {}, {CORE})
        self.check(17.99, {}, {CORE})
        self.check(18, {CORE}, {CORE})
        self.check(20, {}, {CORE})
        self.check(31.99, {}, {CORE})
        self.check(32, {}, {CORE}, ("stop", CORE))
        self.check(33, {}, {})
        self.check(60, {}, {})

    def test_foreign_services_survive_loss_and_scheduler_restart(self):
        existing = {BLUE, ZJS, "mosquitto.service", "nginx.service"}
        self.check(0, {BLUE, ZJS, CORE}, existing)
        self.check(2, {BLUE, ZJS, CORE}, existing, ("start", CORE))
        self.check(3, {}, existing | {CORE})
        self.check(15, {}, existing | {CORE}, ("stop", CORE))
        self.check(45, {}, existing)
        self.clock = demand.Scheduler()
        for now in (50, 90, 300):
            self.check(now, {}, existing | {CORE})

    def test_another_owner_started_during_debounce(self):
        self.check(0, {THREAD}, {})
        self.check(1, {THREAD}, {THREAD})
        self.check(2, {THREAD}, {THREAD})
        self.check(3, {}, {THREAD})
        self.check(15, {}, {THREAD})
        self.check(130, {}, {THREAD})

    def test_stop_failure_is_rate_limited_and_recovers(self):
        self.check(0, {CORE}, {})
        self.check(2, {CORE}, {}, ("start", CORE))
        self.check(3, {CORE}, {CORE})
        self.check(4, {}, {CORE})
        self.check(16, {}, {CORE}, ("stop", CORE))
        self.check(16.1, {}, {CORE})
        self.check(17, {}, {CORE})
        self.check(137, {}, {CORE}, ("stop", CORE))
        self.check(138, {}, {})
        self.check(300, {}, {CORE})
        self.check(315, {}, {CORE})

    def test_crash_backoff_bounded_and_independent(self):
        starts = []
        for now in range(650):
            wanted = {CORE, BLUE} if now >= 12 else {CORE}
            active = {BLUE} if now >= 15 else set()
            actions = self.clock.tick(now, wanted, active)
            self.assertIsInstance(actions, list)
            core = [action for action in actions if action[1] == CORE]
            if core:
                self.assertEqual(core, [("start", CORE)])
                starts.append(now)
            self.assertEqual([action for action in actions if action[1] != CORE],
                             [("start", BLUE)] if now == 14 else [])
        self.assertEqual(starts[0], 2)
        self.assertGreaterEqual(len(starts), 6)
        periods = [b-a for a, b in pairwise(starts)]
        self.assertTrue(all(8 <= gap <= 120 for gap in periods), periods)
        self.assertGreater(max(periods), periods[0])
        self.assertLessEqual(649 - starts[-1], 120)

    def test_backoff_reset_requires_full_minute_of_continuous_readiness(self):
        for duration in (59.99, 60):
            with self.subTest(duration=duration):
                self.clock = demand.Scheduler()
                self.check(0, {CORE}, {})
                # Reach the 120-second retry window before the first success.
                for attempt in (2, 10, 26, 58, 122):
                    self.check(attempt, {CORE}, {}, ("start", CORE))
                self.check(123, {CORE}, {CORE})
                self.check(123+duration, {CORE}, {CORE})
                if duration < 60:
                    self.check(184, {CORE}, {})
                    self.check(242, {CORE}, {}, ("start", CORE))
                else:
                    self.check(184, {CORE}, {}, ("start", CORE))
                    self.check(192, {CORE}, {}, ("start", CORE))

    def test_flapping_must_not_reset_retry_until_stable(self):
        starts = []
        for now in range(380):
            # Each attempted service survives exactly one tick.
            active = {CORE} if starts and now == starts[-1]+1 else set()
            actions = self.clock.tick(now, {CORE}, active)
            if actions:
                self.assertEqual(actions, [("start", CORE)])
                starts.append(now)
        self.assertGreaterEqual(len(starts), 4)
        waits = [b-a for a, b in pairwise(starts)]
        self.assertGreater(max(waits), waits[0])
        for now in range(380, 445):
            self.check(now, {CORE}, {CORE})
        retries = []
        for now in range(445, 468):
            actions = self.clock.tick(now, {CORE}, set())
            if actions:
                self.assertEqual(actions, [("start", CORE)])
                retries.append(now)
        self.assertGreaterEqual(len(retries), 2)
        self.assertGreaterEqual(retries[1]-retries[0], 8)
        self.assertLessEqual(retries[1]-retries[0], waits[0])
