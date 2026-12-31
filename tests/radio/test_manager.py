"""Adapter lifecycle tests. No processes, network or real serial endpoints."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-radio"))
import manager as m
from demand import Scheduler, CORE, THREAD, BLUE, PROXY

ZJS = "sa02m-zjs@" + "a"*16 + ".service"
MESH = "sa02m-mesh@" + "f"*16 + ".service"


class Coordinator(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.ledger = Path(temp.name) / "owners.json"
        self.enterContext(patch.object(m, "OWNERS", self.ledger))
        self.command = self.enterContext(patch.object(m, "control", return_value=True))
        self.clock = Scheduler()
        self.active = set()

    def step(self, t, wanted, bindings=None):
        self.command.reset_mock()
        m.reconcile(self.clock, t, wanted, self.active, bindings)
        calls = [c.args for c in self.command.call_args_list]
        if self.command.return_value:
            for op, name in calls:
                (self.active.add if op == "start" else self.active.discard)(name)
        return calls

    def test_only_the_old_generation_with_held_fd_is_released(self):
        wanted = {CORE, ZJS, MESH, THREAD, BLUE, PROXY}
        old = {ZJS:"a/1/ttyACM0", MESH:"f/3/hci2", THREAD:"b/8/ttyUSB4"}
        self.assertFalse(self.step(0, wanted, old))
        self.assertEqual(len(self.step(2, wanted, old)), 6)
        self.assertFalse(self.step(4, wanted-{MESH}, old))
        changed = {**old, MESH:"f/4/hci5"}
        self.assertFalse(self.step(6, wanted, changed))
        self.assertFalse(self.step(7, wanted, changed))
        self.assertEqual(self.step(8, wanted, changed), [("stop", MESH)])
        self.assertFalse(self.step(9, wanted, changed))
        self.assertEqual(self.step(11, wanted, changed), [("start", MESH)])
        self.assertFalse(self.step(23, wanted, changed))
        self.assertEqual(json.loads(self.ledger.read_bytes()), {x:changed.get(x, "") for x in wanted})
        self.assertEqual(self.active, wanted)

    def test_single_drop_and_chatter_do_not_reset_any_process(self):
        wanted = {CORE, ZJS, THREAD}
        for t in (0, 2, 5):
            self.step(t, wanted)
        for t in range(6, 151):
            self.assertFalse(self.step(t, wanted if t % 10 == 0 else wanted-{THREAD}))
        self.assertFalse(self.step(152, wanted-{THREAD}))
        self.assertEqual(self.step(165, wanted-{THREAD}), [("stop", THREAD)])
        self.assertEqual(self.active, {CORE, ZJS})

    def test_failed_start_never_adopts_foreign_owner(self):
        self.command.return_value = False
        self.step(0, {BLUE})
        self.assertEqual(self.step(2, {BLUE}), [("start", BLUE)])
        self.active.add(BLUE)
        for t in (5, 100):
            self.assertFalse(self.step(t, set()))
        self.assertIn(BLUE, self.active)
        self.assertFalse(self.ledger.exists())

    def test_unit_allowlist_precedes_subprocess(self):
        with patch.object(m.subprocess, "run") as run:
            for op, unit in (("restart", CORE), ("start", "nginx.service"), ("stop", ZJS+"\n")):
                with self.assertRaises(ValueError):
                    real_control(op, unit)
            run.assert_not_called()

    def test_systemctl_active_and_transitional(self):
        data = (f"Id={CORE}\nActiveState=active\n\nId={BLUE}\nActiveState=failed\n\n"
                f"Id={ZJS}\nActiveState=activating\n")
        with patch.object(m.subprocess, "run", return_value=subprocess.CompletedProcess([], 0, data)):
            self.assertEqual(m.snapshot({BLUE, CORE, ZJS}), {CORE, ZJS})
            with self.assertRaises(ValueError):
                m.snapshot({THREAD, BLUE, CORE, ZJS})

    def test_identity_mapping_never_binds_a_generic_tty(self):
        def row(kind, uid, port):
            return dict(id=uid*16, issue="", protocol=kind, port=port, generation="21")
        rows = [row("zwave","a","ttyACM0"), row("mesh","f","hci1"),
                row("thread","b","ttyACM2"), row("thread","e","ttyUSB6"),
                dict(row("zwave","c","ttyACM7"), issue="ambiguous")]
        self.assertEqual(m.endpoints(rows, {"thread":"b"*16}),
                         {ZJS:"a"*16+"/21/ttyACM0", MESH:"f"*16+"/21/hci1",
                          THREAD:"b"*16+"/21/ttyACM2"})


real_control = m.control
