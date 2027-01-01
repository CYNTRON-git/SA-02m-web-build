"""Check command age across the Paho thread to asyncio handoff and FIFO drain."""
import asyncio
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
import bridge


class CommandAge(unittest.IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.now = 10.
        self.enterContext(patch.object(bridge, 'time', SimpleNamespace(monotonic=lambda:self.now)))
        self.clock = {'zw':0, 'zb':0, 'mt':0}
        self.pending, self.seen = [], []
        self.client = object.__new__(bridge.Bridge)
        self.client.loop = SimpleNamespace(call_soon_threadsafe=lambda f,*args:self.pending.append((f,args)))
        self.client.queues = {key:asyncio.Queue(8) for key in self.clock}
        self.client.pending = {}
        self.client.generation = self.clock.__getitem__

        async def dispatch(req):
            self.seen.append(req['value'])
            return {'ok':True}
        self.client.dispatch = dispatch

    def receive(self, family, value):
        topic = f"/sa02m-radio/{family}_0123456789abcdef_1/controls/brightness/on"
        self.client.message(None, None, SimpleNamespace(topic=topic, retain=False, payload=str(value).encode()))

    async def flush(self):
        for callback,args in self.pending:
            callback(*args)
        self.pending.clear()
        await asyncio.gather(*self.client.pending.values())

    async def test_arrival_on_old_usb_generation(self):
        self.receive('zw', 1)
        self.receive('mt', 2)
        self.clock['zw'] += 1
        self.receive('zw', 3)
        await self.flush()
        self.assertCountEqual(self.seen, [2,3])

    async def test_delayed_handoff_rejects_expired_work_before_queueing(self):
        for value in range(8):
            self.receive('zb',value)
        self.now += 3.01
        self.receive('zb',20)
        await self.flush()
        self.assertEqual(self.seen,[20])

    async def test_both_waits_share_the_same_deadline(self):
        self.receive('mt',4)
        self.now += 2.5
        callback,args = self.pending.pop()
        callback(*args)
        self.now += .6
        await self.flush()
        self.assertEqual(self.seen,[])
