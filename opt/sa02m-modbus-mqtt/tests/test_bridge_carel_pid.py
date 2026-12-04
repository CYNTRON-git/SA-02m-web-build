"""Full PID job over the same typed port API as all three Modbus transports."""
from pathlib import Path
import tempfile
import threading
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import bridge_carel_pid as bridge
from sa02m_flasher.pid import ahu_job as pid
from sa02m_flasher.pid.sim.plant import PlantSim, SimClock


class Poller:
    def __init__(self, address, mode="rtu"):
        self.address = address
        self.device_id = "unit-" + str(address)
        self.cfg = {"type": "carel"}
        self.family = "crst"
        self.bus = SimpleNamespace(transport=mode, port="/dev/COM3" if mode == "rtu" else None,
                                   baudrate=19200 if mode == "rtu" else None,
                                   host=None if mode == "rtu" else "192.0.2.1",
                                   tcp_port=None if mode == "rtu" else 502)
        self.stopbits = 1
        self.sim = PlantSim(xp0=5.0, ti0=180.0)
        self.sim.advance(300)
        self.writes = []
        self.pid_gate = threading.Lock()
        self.pid_owns_setpoint = False
        self.version = (2, 3, 1, 41)
        self.mark = b"STD_E"

    def get_port(self):
        return self

    def report_slave_id(self, addr):
        assert addr == self.address
        ver = bytes(self.version)
        return b"CRSTDrAHAQ\x00" + self.mark + b"\x00" + ver + b"\xee\xff" + ver

    def _read(self, table, addr, reg, count):
        assert addr == self.address
        return self.sim.read_table(table, reg, count)

    def read_holding_registers(self, *args):
        return self._read("hr", *args)

    def read_discrete_inputs(self, *args):
        return self._read("di", *args)

    def read_input_registers(self, *args):
        return self._read("ir", *args)

    def read_coils(self, *args):
        return self._read("coil", *args)

    def write_register(self, addr, reg, word):
        assert addr == self.address
        assert self.sim.write_holding(reg, word)
        self.writes.append((reg, word))


class TestPIDJob(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.a, self.b = Poller(1), Poller(2)
        self.jobs = bridge.Jobs([self.a, self.b], Path(tmp.name))
        self.clock = patch.object(pid, "Clock", lambda cancel: SimClock(self.a.sim))
        self.clock.start()
        self.addCleanup(self.clock.stop)

    def do(self, action, job_id=None):
        req = {"action": action, "device_id": self.a.device_id}
        if job_id:
            req["job_id"] = job_id
        self.jobs.request(req)
        task = self.jobs.tasks[self.a.device_id]
        task.thread.join(10)
        self.assertFalse(task.thread.is_alive())
        return task.snapshot()

    def test_one_start_measures_applies_and_verifies(self):
        before = self.a.sim.read_table("hr", 51, 1)
        done = self.do("start")
        self.assertEqual("done", done["state"], done)
        self.assertEqual({51, 118, 119}, {reg for reg, _ in self.a.writes})
        self.assertEqual([], self.b.writes)
        self.assertEqual(before, self.a.sim.read_table("hr", 51, 1))
        self.assertFalse(self.jobs.tasks[self.a.device_id].file.exists())

    def test_wrong_standard_no_writes_across_transports(self):
        for mode in ("rtu", "tcp", "rtu_tcp"):
            self.a.bus.transport = mode
            self.a.version = (2, 3, 0, 46)
            self.a.mark = b"STD_H"
            state = self.do("start")
            self.assertEqual("error", state["state"], state)
            self.assertIn("2.03.00.46", state["message"])
        self.assertEqual([], self.a.writes)

    def test_stale_device_and_injected_target(self):
        for req in ({"action": "start", "device_id": "missing"},
                    {"action": "start", "device_id": self.a.device_id, "address": 2}):
            with self.assertRaises(ValueError):
                self.jobs.request(req)
        self.assertEqual([], self.a.writes)

    def test_operator_setpoint_change_invalidates_recommendation(self):
        recommend = pid.recommend
        def changed(sup, result):
            self.a.sim.write_holding(51, 215)
            return recommend(sup, result)
        with patch.object(pid, "recommend", changed):
            state = self.do("start")
        self.assertEqual("error", state["state"], state)
        self.assertEqual([215], self.a.sim.read_table("hr", 51, 1))
        self.assertEqual({51}, {reg for reg, _ in self.a.writes})

    def test_partial_write_restores_raw_words(self):
        original = {key: self.a.sim.read_table("hr", reg, 1)
                    for key, reg in [("sp_write", 51), ("xp", 118), ("ti", 119)]}
        write = self.a.write_register
        def fail_ti(addr, reg, word):
            if reg == 119 and [word] != original["ti"]:
                raise OSError("обрыв")
            return write(addr, reg, word)
        with patch.object(self.a, "write_register", fail_ti):
            state = self.do("start")
        self.assertEqual("error", state["state"], state)
        for reg, key in [(51, "sp_write"), (118, "xp"), (119, "ti")]:
            self.assertEqual(original[key], self.a.sim.read_table("hr", reg, 1))

    def test_shutdown_during_measurement_restores_setpoint(self):
        write = self.a.write_register
        def stop_at_step(addr, reg, word):
            write(addr, reg, word)
            if reg == 51 and word == 220:
                task = self.jobs.tasks[self.a.device_id]
                self.jobs.request({"action": "cancel", "device_id": self.a.device_id,
                                   "job_id": task.snapshot()["job_id"]})
        with patch.object(self.a, "write_register", stop_at_step):
            state = self.do("start")
        self.assertEqual("cancelled", state["state"], state)
        self.assertEqual([200], self.a.sim.read_table("hr", 51, 1))
        self.assertEqual({51}, {reg for reg, _ in self.a.writes})

    def test_startup_recovers_interrupted_partial_write(self):
        original = {"sp_write": [200], "xp": [50], "ti": [180]}
        task = bridge.Task(self.a.device_id, self.jobs.state_dir)
        task.update(job_id="old")
        task.journal(bridge.endpoint(self.a), pid.identify(self.a), original, pid.WRITABLE)
        self.a.sim.write_holding(51, 220)
        self.a.sim.write_holding(118, 112)
        fresh = bridge.Jobs([self.a, self.b], self.jobs.state_dir)
        fresh.recover_interrupted()
        restored = fresh.tasks[self.a.device_id]
        restored.thread.join(5)
        self.assertEqual("restored", restored.snapshot()["state"])
        self.assertEqual([200], self.a.sim.read_table("hr", 51, 1))
        self.assertEqual([50], self.a.sim.read_table("hr", 118, 1))
        self.assertFalse(task.file.exists())
        self.assertEqual([], self.b.writes)

    def test_startup_refuses_wrong_identity_keeps_journal(self):
        task = bridge.Task(self.a.device_id, self.jobs.state_dir)
        task.update(job_id="old")
        task.journal(bridge.endpoint(self.a), pid.identify(self.a), {"sp_write": [200]}, ["sp_write"])
        self.a.version = (2, 3, 0, 46)
        self.jobs.recover_interrupted()
        restored = self.jobs.tasks[self.a.device_id]
        restored.thread.join(5)
        self.assertEqual("recovery", restored.snapshot()["state"])
        self.assertTrue(task.file.exists())
        self.assertEqual([], self.a.writes)

    def test_retarget_before_first_step_has_no_writes(self):
        class Switch(SimClock):
            def sleep(clock, duration):
                self.a.version = (2, 3, 0, 46)
                super().sleep(duration)
        with patch.object(pid, "Clock", lambda cancel: Switch(self.a.sim)):
            state = self.do("start")
        self.assertEqual("recovery", state["state"], state)
        self.assertEqual([], self.a.writes)

    def test_retarget_after_step_refuses_rollback_on_replacement(self):
        write = self.a.write_register
        def retarget(addr, reg, value):
            write(addr, reg, value)
            if reg == 51 and value == 220:
                self.a.version = (2, 3, 0, 46)
        with patch.object(self.a, "write_register", retarget):
            state = self.do("start")
        self.assertEqual("recovery", state["state"], state)
        self.assertEqual([(51, 220)], self.a.writes)
        self.a.version = (2, 3, 1, 41)
        self.assertEqual("restored", self.do("restore", state["job_id"])["state"])
        self.assertEqual([200], self.a.sim.read_table("hr", 51, 1))

    def test_quality_regression_restores_original_coefficients(self):
        self.a.sim = PlantSim(xp0=6.0, ti0=180.0)
        state = self.do("start")
        self.assertEqual("error", state["state"], state)
        self.assertIn("ухудшение", state["message"])
        self.assertEqual([60, 180], self.a.sim.read_table("hr", 118, 2))

    def test_xp_limits_are_specific_to_application(self):
        self.assertEqual((1, 1200), (pid.profile_for("CRSTDrAHAQ STD_E 2.03.01.41").reg("xp").raw_min,
                                     pid.profile_for("CRSTDrAHAQ STD_E 2.03.01.41").reg("xp").raw_max))
        self.assertEqual(120, pid.profile_for("CRKRFAHAQ 2.03.06.06").reg("xp").raw_max)

    def test_same_application_2_03_00_46(self):
        self.a.version = (2, 3, 0, 46)
        done = self.do("start")
        self.assertEqual("done", done["state"], done)
        self.assertEqual("CRSTDrAHAQ STD_E 2.03.00.46", done["identity"])

    def test_invalid_original_map_refuses_before_any_write(self):
        self.a.version = (2, 3, 0, 46)
        self.a.sim.write_holding(118, 1300)
        state = self.do("start")
        self.assertEqual("error", state["state"], state)
        self.assertIn("Rtm02", state["message"])
        self.assertEqual([], self.a.writes)
