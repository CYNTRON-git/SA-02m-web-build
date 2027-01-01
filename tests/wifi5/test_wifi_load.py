"""Repeated USB loss, reconnection and candidate profile failure using virtual time only."""
from pathlib import Path
import sys
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-wifi5"))
from model import Refusal
from service import Controller


class Reliability(unittest.TestCase):
    def test_thousand_unplugs_and_rejected_profiles(self):
        now = [0.]
        item = dict(id="1"*16, name="USB", iface="wlan0", driver="mt76x2u", phy="phy0",
                    index=5, generation="81", issue="")
        rows = [item]
        saved = dict(ssid="Verified", adapter=item["id"], enabled=True, security="sae",
                     bssid="", passphrase="fixture-only", target_ip="192.168.55.1", target_port=8883)
        desired = dict(saved)
        writes = []
        failures = ("authentication", "dhcp", "unreachable", "timeout", "identity")
        owner = set()
        counts = {"open":0, "close":0}

        class FakeLink:
            def __init__(self, device):
                if owner:
                    raise AssertionError("multiple station owners")
                owner.add(device["generation"])
                counts["open"] += 1
                self.device = device

            def connect(self, profile):
                self.ssid = profile["ssid"]
                if self.ssid != saved["ssid"] and failure != "unreachable":
                    raise Refusal(failure)
                return {"ip":"192.168.55.11", "adapter":self.device["id"]}

            def health(self):
                if self.device not in rows:
                    raise Refusal("identity")
                if self.ssid != saved["ssid"]:
                    raise Refusal("unreachable")
                return {"ip":"192.168.55.11", "adapter":self.device["id"], "ssid":self.ssid}

            def close(self):
                owner.remove(self.device["generation"])
                counts["close"] += 1

        ctl = Controller(driver=FakeLink, inspect=lambda: rows, clock=lambda: now[0],
                         store=writes.append, fetch=lambda: dict(saved), settle=lambda seconds: None)
        ctl.step()
        for cycle in range(1000):
            failure = failures[cycle % len(failures)]
            rows.clear()
            now[0] += 20
            ctl.step()
            self.assertFalse(owner)
            self.assertIsNone(ctl.submit({"action":"status"})["active"])
            self.assertFalse(ctl.keep_alive())
            rows.append(dict(item, generation=str(cycle+82), index=10+cycle))
            now[0] += 125
            ctl.step()
            self.assertEqual(ctl.info["state"], "online")
            self.assertEqual(owner, {str(cycle+82)})
            proposal = dict(action="connect", **{k:v for k,v in saved.items() if k != "enabled"})
            proposal["ssid"] = "Unverified"
            self.assertTrue(ctl.submit(proposal)["ok"])
            with self.assertRaisesRegex(Refusal, "busy"):
                ctl.submit(proposal)
            ctl.step()
            result = ctl.submit({"action":"status"})
            self.assertEqual(result["state"], "online")
            self.assertEqual(result["active"]["ssid"], desired["ssid"])
            self.assertEqual(result["error"], failure)
            self.assertFalse(result["busy"])
            self.assertTrue(ctl.saved == desired)
            self.assertEqual(result["profile"], {k:v for k,v in desired.items() if k != "passphrase"})
            self.assertFalse(writes)
            self.assertEqual(owner, {str(cycle+82)})
        ctl.drop()
        self.assertEqual(counts, {"open":3001, "close":3001})
        self.assertFalse(owner)
