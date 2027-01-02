"""No live credentials, SDK or system paths. Account checks run against fixture ownership."""
import asyncio
from contextlib import ExitStack, nullcontext
import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import AsyncMock, Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"opt/sa02m-export"))
import control
import identity

KEY='1'*24
REV='a'*16


class Files(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        base = Path(tmp.name).resolve()
        self.config,self.store,self.active = base/'profile',base/'state',base/'active'
        self.data = b'QA-only invalid credentials'
        self.path = self.config/'credential.json'
        self.pin = self.store/'production.lock'
        stack = ExitStack()
        self.addCleanup(stack.close)
        for name,value in (('CONFIG',self.config),('STATE',self.store),('ACTIVE',self.active),('UID',os.getuid())):
            stack.enter_context(patch.object(identity,name,value))
        # A fixture directory can inherit a group different from the effective group.
        stack.enter_context(patch.object(identity,'GID',base.stat().st_gid))

    def test_missing_is_test_but_partial_is_never_test(self):
        self.assertEqual(identity.status(),'test')
        self.config.mkdir(mode=0o700)
        self.assertEqual(identity.status(),'invalid')
        identity.retain(self.data)
        self.assertEqual(identity.status(),'production')
        self.path.unlink()
        self.assertEqual(identity.status(),'invalid')
        self.config.rmdir()
        self.assertEqual(identity.status(),'invalid')
        identity.retain(self.data)
        self.assertEqual(identity.status(),'production')

    def test_sealed_descriptor(self):
        identity.retain(self.data)
        with identity.credentials() as (mode,fds):
            self.assertEqual(mode,'production')
            fd,=fds
            self.assertEqual(os.read(fd,1024),self.data)
            with self.assertRaises(OSError):
                os.write(fd,b'w')
        with self.assertRaises(OSError):
            os.fstat(fd)
        with self.assertRaises(identity.Invalid):
            identity.retain(b'not the approved record')

    def test_permission_content_link_and_fifo(self):
        identity.retain(self.data)
        self.path.chmod(0o644)
        self.assertEqual(identity.status(),'invalid')
        self.path.chmod(0o600)
        self.path.write_bytes(b'wrong')
        self.assertEqual(identity.status(),'invalid')
        self.path.write_bytes(self.data)
        extra=self.store/'extra'
        os.link(self.path,extra)
        self.assertEqual(identity.status(),'invalid')
        self.path.unlink()
        self.path.symlink_to(extra)
        self.assertEqual(identity.status(),'invalid')
        self.path.unlink()
        os.mkfifo(self.path)
        self.assertEqual(identity.status(),'invalid')

    def test_first_install_requires_quiescence(self):
        self.active.touch()
        with self.assertRaises(identity.Invalid):
            identity.retain(self.data)
        self.active.unlink()
        self.store.mkdir()
        self.store.chmod(0o711)
        (self.store/'fabric').mkdir()
        with self.assertRaises(identity.Invalid):
            identity.retain(self.data)
        (self.store/'fabric').rmdir()
        identity.atomic(self.store/'config.json',b'{"enabled":true}')
        with self.assertRaises(identity.Invalid):
            identity.retain(self.data)
        self.assertFalse(self.config.exists())

    def test_lost_power_between_writes(self):
        save=identity.atomic
        def interrupt(path,data):
            if path==self.path:
                raise OSError
            save(path,data)
        with patch.object(identity,'atomic',interrupt), self.assertRaises(OSError):
            identity.retain(self.data)
        self.assertEqual(identity.status(),'invalid')
        with self.assertRaises(identity.Invalid):
            identity.retain(self.data+b'changed')
        identity.retain(self.data)
        self.assertEqual(identity.status(),'production')

    def test_production_record_never_transits_argv_or_env(self):
        identity.retain(self.data)
        runner=Mock(return_value=Mock(returncode=0, stdout=json.dumps(
            dict(ok=True,attestation='production',vendorId=1,productId=2,serialNumber='fixture')).encode()))
        with patch.object(identity.pwd,'getpwnam',return_value=Mock(pw_uid=10,pw_gid=11)), \
             patch.object(identity.os,'chown'), patch.object(identity.subprocess,'run',runner):
            self.assertEqual(identity.sdk_check(self.path),self.data)
        args,kw=runner.call_args
        self.assertNotIn(str(self.path),str(args))
        self.assertNotIn(self.data.decode(),str(kw))
        self.assertEqual(len(kw['pass_fds']),1)
        self.assertEqual(kw['extra_groups'],[])


class Supervisor(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        path=Path(tmp.name)
        self.c=control.Controller(path,path)
        self.c.cfg=dict(enabled=True,keys=[KEY],revision=REV,lan='eth0')
        self.c.rows={KEY:dict(key=KEY,name='Fixture',kind='light',online=True,values={'power':True})}
        self.c.stamp=time.monotonic()
        self.c.refresh=AsyncMock()
        self.engine=Mock(launch=AsyncMock(),close=AsyncMock(),mode='test')
        self.engine.request=AsyncMock(return_value=dict(count=1,endpoints={KEY:3},window=False))
        stack=ExitStack()
        self.addCleanup(stack.close)
        for name,value in [('Engine',self.engine),('room',245),('guard',nullcontext()),('ready',True)]:
            stack.enter_context(patch.object(control,name,return_value=value))
        stack.enter_context(patch.object(control,'validate_lan'))
        stack.enter_context(patch.object(identity,'status',return_value='test'))

    async def test_cold_boot_rechecks_state(self):
        self.c.state='starting'
        await self.c.tick()
        self.assertEqual(self.c.refresh.await_count,2)
        a,b=self.engine.request.await_args_list
        self.assertEqual(a.args[0],'start')
        self.assertEqual(a.kwargs['devices'][0]['values'],{})
        self.assertFalse(a.kwargs['devices'][0]['online'])
        self.assertEqual(b.args[0],'sync')
        self.assertTrue(b.kwargs['devices'][0]['online'])
        self.assertEqual(self.c.state,'online')

    async def test_user_can_cancel_while_node_is_importing(self):
        ready=asyncio.Event()
        async def block(*args,**kwargs):
            ready.set()
            await asyncio.sleep(60)
        self.engine.request.side_effect=block
        task=asyncio.create_task(self.c.tick())
        await asyncio.wait_for(ready.wait(),2)
        self.assertTrue(self.c.report()['cancellable'])
        with self.assertRaises(control.Denied):
            await self.c.submit({'action':'cancel_start','revision':'stale'})
        reply=await self.c.submit({'action':'cancel_start','revision':REV})
        self.assertFalse(reply['enabled'])
        await asyncio.wait_for(task,3)
        self.engine.close.assert_awaited_once()
        self.assertFalse(self.c.active.exists())
        self.assertEqual(self.c.state,'off')
        self.assertFalse(control.Controller(self.c.path.parent,self.c.path.parent).cfg['enabled'])

    async def test_short_home_outage_does_not_restart_the_bridge(self):
        await self.c.tick()
        self.c.refresh.side_effect=OSError
        await self.c.tick()
        self.assertEqual(self.c.error,'home')
        self.assertFalse(self.engine.request.await_args.kwargs['devices'][0]['online'])
        self.engine.close.assert_not_called()
        with self.assertRaises(control.Denied):
            await self.c.write(self.engine,{'key':KEY,'values':{'power':True}})
        self.c.retry=0
        self.c.refresh.side_effect=None
        await self.c.tick()
        self.assertEqual(self.c.state,'online')
        self.engine.launch.assert_awaited_once()
        self.c.retry=0
        self.c.last_valid-=91
        self.c.refresh.side_effect=OSError
        await self.c.tick()
        self.engine.close.assert_awaited_once()

    async def test_no_downgrade_on_provisioning_error(self):
        await self.c.tick()
        with patch.object(identity,'status',return_value='invalid'):
            await self.c.tick()
            self.assertEqual(self.c.error,'attestation')
            self.engine.close.assert_awaited_once()
            self.assertEqual(self.c.report()['attestation'],'invalid')
            self.assertNotIn('credential',str(self.c.report()))

    async def test_cancel_when_completion_already_queued(self):
        races=[]
        async def cancel():
            self.assertTrue(self.c.boot.done())
            reply=await self.c.submit(dict(action='cancel_start',revision=REV))
            self.assertFalse(reply['enabled'])
        async def finish(op,**kwargs):
            if op=='start':
                races.append(asyncio.create_task(cancel()))
            return dict(count=1,endpoints={KEY:3},window=False)
        self.engine.request.side_effect=finish
        await self.c.tick()
        await asyncio.gather(*races)
        self.assertEqual(self.engine.request.await_count,1)
        self.assertFalse(self.c.cfg['enabled'])
        self.assertIsNone(self.c.engine)
        self.assertFalse(self.c.active.exists())


class Budget(unittest.TestCase):
    def test_self_charge_counts_only_inside_capped_unit(self):
        m=1024**2
        self.assertEqual(control.launch_budget(151*m,14*m,145*m,10*m),161)
        self.assertEqual(control.launch_budget(130*m,60*m,145*m,42*m),146)
        self.assertEqual(control.launch_budget(151*m,14*m,146*m,10*m),151)
        self.assertEqual(control.launch_budget(151*m,14*m,0,10*m),151)
        self.assertEqual(control.launch_budget(151*m,149*m,145*m,10*m),151)
        self.assertEqual(control.launch_budget(151*m,6*m,145*m,13*m),157)
