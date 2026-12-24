"""Directional away_home runs as seen by the cloud list reader."""
import os
import sys
import unittest
from types import SimpleNamespace
from unittest.mock import patch

if __package__:
    from .test_logic_persistence import Harness
else:
    from test_logic_persistence import Harness
from sa02m_rules import engine, store

ALICE = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", "sa02m-alice"))
if ALICE not in sys.path:
    sys.path.insert(0, ALICE)
from sa02m_alice.config import api


class HomeModeJournal(unittest.TestCase):
    def setUp(self):
        self.rule = {"id": "button", "name": "Вход", "enabled": True,
                     "type": "logic", "template": "away_home",
                     "params": {"button": "btn", "lights": ["lamp"], "notify": False}}
        self.h = Harness(self, [self.rule])

    def listed(self):
        # Redirect only the store location. The reader merges the real files.
        source = SimpleNamespace(DEFAULT_PATH=self.h.path, RULES_ENGINE=store.RULES_ENGINE,
                                 load=lambda: store.load(self.h.path), listed=store.listed)
        with patch.object(api, "_rules_store", return_value=source):
            return api.listed_scenarios()

    def test_button_directions_reach_cloud_list_after_flush_and_restart(self):
        h = self.h
        h.e.on_state("lamp", "on_off", 1)
        expected = []
        for mode in ("away", "home"):
            stamp = h.clock[0]
            h.e._btn_emit("btn", "di_1", "double")
            self.assertEqual(store.load(h.path)["vars"]["home_mode"], mode)
            h.advance(store.RUNS_FLUSH_S + 1)
            expected.append({"id": "button", "name": "Вход", "ts": stamp,
                             "ok": True, "error": "", "source": "home_mode",
                             "template_id": "away_home", "home_mode": mode})
            payload = self.listed()
            self.assertEqual(payload["runs"], expected)
            self.assertEqual(payload["scenarios"][0]["last_run"], stamp)
            self.assertEqual(payload["notify_queue"], [])
            h.restart()
            self.assertEqual(self.listed()["runs"], expected)
        self.assertEqual(h.pubs, [("lamp", "on_off", 0), ("lamp", "on_off", 1)])

    def test_no_run_for_another_gesture_unchanged_mode_or_other_source(self):
        h = self.h
        h.e._btn_emit("btn", "di_1", "single")
        rt = engine.LogicRuntime(h.e, "button")
        rt.set_home_mode("invalid")
        rt.set_home_mode("home")
        h.e.set_home_mode("away")
        h.e.set_home_mode("home")
        h.e._notify("С возвращением: режим «дома»")
        h.e.flush_runs()
        self.assertEqual(self.listed()["runs"], [])

    def test_failed_mode_save_cannot_report_a_transition_even_on_retry(self):
        h = self.h
        h.e.on_state("lamp", "on_off", 1)
        with patch.object(engine, "save", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                h.e._btn_emit("btn", "di_1", "double")
        h.e.flush_runs()
        self.assertEqual(self.listed()["runs"], [])
        self.assertEqual(h.e.home_mode(), "home")
        self.assertEqual(h.pubs, [])
        h.e._btn_emit("btn", "di_1", "double")
        h.e.flush_runs()
        self.assertEqual([r["home_mode"] for r in self.listed()["runs"]], ["away"])

        h.e._btn_emit("btn", "di_1", "double")
        self.assertEqual(h.pubs, [("lamp", "on_off", 0), ("lamp", "on_off", 1)])

    def test_leave_presence_rules_still_run_after_the_off_command(self):
        h = self.h
        seen = []
        def record(event):
            if event["kind"] == "presence":
                seen.append((event["event"], list(h.pubs), store.load(h.path)["vars"]["home_mode"]))
        with patch.object(h.e, "_dispatch", side_effect=record):
            h.e._btn_emit("btn", "di_1", "double")
        self.assertEqual(seen, [("leave", [("lamp", "on_off", 0)], "away")])

    def test_run_history_remains_bounded(self):
        h = self.h
        for _ in range(store.RUNS_MAX + 2):
            h.e._btn_emit("btn", "di_1", "double")
            h.clock[0] += 1
        h.e.flush_runs()
        self.assertEqual(len(store.load(h.path)["runs"]), store.RUNS_MAX)
        self.assertEqual(len(self.listed()["runs"]), 20)
        self.assertEqual(self.listed()["runs"][-1]["home_mode"], "home")
