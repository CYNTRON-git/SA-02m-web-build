"""Deterministic station recovery tests. No real interfaces, profiles or subprocesses."""
import json
import os
import stat
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-wifi5"))
import linux
import model
from model import Refusal
from service import Controller

RADIO = dict(id="1"*16, name="USB", iface="wlan0", driver="mt76x2u", phy="phy0",
             index=5, generation="81", issue="")
PROFILE = dict(ssid="Office", adapter=RADIO["id"], enabled=True, security="wpa2",
               bssid="", passphrase="test-fixture", target_ip="10.1.1.1", target_port=8883)


class Station:
    def __init__(self, device):
        self.device = device
        self.closed = False
        self.failure = False

    def close(self):
        self.closed = True

    def connect(self, profile):
        return self.health()

    def health(self):
        if self.failure:
            raise Refusal("timeout")
        return dict(ip="10.1.1.55", adapter=self.device["id"], freq=5180)

    def discover(self):
        return [dict(ssid="Office", bssid="02:11:22:33:44:55", freq=5180, signal=-50, security="wpa2")]


class Recovery(unittest.TestCase):
    def start(self, profile=None):
        self.rows = [RADIO.copy()]
        self.clock = 0
        self.writes = []
        self.controller = Controller(driver=Station, inspect=lambda: self.rows, clock=lambda: self.clock,
                                     store=self.writes.append, fetch=lambda: profile, settle=lambda s: None)
        return self.controller

    def status(self):
        result = self.controller.submit({"action":"status"})
        self.assertNotIn("passphrase", json.dumps(result))
        return result

    def test_scan_survives_idle_and_rate_limit_expires(self):
        ctl = self.start()
        req = dict(action="scan", adapter=RADIO["id"])
        self.assertTrue(ctl.submit(req)["ok"])
        ctl.step()
        for second in (5, 9, 15, 60):
            self.clock = second
            self.assertTrue(ctl.keep_alive())
            self.assertEqual(self.status()["networks"][0]["ssid"], "Office")
            if second < 10:
                with self.assertRaisesRegex(Refusal, "busy"):
                    ctl.submit(req)
        self.clock = 61
        self.assertFalse(ctl.keep_alive())
        self.assertEqual(self.status()["networks"], [])
        self.assertEqual(self.status()["scan_adapter"], "")
        self.assertEqual(self.writes, [])

    def test_scan_results_do_not_follow_replacement(self):
        ctl = self.start()
        ctl.submit(dict(action="scan", adapter=RADIO["id"]))
        ctl.step()
        self.assertTrue(self.status()["networks"])
        self.rows[0] = dict(RADIO, generation="82")
        self.assertEqual(self.status()["networks"], [])
        self.assertFalse(ctl.keep_alive())

    def test_generation_change_between_submit_and_connect_fails_closed(self):
        ctl = self.start()
        req = dict(action="connect", **{k:v for k,v in PROFILE.items() if k != "enabled"})
        ctl.submit(req)
        self.rows[0] = dict(RADIO, generation="82", index=7)
        with patch.object(Station, "connect", side_effect=AssertionError("unexpected connect")) as link:
            ctl.step()
            link.assert_not_called()
        self.assertIsNone(ctl.link)
        self.assertIsNone(self.status()["profile"])
        self.assertEqual(self.status()["error"], "identity")
        self.assertEqual(self.writes, [])

    def test_sync_failure_after_rename_keeps_last_verified_profile(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "profile.json"
            model.save(PROFILE, path)
            ctl = self.start(PROFILE)
            ctl.store = lambda profile: model.save(profile, path)
            ctl.fetch = lambda: model.load(path)
            ctl.step()
            req = dict(action="connect", **{k:v for k,v in PROFILE.items() if k != "enabled"})
            req["ssid"] = "Candidate"
            ctl.submit(req)
            sync = os.fsync
            faults = []

            def fail_once(fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode) and not faults:
                    faults.append(True)
                    raise OSError("interrupted directory sync")
                sync(fd)

            with patch.object(os, "fsync", side_effect=fail_once):
                ctl.step()
            self.assertEqual(faults, [True])
            self.assertTrue(ctl.saved == PROFILE)
            self.assertTrue(model.load(path) == PROFILE)
            self.assertNotEqual(self.status()["error"], "")

    def test_interrupted_probe_clears_error_after_success(self):
        ctl = self.start(PROFILE)
        ctl.step()
        original = ctl.link
        original.failure = True
        self.clock = 16
        ctl.step()
        self.assertEqual(self.status()["state"], "checking")
        self.assertEqual(self.status()["error"], "timeout")
        self.assertIsNone(self.status()["active"])
        original.failure = False
        self.clock = 20
        ctl.step()
        self.assertIs(ctl.link, original)
        self.assertEqual(self.status()["state"], "online")
        self.assertEqual(self.status()["error"], "")
        self.assertEqual(self.writes, [])


class Release(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        for name in ("OWNER","RUN","CONF","LEASE","CONTROL"):
            self.enterContext(patch.object(linux, name, root if name=="RUN" else root/name))
        linux.OWNER.write_text(json.dumps(dict(device=RADIO, ip="10.1.1.55", target_ip="10.1.1.1")))
        self.calls = []
        self.enterContext(patch.object(linux, "run", side_effect=self.run_fixture))

    def run_fixture(self, command, *args, **kw):
        self.calls.append(args)
        if command == linux.NFT and "tables" in args:
            return "table inet " + linux.table(RADIO) + "\n"
        if command == linux.IP and "link" in args and "show" in args:
            return json.dumps([dict(ifname=RADIO["iface"],ifindex=RADIO["index"],flags=["UP"])])
        return ""

    def test_ambiguous_serial_keeps_own_isolation_until_down(self):
        devices = [dict(RADIO,issue="ambiguous"),
                   dict(RADIO,issue="ambiguous",iface="wlan1",index=6,generation="82")]
        with patch.object(linux,"scan",return_value=devices):
            linux.clear_owned()
        down = self.calls.index(("link","set","dev","wlan0","down"))
        deleted = self.calls.index(("delete","table","inet",linux.table(RADIO)))
        self.assertLess(down, deleted)
        self.assertTrue(any("route" in c and "del" in c and "10.1.1.1/32" in c for c in self.calls))
        self.assertFalse(any("wlan1" in c for c in self.calls))
        self.assertFalse(linux.OWNER.exists())

    def test_uncertain_ifindex_never_drops_firewall(self):
        with patch.object(linux, "scan", return_value=[dict(RADIO,generation="95")]):
            with self.assertRaisesRegex(Refusal, "identity"):
                linux.clear_owned()
        self.assertTrue(linux.OWNER.exists())
        self.assertFalse(any("delete" in c or "down" in c for c in self.calls))
