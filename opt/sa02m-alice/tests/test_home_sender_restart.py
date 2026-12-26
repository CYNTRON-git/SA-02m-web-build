"""The previous cloud sender must not process the next session."""
from pathlib import Path
import sys
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_alice.client import state_sender


class TestCloudSenderRestart(unittest.TestCase):
    def test_old_worker_exits_instead_of_ticking_again_after_restart(self):
        sender = state_sender.StateSender(lambda frame: None, cloud=True)
        first, second = threading.Event(), threading.Event()
        resume, finish, observed = threading.Event(), threading.Event(), threading.Event()
        ticks, workers = [], []
        real_tick, real_loop = sender._tick, sender._loop

        def sleep(_):
            if not first.is_set():
                first.set()
                resume.wait()
            else:
                second.set()
                finish.wait()

        def tick():
            ticks.append(threading.current_thread())
            if len(ticks) > 2:
                observed.set()
            return real_tick()

        def loop(*args):
            try:
                real_loop(*args)
            finally:
                observed.set()

        with patch.object(state_sender, "time", SimpleNamespace(sleep=sleep)), \
                patch.object(sender, "_tick", tick), patch.object(sender, "_loop", loop):
            try:
                for parked in (first, second):
                    sender.start()
                    workers.append(sender._thread)
                    self.assertTrue(parked.wait(1))
                    if parked is first:
                        sender.stop()
                # Only the old thread may wake up. It must exit before calling _tick.
                resume.set()
                self.assertTrue(observed.wait(1))
                self.assertEqual(ticks, workers)
            finally:
                sender.stop()
                resume.set()
                finish.set()
                for worker in workers:
                    worker.join(1)
                self.assertFalse(any(worker.is_alive() for worker in workers))
