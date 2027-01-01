"""Independent LAN policies on one already leased station. No system networking."""
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[2] / "opt/sa02m-wifi5"))
import linux
import model
import service


DEVICE = dict(id="f" * 16, iface="wlan0", index=8, phy="phy1", generation="7",
              driver="mt76x2u", name="Simulated adapter", issue="")
FIRST = {"iface": "eth0", "cidr": "192.168.56.0/24"}
SECOND = {"iface": "eth1", "cidr": "192.168.57.0/24"}
BRIDGE = {"iface": "br-sa", "cidr": "192.168.57.0/24"}


def request(rows):
    if not rows:
        return dict(action="sharing", mode="local")
    return dict(action="sharing", mode="gateway", lans=rows, confirm_gateway=True)


class Dual(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.saved = model.profile(dict(adapter=DEVICE["id"], enabled=True, mode="local",
                                        ssid="fixture", security="wpa2", bssid="",
                                        passphrase="isolated test only",
                                        probe_ip="1.1.1.1", probe_port=443))
        self.table = linux.table(DEVICE)
        self.tables = {self.table: linux.internet_fence(DEVICE).decode()}
        self.clock = 100
        self.ports = [dict(ifname=r["iface"], flags=["UP"], addr_info=[
            dict(family="inet", scope="global", local=r["cidr"].split("/")[0][:-1]+"1",
                 prefixlen=24)]) for r in (FIRST, SECOND)]
        for name in ("RUN", "OWNER", "LEASE", "CONF", "CONTROL"):
            self.enterContext(patch.object(linux, name, root if name == "RUN" else root/name))
        self.enterContext(patch.object(linux, "scan", return_value=[DEVICE]))
        self.enterContext(patch.object(linux, "addresses", side_effect=lambda: self.ports))
        self.enterContext(patch.object(linux, "run", side_effect=self.call))
        self.enterContext(patch.object(linux, "spawn", side_effect=AssertionError("new process")))
        self.enterContext(patch.object(linux.time, "monotonic", side_effect=lambda: self.clock))
        read = Path.read_text
        self.enterContext(patch.object(Path, "read_text", lambda p, *a, **kw:
            "1" if str(p).startswith("/proc/sys/net/ipv4/conf/") else read(p,*a,**kw)))
        self.controller = service.Controller(fetch=lambda: self.saved, store=self.store,
                                             inspect=lambda: [DEVICE], clock=lambda: self.clock)
        self.station = linux.Station(DEVICE)
        self.station.profile = self.saved
        self.station.addr = "10.91.2.2"
        self.station.router = "10.91.2.4"
        self.station.expires = self.clock + 240
        self.station.freqs = [5180]
        self.station.probe = Mock(return_value=3)
        self.station.claim = True
        linux.LEASE.write_bytes(b'{"ip":"10.91.2.2","seconds":"240"}')
        self.station.lease_stamp = linux.LEASE.stat().st_mtime_ns
        linux.OWNER.write_text(json.dumps(dict(device=DEVICE, ip=self.station.addr)))
        self.evidence = [(p, p.read_bytes(), p.stat().st_mtime_ns) for p in (linux.LEASE,linux.OWNER)]
        self.original = [Mock(), Mock()]
        for child in self.original:
            child.poll.return_value = None
        self.station.children = self.original.copy()
        self.controller.bound = DEVICE
        self.controller.ready = self.clock
        self.controller.link = self.station
        self.controller.update(state="online", active=self.station.health())

    def store(self, value):
        self.saved = value

    def call(self, *args, **options):
        if args == (linux.NFT, "list", "tables"):
            return "\n".join("table inet " + name for name in self.tables)
        if args == (linux.NFT, "list", "table", "inet", self.table):
            return self.tables[self.table]
        if args == (linux.NFT, "-f", "-"):
            spec = options["data"].decode()
            self.assertNotIn("flush ruleset", spec)
            self.assertNotIn(self.saved["passphrase"], spec)
            for line in spec.splitlines():
                if line.startswith("delete table inet "):
                    self.tables.pop(line.split()[3])
                elif line.startswith("table inet "):
                    self.tables[line.split()[2]] = spec
            return ""
        if args[0] == linux.CLI and args[-1] == "status":
            return ("bssid=02:00:00:00:01:00\nfreq=5180\npairwise_cipher=CCMP\n"
                    "key_mgmt=WPA2-PSK\nwpa_state=COMPLETED\n")
        if args == (linux.IW, "dev", "wlan0", "link"):
            return "freq: 5180.0\nsignal: -30 dBm\n"
        raise AssertionError(f"unexpected resource change {args!r}")

    def observe(self, expected):
        status = self.controller.submit({"action":"status"})
        self.assertIs(self.controller.link, self.station)
        self.assertEqual(status["state"], "online")
        self.assertEqual(status["active"]["shared_lans"], [r["iface"] for r in expected])
        self.assertEqual(status["active"]["shared"], bool(expected))
        self.assertNotIn("passphrase", status["profile"])
        self.assertEqual(self.station.children, self.original)
        self.assertEqual(self.station.expires, 340)
        for child in self.original:
            child.terminate.assert_not_called()
            child.kill.assert_not_called()
        for path, payload, stamp in self.evidence:
            self.assertEqual((path.read_bytes(), path.stat().st_mtime_ns), (payload, stamp))
        spec = self.tables[self.table]
        self.assertEqual(spec.count("masquerade"), len(expected))
        for port in (FIRST, SECOND):
            token = f'iifname "{port["iface"]}" oifname "wlan0" ip saddr {port["cidr"]} counter masquerade'
            self.assertEqual(token in spec, port in expected)
        for src,dst in (("eth0","eth1"), ("eth1","eth0")):
            self.assertIn(f'iifname "{src}" oifname "{dst}" drop', spec)

    def switch(self, rows):
        self.assertTrue(self.controller.submit(request(rows))["ok"])
        self.controller.step()
        status=self.controller.submit({"action":"status"})
        self.assertEqual(status["error"], "")
        expected = sorted(rows,key=lambda r:r["iface"])
        self.assertEqual(model.selected_lans(self.saved), expected)
        self.observe(expected)
        self.clock += 20
        self.controller.step()
        self.observe(expected)

    def test_all_four_masks_keep_same_processes_and_lease(self):
        for rows in ([], [FIRST], [SECOND,FIRST], [SECOND], [], [SECOND], [FIRST,SECOND], [FIRST]):
            with self.subTest(rows=rows):
                self.switch(rows)

    def test_only_available_ports_are_reported(self):
        self.switch([FIRST,SECOND])
        first = self.ports.pop(0)
        self.clock += 20
        self.controller.step()
        self.observe([SECOND])
        self.assertEqual(model.selected_lans(self.saved), [FIRST, SECOND])
        self.ports.append(first)
        self.clock += 20
        self.controller.step()
        self.observe([FIRST,SECOND])

    def test_conflict_disallows_partial_reconfiguration(self):
        self.switch([FIRST, SECOND])
        original = dict(self.tables)
        for rows in ([FIRST,FIRST], [FIRST,dict(SECOND,cidr="192.168.56.0/25")],
                     [FIRST,BRIDGE], [dict(FIRST,iface="wlan0")]):
            with self.subTest(rows=rows), self.assertRaises(model.Refusal):
                self.controller.submit(request(rows))
        denied=request([FIRST])
        denied["confirm_gateway"]=False
        with self.assertRaises(model.Refusal):
            self.controller.submit(denied)
        self.assertEqual(self.tables, original)
        self.observe([FIRST,SECOND])

    def test_failed_save_restores_old_permissions(self):
        self.switch([SECOND])
        self.controller.store=Mock(side_effect=OSError("no space"))
        self.controller.submit(request([FIRST]))
        self.controller.step()
        self.assertTrue(self.controller.info["error"])
        self.assertEqual(model.selected_lans(self.saved), [SECOND])
        self.observe([SECOND])

    def test_shared_bridge_explicitly_preserves_local_exchange(self):
        self.assertEqual(model.selected_lans(dict(mode="gateway",lans=[BRIDGE])),[BRIDGE])
        same='iifname "br-sa" oifname "br-sa" accept'
        rules=linux.internet_fence(DEVICE,selected=[BRIDGE]).decode()
        self.assertLess(rules.index(same), rules.index('iifname "br-sa" drop'))
        for owner in (None, DEVICE):
            linux.lan_guard(dict(mode="gateway",lans=[BRIDGE]),owner)
            guard=self.tables["sa02m_w5_lan"]
            self.assertLess(guard.index(same), guard.index('iifname "br-sa" drop'))


if __name__ == "__main__":
    unittest.main()
