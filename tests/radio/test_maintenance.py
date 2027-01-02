"""Real zigpy backup state and PMG24 service races without touching a physical port."""
import asyncio
import fcntl
import json
import os
from pathlib import Path
import sys
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, patch

SOURCE = Path(__file__).resolve().parents[2] / "opt/sa02m-radio"
sys.path[:0] = [str(SOURCE), str(SOURCE / "vendor")]

import zigpy.state as state
from zigpy.backups import NetworkBackup
from zigpy.exceptions import NetworkNotFormed
import zigpy.types as t
from zigpy.zdo.types import LogicalType

import maintenance
import pmg24
from network import Refusal

ADAPTER = dict(id="a"*16, variant="sonoff", protocol="zigbee", stack="ember",
               name="SONOFF Dongle Plus MG24", persistent=True, generation="23",
               resource="b"*16, port="ttyUSB4", issue="")
ACTIVE = dict(role="ember", version="7.4.5.0", baud=115200)
TARGET = dict(role="thread", version="2.4.4", baud=460800)
IMAGE = dict(TARGET, sha256="c"*64, size=3, name="test.gbl", factory=False)


class Fixture(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.directory = Path(folder.name)

    def patch(self, obj, key, **kwargs):
        context = patch.object(obj, key, **kwargs)
        self.addCleanup(context.stop)
        return context.start()


class Backup(Fixture):
    async def asyncSetUp(self):
        self.path = self.directory / "fixture.backup"
        self.ieee = t.EUI64([71]*8)
        self.node = state.NodeInfo(nwk=t.NWK(0), ieee=self.ieee, logical_type=LogicalType.Coordinator)
        self.network = state.NetworkInfo(
            pan_id=t.PanId(0x3124), channel=15, extended_pan_id=t.ExtendedPanId([42]*8),
            channel_mask=t.Channels.from_channel_list([15]), security_level=5,
            network_key=state.Key(key=t.KeyData([73]*16), tx_counter=7700),
            children=[t.EUI64([11]*8)], nwk_addresses={t.EUI64([11]*8): t.NWK(0x5151)},
            key_table=[state.Key(key=t.KeyData([14]*16), partner_ieee=t.EUI64([11]*8))],
            source="fixture")
        self.formed = True
        self.calls = 0
        self.low = False
        self.fail = False
        self.patch(maintenance, "stable_port", return_value="/dev/fake-maintenance")
        cls = maintenance.controller("ember")
        factory = cls.new

        async def new(conf, **kwargs):
            # Real bellows configuration, state, backup serialisation, frame
            # counters and shutdown. Replace just the physical radio calls.
            app = await factory(conf, **kwargs)
            self.assertEqual(app.config["device"]["baudrate"], 460800)
            app.connect = AsyncMock()
            app._ezsp = SimpleNamespace(getEui64=AsyncMock(return_value=(self.ieee,)))
            app.disconnect = AsyncMock()

            async def load(*, load_devices):
                self.assertTrue(load_devices)
                if not self.formed:
                    raise NetworkNotFormed("Node is not part of a network")
                app.state.node_info = self.node
                app.state.network_info = self.network

            async def write(*, node_info, network_info):
                self.assertIs(maintenance.read_private(self.path)["ready"], False)
                self.calls += 1
                if getattr(self,'attempt_rename',False):
                    await app._ezsp.write_custom_eui64(self.ieee, burn_into_userdata=True)
                if self.fail:
                    raise TimeoutError
                self.assertEqual(network_info.network_key.tx_counter, self.network.network_key.tx_counter + 10000)
                if not self.low:
                    self.network = network_info
                    if getattr(self,'damage',None):
                        import copy
                        self.network = copy.deepcopy(network_info)
                        self.damage(self.network)
                self.node = node_info
                self.formed = True

            app.load_network_info = load
            app.write_network_info = write
            return app

        self.patch(cls, "new", side_effect=new)

    async def run_operation(self, **kwargs):
        return await maintenance.zigbee(ADAPTER, 460800, self.path, **kwargs)

    async def test_real_bellows_backup_manager_roundtrip(self):
        self.assertTrue(await self.run_operation())
        self.assertEqual(self.path.stat().st_mode & 0o777, 0o600)
        doc = maintenance.read_private(self.path)
        backup = NetworkBackup.from_dict(doc["data"])
        self.assertEqual(backup.node_info.ieee, self.ieee)
        self.assertEqual(backup.network_info.key_table, self.network.key_table)
        self.assertEqual(backup.network_info.children, self.network.children)
        self.assertEqual(backup.network_info.nwk_addresses, self.network.nwk_addresses)
        self.assertEqual(doc["adapter"], ADAPTER["id"])
        self.assertTrue(doc["ready"])
        self.formed = False
        self.assertTrue(await self.run_operation(restore=True))
        current = NetworkBackup.from_dict(maintenance.read_private(self.path)["data"])
        self.assertTrue(current.supersedes(backup))
        self.assertEqual(current.network_info.network_key.tx_counter, 17700)
        self.assertEqual(self.calls, 1)

    async def test_never_replace_existing_network(self):
        await self.run_operation()
        with self.assertRaisesRegex(Refusal, "not_empty"):
            await self.run_operation(restore=True)
        self.assertEqual(self.calls, 0)

    async def test_no_network_no_implicit_form(self):
        self.formed = False
        with self.assertRaisesRegex(Refusal, "not_formed"):
            await self.run_operation()
        self.assertFalse(await self.run_operation(empty_ok=True))
        self.assertFalse(self.path.exists())
        self.assertEqual(self.calls, 0)

    async def test_only_saved_ieee_and_usb(self):
        await self.run_operation()
        self.formed = False
        self.ieee = t.EUI64([77]*8)
        with self.assertRaisesRegex(Refusal, "identity"):
            await self.run_operation(restore=True)
        self.assertEqual(self.calls, 0)
        with self.assertRaisesRegex(Refusal, "backup"):
            await maintenance.zigbee(dict(ADAPTER, id="d"*16), 460800, self.path, restore=True)
        self.assertEqual(self.calls, 0)

    async def test_timeout_consumes_restore_grant(self):
        await self.run_operation()
        self.formed = False
        self.fail = True
        with self.assertRaises(TimeoutError):
            await self.run_operation(restore=True)
        self.assertFalse(maintenance.read_private(self.path)["ready"])
        with self.assertRaisesRegex(Refusal, "backup"):
            await self.run_operation(restore=True)
        self.assertEqual(self.calls, 1)

    async def test_stale_readback_blocks_retry(self):
        await self.run_operation()
        self.formed = False
        self.low = True
        with self.assertRaisesRegex(Refusal, "verify"):
            await self.run_operation(restore=True)
        self.assertFalse(maintenance.read_private(self.path)["ready"])
        self.assertEqual(self.calls, 1)

    async def test_immutable_identity_across_stack_reset(self):
        await self.run_operation()
        self.formed = False
        self.attempt_rename = True
        with self.assertRaisesRegex(Refusal,'identity'):
            await self.run_operation(restore=True)
        self.assertFalse(maintenance.read_private(self.path)['ready'])

    async def test_fail_closed_on_partial_restore(self):
        for damage in (lambda n: n.children.clear(), lambda n: n.nwk_addresses.clear(),
                       lambda n: n.key_table.clear(), lambda n: setattr(n.network_key, 'seq', 3),
                       lambda n: n.stack_specific.clear()):
            self.formed = True
            self.network.children = [t.EUI64([11]*8)]
            self.network.nwk_addresses = {t.EUI64([11]*8):t.NWK(0x5151)}
            self.network.key_table = [state.Key(key=t.KeyData([14]*16), partner_ieee=t.EUI64([11]*8))]
            self.network.network_key.seq=2
            self.network.stack_specific = {'ezsp':{'hashed_tclk':'ab'*16}}
            await self.run_operation()
            saved=maintenance.read_private(self.path)
            self.formed=False
            self.damage=damage
            with self.assertRaisesRegex(Refusal,'verify'):
                await self.run_operation(restore=True)
            self.assertEqual(maintenance.read_private(self.path),dict(saved,ready=False))

    async def test_prohibit_counter_overflow(self):
        self.network.network_key.tx_counter=0xffffffff-9999
        await self.run_operation()
        self.formed=False
        with self.assertRaisesRegex(Refusal,'backup'):
            await self.run_operation(restore=True)
        self.assertEqual(self.calls,0)

    async def test_denied_backup_permissions(self):
        await self.run_operation()
        self.formed = False
        self.path.chmod(0o644)
        with self.assertRaisesRegex(Refusal, "backup"):
            await self.run_operation(restore=True)
        self.assertEqual(self.calls, 0)


    async def test_foreign_radio_never_overwrites_the_saved_network(self):
        await self.run_operation()
        old = self.path.read_bytes()
        self.ieee = t.EUI64([95]*8)
        self.node.ieee = self.ieee
        with self.assertRaisesRegex(Refusal, "identity"):
            await self.run_operation(empty_ok=True)
        self.assertEqual(self.path.read_bytes(), old)

    async def test_corrupt_payload_refused_before_destructive_restore(self):
        await self.run_operation()
        self.formed = False
        doc = maintenance.read_private(self.path)
        doc["data"]["network_info"]["channel"] = 20
        maintenance.store(self.path, doc)
        with self.assertRaisesRegex(Refusal, "backup"):
            await self.run_operation(restore=True)
        self.assertEqual(self.calls, 0)

    async def test_legacy_backup_and_explicit_consumption(self):
        await self.run_operation()
        doc = maintenance.read_private(self.path)
        del doc["sha256"]
        maintenance.store(self.path, doc)
        self.formed = False
        self.assertTrue(await self.run_operation(restore=True))
        self.assertEqual(self.calls, 1)
        self.assertIn("sha256", maintenance.read_private(self.path))

    async def test_incomplete_child_table_blocks_erasure(self):
        self.network.nwk_addresses.clear()
        with self.assertRaisesRegex(Refusal, "backup"):
            await self.run_operation(empty_ok=True)
        self.assertFalse(self.path.exists())

    async def test_consumption_fsync_failure_never_calls_radio(self):
        await self.run_operation()
        self.formed = False
        self.patch(maintenance.os, "fsync", side_effect=[None,OSError("directory sync failed")])
        with self.assertRaisesRegex(Refusal, "backup"):
            await self.run_operation(restore=True)
        self.assertFalse(maintenance.read_private(self.path)["ready"])
        self.assertEqual(self.calls, 0)

    async def test_staged_readback_error_preserves_previous_backup(self):
        await self.run_operation()
        old = self.path.read_bytes()
        read = maintenance.read_private

        def broken(path):
            return None if path.name.startswith(".") else read(path)

        self.patch(maintenance, "read_private", side_effect=broken)
        with self.assertRaisesRegex(Refusal, "backup"):
            await self.run_operation(empty_ok=True)
        self.assertEqual(self.path.read_bytes(), old)
        self.assertEqual(list(self.directory.iterdir()), [self.path])

    async def test_counter_headroom_required_for_automatic_flash(self):
        self.network.network_key.tx_counter = 0xffffffff - 1
        with self.assertRaisesRegex(Refusal, "backup"):
            await self.run_operation(empty_ok=True)
        self.assertFalse(self.path.exists())


class Owner(Fixture):
    def setUp(self):
        super().setUp()
        self.lock = self.directory / "change.lock"
        self.lock.touch()
        self.rows = [dict(ADAPTER)]
        self.slot = SimpleNamespace(selected="", port=None)
        self.hub = SimpleNamespace(usb=self.rows, selected="", port=None, directory=self.directory,
                                   slots={"thread": self.slot}, probe=lambda:self.rows,
                                   inventory=lambda:iter(self.rows))
        self.manager = maintenance.Maintenance(self.hub, self.lock)
        self.patch(pmg24, "available", return_value=True)
        self.probe = self.patch(pmg24, "probe", return_value=ACTIVE)
        self.write = self.patch(pmg24, "flash", return_value=TARGET)
        self.patch(pmg24, "identify", return_value=IMAGE)
        # This mock represents an unformed coordinator. A formed one must
        # produce an actual, readable backup before the write can proceed.
        self.backup = self.patch(maintenance, "zigbee", new_callable=AsyncMock, return_value=False)

    def request(self, op, payload=None, **options):
        fields = dict(action="pmg24", operation=op, adapter=ADAPTER["id"],
                      generation=ADAPTER["generation"])
        fields.update(options)
        return self.manager.request(fields, payload)

    async def check(self):
        self.assertTrue(self.request("probe")["ok"])
        await self.manager.task
        self.assertEqual(self.manager.job["state"], "done")

    async def stage(self):
        await self.check()
        stage = self.request("stage", b"gbl", size=3)
        self.assertTrue(stage["ok"])
        self.assertNotIn(stage["ticket"], json.dumps(self.manager.public()))
        return dict(ticket=stage["ticket"], confirm=True, sha256=stage["image"]["sha256"])

    async def test_no_activation_from_status_or_catalog(self):
        self.manager.public()
        self.manager.request(dict(action="pmg24", operation="catalog"))
        self.probe.assert_not_called()
        self.write.assert_not_called()
        self.assertEqual(self.request("stage", b"gbl", size=3)["error"], "probe")

    async def test_owner_stays_busy_until_descriptor_closed(self):
        self.slot.port = dict(ADAPTER, id="a4"*8)
        self.assertEqual(self.request("probe")["error"], "busy")
        self.slot.port = None
        self.hub.selected = ADAPTER["id"]
        self.assertEqual(self.request("probe")["error"], "busy")
        self.hub.selected = ""
        with self.lock.open("rb") as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            self.assertEqual(self.request("probe")["error"], "busy")
        self.probe.assert_not_called()

    async def test_one_write_and_no_replay(self):
        params = await self.stage()
        self.assertFalse(self.request("flash", **dict(params, confirm=False))["ok"])
        self.assertFalse(self.request("flash", **dict(params, sha256="0"*64))["ok"])
        self.assertTrue(self.request("flash", **params)["ok"])
        self.assertEqual(self.request("flash", **params)["error"], "busy")
        await self.manager.task
        self.assertFalse(self.request("flash", **params)["ok"])
        self.assertEqual(self.manager.job["state"], "done")
        self.backup.assert_awaited_once()
        self.write.assert_called_once()

    async def test_changed_generation_drops_ticket(self):
        params = await self.stage()
        self.rows[0] = dict(ADAPTER, generation="24")
        self.assertFalse(self.request("flash", **params)["ok"])
        self.assertFalse(self.request("flash", **params, generation="24")["ok"])
        self.write.assert_not_called()

    async def test_different_app_after_probe_denies_write(self):
        params = await self.stage()
        self.probe.return_value = dict(ACTIVE, baud=460800)
        self.assertTrue(self.request("flash", **params)["ok"])
        await self.manager.task
        self.assertEqual(self.manager.job["error"], "changed")
        self.write.assert_not_called()
        self.backup.assert_not_called()

    async def test_backup_failure_blocks_exclusive_flash(self):
        params = await self.stage()
        self.backup.side_effect = Refusal("backup")
        self.assertTrue(self.request("flash", **params)["ok"])
        await self.manager.task
        self.assertEqual(self.manager.job["error"], "backup")
        self.write.assert_not_called()
        self.assertFalse(self.manager.resource)
        self.assertFalse(self.request("flash", **params)["ok"])

    async def test_write_error_persists_interruption(self):
        params = await self.stage()
        self.write.side_effect = pmg24.Error("write")
        self.assertTrue(self.request("flash", **params)["ok"])
        await self.manager.task
        self.assertEqual(self.manager.job["error"], "write")
        self.assertEqual(maintenance.read_private(self.manager.files(ADAPTER)[0]), {"interrupted": True})
        self.assertFalse(self.request("flash", **params)["ok"])
        self.write.assert_called_once()

    async def test_unplug_during_probe(self):
        start, finish = threading.Event(), threading.Event()
        def pause(*args, **kwargs):
            start.set()
            finish.wait(5)
            return ACTIVE
        self.probe.side_effect = pause
        try:
            self.assertTrue(self.request("probe")["ok"])
            self.assertTrue(await asyncio.to_thread(start.wait, 4))
            self.rows.clear()
            self.assertFalse(self.request("probe")["ok"])
        finally:
            finish.set()
        await self.manager.task
        self.assertEqual(self.manager.job["error"], "changed")
        self.assertFalse(self.manager.resource)
        self.assertNotIn(ADAPTER["id"], self.manager.checked)

    async def test_stale_profile_replaced_only_after_probe(self):
        profile, backup = self.manager.files(ADAPTER)
        maintenance.store(profile, dict(TARGET))
        self.assertFalse(self.manager.public()["adapters"][ADAPTER["id"]]["verified"])
        self.assertEqual(self.request("backup")["error"], "probe")
        await self.check()
        state = self.manager.public()["adapters"][ADAPTER["id"]]
        self.assertTrue(state["verified"])
        self.assertEqual(state["firmware"], ACTIVE)
        self.assertEqual(maintenance.read_private(profile), ACTIVE)
        self.assertFalse(backup.exists())

    async def test_lost_or_missing_backup_after_shutdown_denies_flash(self):
        for value in (True,None,1):
            params = await self.stage()
            self.backup.return_value = value
            self.assertTrue(self.request("flash", **params)["ok"])
            await self.manager.task
            self.assertEqual(self.manager.job["error"], "backup")
        self.write.assert_not_called()

    async def test_wrong_verified_version_never_commits_profile(self):
        params = await self.stage()
        self.write.return_value = dict(TARGET, version="2.4.40")
        self.assertTrue(self.request("flash", **params)["ok"])
        await self.manager.task
        self.assertEqual(self.manager.job["error"], "verify")
        self.assertEqual(maintenance.read_private(self.manager.files(ADAPTER)[0]),{"interrupted":True})
        self.assertFalse(self.manager.public()["adapters"][ADAPTER["id"]]["verified"])
        self.assertFalse(self.request("flash", **params)["ok"])
        self.write.assert_called_once()

    async def test_late_profile_rename_failure_requires_new_probe(self):
        params = await self.stage()
        replacement = os.replace
        calls = []

        def fail(source,target):
            calls.append(source)
            if len(calls) == 2:
                raise OSError("simulated power loss")
            replacement(source, target)

        self.patch(maintenance.os, "replace", side_effect=fail)
        self.assertTrue(self.request("flash", **params)["ok"])
        await self.manager.task
        self.assertEqual(self.manager.job["error"], "backup")
        self.write.assert_called_once()
        self.assertEqual(maintenance.read_private(self.manager.files(ADAPTER)[0]),{"interrupted":True})
        restarted = maintenance.Maintenance(self.hub, self.lock)
        row = restarted.public()["adapters"][ADAPTER["id"]]
        self.assertFalse(row["verified"])
        self.assertIsNone(row["firmware"])

    async def test_lock_must_be_regular_and_single_link(self):
        link = self.directory / "other-lock"
        link.hardlink_to(self.lock)
        self.assertFalse(self.request("probe")["ok"])
        self.probe.assert_not_called()

    async def test_cancelled_write_holds_lock_until_subprocess_exits(self):
        params = await self.stage()
        started,release = threading.Event(),threading.Event()
        def upload(*args,**kwargs):
            started.set()
            release.wait(5)
            return TARGET
        self.write.side_effect = upload
        try:
            self.assertTrue(self.request("flash",**params)["ok"])
            self.assertTrue(await asyncio.to_thread(started.wait,4))
            self.manager.task.cancel()
            await asyncio.sleep(.02)
            self.assertEqual(self.manager.resource,ADAPTER["resource"])
            self.assertEqual(self.request("probe")["error"],"busy")
            with self.lock.open("rb") as handle:
                with self.assertRaises(BlockingIOError):
                    fcntl.flock(handle,fcntl.LOCK_EX|fcntl.LOCK_NB)
        finally:
            release.set()
        with self.assertRaises(asyncio.CancelledError):
            await self.manager.task
        self.assertFalse(self.manager.resource)
        self.assertEqual(self.manager.job["error"],"changed")
        self.assertFalse(self.request("flash",**params)["ok"])
        self.write.assert_called_once()
