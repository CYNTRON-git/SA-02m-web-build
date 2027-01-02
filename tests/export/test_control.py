"""Isolated bridge supervisor tests, including refresh vs revoke and stale child results."""
import asyncio
import json
from contextlib import ExitStack, nullcontext
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2] / "opt/sa02m-export"))
import control as ctrl

KEY = "a"*24
OTHER = "b"*24
REV = "f"*16
HOME = "1"*64


def actor(key=KEY):
    return dict(key=key, kind="light", name="Спальня", online=True, values={"power":True})


def config(**kwargs):
    return dict(dict(enabled=True, keys=[KEY], lan="eth0", revision=REV), **kwargs)


def meta(**kwargs):
    return dict(dict(ok=True, commissioned=True, window=False, count=1, endpoints={KEY:2}), **kwargs)


class Validation(unittest.IsolatedAsyncioTestCase):
    def test_config(self):
        for lan in ("eth0", "eth1", "br-sa"):
            self.assertEqual(ctrl.validate(config(lan=lan))["lan"], lan)
        for change in (dict(enabled="yes"), dict(keys=[]), dict(keys=[KEY,KEY]), dict(keys=[KEY.upper()]),
                       dict(keys=[1]), dict(keys=[f"{i:024x}" for i in range(33)]), dict(lan="wlan0"),
                       dict(revision="0"*15), dict(endpoint=42)):
            with self.subTest(change=change), self.assertRaises(ctrl.Denied):
                ctrl.validate(config(**change))

    def test_persistence(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"config.json"
            ctrl.save(p,config())
            self.assertEqual(p.stat().st_mode & 0o777,0o600)
            self.assertEqual(ctrl.Controller(Path(d),Path(d)).cfg,config())
            with patch.object(ctrl.os,"replace",side_effect=OSError), self.assertRaises(OSError):
                ctrl.save(p,config(lan="eth1"))
            self.assertEqual(json.loads(p.read_bytes()),config())

    def test_engine_can_traverse_the_persistent_directory(self):
        # The SDK runs as a dedicated user underneath a root-owned state
        # directory. A 0700 parent breaks every boot, even with a chowned child.
        import configparser
        config=configparser.ConfigParser(interpolation=None)
        config.read(Path(__file__).resolve().parents[2]/"etc/systemd/system/sa02m-export.service")
        service=config["Service"]
        mode=int(service["StateDirectoryMode"],8)
        self.assertTrue(mode & 1 or (service.get("Group")==ctrl.ENGINE_USER and mode & 8))
        self.assertFalse(mode & 0o022)

    def test_duplicate_config_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p = Path(d)/"config.json"
            p.write_text('{"enabled":true,"enabled":false,"keys":[],"lan":"eth0","revision":"' + REV + '"}')
            with self.assertRaises((ValueError,ctrl.Denied)):
                ctrl.Controller(Path(d),Path(d))


class Readback(unittest.TestCase):
    def attempt(self, receipt=None, final=None, delayed=False):
        self.calls=[]
        clock=[100.]
        def rpc(msg, _timeout):
            self.calls.append(msg)
            if msg.get("path")=="/lease":
                return {"lease":{"lease_id":"test"}}
            if msg.get("op")=="write":
                values = dict(command_id=msg["command_id"], status="observed", confirmation="mqtt_state")
                values.update(receipt or {})
                return dict(receipt=values)
            if msg=={"op":"snapshot"}:
                if delayed:
                    clock[0]+=6
                return dict(dict(revision=HOME,devices=[actor()]),**(final or {}))
            raise AssertionError("unexpected command or replay")
        with patch.object(ctrl.time,"monotonic",side_effect=lambda: clock[0]):
            return ctrl.command(KEY, {"power":True}, HOME, rpc)

    def test_full_readback(self):
        self.assertEqual(self.attempt(),{"power":True})
        self.assertEqual(sum(m.get("op")=="write" for m in self.calls),1)

    def test_stale_readback_rejected_without_second_write(self):
        for bad in (dict(status="rejected"), dict(status="outcome_unknown"), dict(command_id="other"),
                    dict(confirmation="broker_publish")):
            with self.subTest(bad=bad), self.assertRaises(ctrl.Denied):
                self.attempt(receipt=bad)
            self.assertEqual(len(self.calls),2)
        for bad in (dict(devices=[]), dict(devices=[actor(OTHER)]), dict(devices=[dict(actor(),online=False)]),
                    dict(devices=[dict(actor(),values={"power":False})]), dict(revision="2"*64)):
            with self.subTest(bad=bad), self.assertRaises(ctrl.Denied):
                self.attempt(final=bad)
            self.assertEqual(len(self.calls),3)

    def test_final_snapshot_outside_deadline_rejected(self):
        with self.assertRaises(ctrl.Denied):
            self.attempt(delayed=True)

    def test_timeout_never_retried(self):
        rpc=Mock(side_effect=[dict(lease=dict(lease_id="test")),TimeoutError()])
        with self.assertRaises(TimeoutError):
            ctrl.command(KEY,{"power":True},HOME,rpc)
        self.assertEqual(rpc.call_count,2)


class Supervisor(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.path=Path(tmp.name)
        self.c=ctrl.Controller(self.path,self.path)
        self.c.engine=Mock(request=AsyncMock(return_value=meta()),close=AsyncMock())
        self.c.state="online"
        self.c.cfg=config()
        self.c.rows={KEY:actor(), OTHER:actor(OTHER)}
        self.c.revision=HOME
        self.c.stamp=time.monotonic()
        self.c.refresh=AsyncMock()
        stack=ExitStack()
        self.addCleanup(stack.close)
        stack.enter_context(patch.object(ctrl,"ready",return_value=True))
        stack.enter_context(patch.object(ctrl,"guard",return_value=nullcontext()))
        stack.enter_context(patch.object(ctrl,"validate_lan"))
        stack.enter_context(patch.object(ctrl,"room",return_value=245))

    async def test_status_never_leaks_code(self):
        self.c.engine.request.return_value=meta(window=True,code="00001234567",qr="MT:FAKETEST1")
        with patch.object(ctrl,"qr_image",return_value=[]):
            opened=await self.c.submit(dict(action="open",revision=REV))
        self.assertIn("code",opened)
        for action in ("catalog","status"):
            result=await self.c.submit(dict(action=action))
            self.assertNotIn("code",result)
            self.assertNotIn("qr",result)
            self.assertNotIn("values",str(result))
        self.assertEqual(self.c.snapshot(),[actor()])

    async def test_bad_code_and_stale_close_stop_the_engine(self):
        engine=self.c.engine
        engine.request.return_value=meta(window=True,code='broken')
        with self.assertRaisesRegex(ctrl.Denied,'code'):
            await self.c.submit(dict(action='open',revision=REV))
        self.assertEqual([item.args[0] for item in engine.request.await_args_list],['open','close'])
        engine.close.assert_awaited_once()
        self.assertFalse(self.c.report()['window'])

    async def test_metadata_is_unambiguous(self):
        self.c.cfg=config(keys=[KEY,OTHER])
        for bad in (meta(endpoints={KEY:1}), meta(endpoints={KEY:65535}),
                    meta(endpoints={KEY:2,OTHER:2},count=2), meta(count=2),
                    meta(endpoints={"e"*24:8})):
            with self.subTest(bad=bad), self.assertRaises(ctrl.Denied):
                self.c.metadata(bad)

    async def test_write_requires_bound_current_matching_live_source(self):
        c=self.c
        with patch.object(ctrl,"command",return_value={"power":True}) as issue:
            for engine,key,values in [(object(),KEY,{"power":True}), (c.engine,OTHER,{"power":True}),
                                      (c.engine,KEY,{"brightness":87}), (c.engine,KEY,{"power":1}),
                                      (c.engine,KEY,{"power":True,"x":1})]:
                with self.assertRaises(ctrl.Denied):
                    await c.write(engine,dict(key=key,values=values))
            msg=dict(key=KEY,values={"power":True})
            c.rows[KEY]["online"]=False
            with self.assertRaises(ctrl.Denied):
                await c.write(c.engine,msg)
            c.rows[KEY]["online"]=True
            c.stamp-=13
            with self.assertRaises(ctrl.Denied):
                await c.write(c.engine,msg)
            issue.assert_not_called()
            c.stamp=time.monotonic()
            self.assertEqual(await c.write(c.engine,msg),{"power":True})
            issue.assert_called_once_with(KEY,{"power":True},HOME)

    async def test_cannot_start_a_write_during_revocation(self):
        entered,resume=asyncio.Event(),asyncio.Event()
        async def delayed_refresh():
            entered.set()
            await resume.wait()
        self.c.refresh=delayed_refresh
        task=asyncio.create_task(self.c.submit(dict(action="save",**config(keys=[OTHER]))))
        await asyncio.wait_for(entered.wait(),2)
        try:
            with patch.object(ctrl,"command",return_value={"power":True}) as issue:
                with self.assertRaises(ctrl.Denied):
                    await self.c.write(self.c.engine,dict(key=KEY,values={"power":True}))
                issue.assert_not_called()
        finally:
            resume.set()
            await task
        self.assertEqual(self.c.cfg["keys"],[OTHER])

    async def test_disabled_while_waiting_for_lock_never_launches(self):
        self.c.engine=None
        async with self.c.lock:
            task=asyncio.create_task(self.c.tick())
            await asyncio.sleep(0)
            self.c.cfg=config(enabled=False)
            self.c.state="off"
        with patch.object(ctrl,"Engine") as launch:
            await task
            launch.assert_not_called()
        self.assertEqual(self.c.state,"off")

    async def test_stale_revision_no_mutation(self):
        old=self.c.cfg.copy()
        with self.assertRaises(ctrl.Denied):
            await self.c.submit(dict(action="save",**config(revision="0"*16,lan="br-sa")))
        self.assertEqual(self.c.cfg,old)
        self.assertFalse(self.c.path.exists())

    async def test_retry_backoff_and_recovery(self):
        self.c.refresh.side_effect=OSError("simulated lost link")
        previous=self.c.engine
        await self.c.tick()
        previous.close.assert_awaited_once()
        self.assertEqual(self.c.state,"error")
        self.assertIsNone(self.c.engine)
        self.assertGreater(self.c.retry,time.monotonic())
        await self.c.tick()
        self.c.refresh.assert_awaited_once()
        self.c.retry=0
        self.c.refresh=AsyncMock()
        with patch.object(ctrl,"Engine",return_value=Mock(launch=AsyncMock(),request=AsyncMock(return_value=meta()))):
            await self.c.tick()
        self.assertEqual(self.c.state,"online")
        self.assertEqual(self.c.retry,0)

    async def test_duplicate_child_token_never_dispatches_again(self):
        owner=Mock(write=AsyncMock(return_value={"power":True}))
        engine=ctrl.Engine(owner)
        source=asyncio.StreamReader()
        engine.proc=Mock(stdout=source,returncode=None)
        engine.send=AsyncMock()
        task=asyncio.create_task(engine.receive())
        packet=ctrl.dumps(dict(op="write",token=1,key=KEY,values={"power":True}))+b"\n"
        for _ in range(2):
            source.feed_data(packet)
            for _ in range(6):
                await asyncio.sleep(0)
        source.feed_eof()
        await asyncio.wait_for(task,2)
        owner.write.assert_awaited_once()
