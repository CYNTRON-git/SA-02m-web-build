"""No host network changes. All sysctl files and the nft process are fixtures."""
from contextlib import ExitStack, nullcontext
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"opt/sa02m-radio"))
import matter_lan as m


class Local(unittest.TestCase):
    def setUp(self):
        self.context = ExitStack()
        self.addCleanup(self.context.close)
        root = Path(self.context.enter_context(tempfile.TemporaryDirectory()))
        for name in ("SYS","CONF","ADDR","PROFILE","JOURNAL","ACTIVE","RUNTIME","EXPORT"):
            self.context.enter_context(patch.object(m, name, root/name))
        self.context.enter_context(patch.object(m,"guard",return_value=nullcontext()))
        self.context.enter_context(patch.object(m,"quiescent",wraps=lambda:None))
        self.context.enter_context(patch.object(m,"private",side_effect=lambda p,d:p.write_text(json.dumps(d))))
        self.context.enter_context(patch.object(m,"document",side_effect=lambda p:json.loads(p.read_text())))
        self.monitor = self.context.enter_context(patch.object(m,"monitor"))
        self.calls = []
        self.data = None
        self.context.enter_context(patch.object(m,"nft",side_effect=self.nft))
        m.ADDR.write_text("")
        for name in ("eth0","eth1"):
            dev = m.SYS/name
            (dev/"device").mkdir(parents=True)
            (dev/"ifindex").write_text("2" if name == "eth0" else "3")
            cfg=m.CONF/name
            cfg.mkdir(parents=True)
            for key in m.SETTINGS + ("disable_ipv6",):
                (cfg/key).write_text("1")
            (cfg/"addr_gen_mode").write_text("0")
        for name in ("all","default"):
            (m.CONF/name).mkdir()
            (m.CONF/name/"disable_ipv6").write_text("1")

    def nft(self, *args, script=None, missing=False):
        self.calls.append((args,script))
        if script:
            self.assertEqual(m.number(m.CONF/"eth0/disable_ipv6"),1)
            self.assertIn('iifname "eth0"',script)
            self.assertNotIn("eth1",script)
            self.assertNotIn("flush",script)
            self.assertIn("5353, 5540",script)
            tag = script.splitlines()[1].split()[4]
            self.data = [{"table":{"handle":44}},{"chain":{"name":tag}}]
            self.data.extend([{"rule":{"chain":tag,"handle":v}} for v in range(1,5)])
        elif args[0]=="delete":
            self.assertEqual(m.number(m.CONF/"eth0/disable_ipv6"),1)
            self.assertEqual(args[-2:],("handle","44"))
            self.data=None
        elif self.data:
            return json.dumps({"nftables":self.data})
        else:
            self.assertTrue(missing)

    def call(self,action,lan="eth0"):
        return m.invoke(json.dumps(dict(action=action,lan=lan)).encode())

    def test_roundtrip_preserves_every_other_interface(self):
        self.assertEqual(self.call("enable")["state"],"waiting")
        m.ADDR.write_text("fe800000000000000000000000000001 02 40 20 80 eth0\n")
        state = m.invoke(b'{"action":"status"}')
        self.assertEqual((state["state"],state["address"]),("ready","fe80::1"))
        self.assertEqual(self.call("enable","eth1")["error"],"conflict")
        self.assertEqual(self.call("disable","eth1")["error"],"conflict")
        m.ADDR.write_text("")
        self.assertEqual(self.call("disable")["state"],"off")
        self.assertFalse(m.PROFILE.exists())
        self.assertFalse(m.JOURNAL.exists())
        self.assertIsNone(self.data)
        for name in ("all","default","eth0","eth1"):
            self.assertEqual(m.number(m.CONF/name/"disable_ipv6"),1)
        for key in m.SETTINGS:
            self.assertEqual(m.number(m.CONF/"eth0"/key),1)

    def test_foreign_ipv6_untouched(self):
        (m.CONF/"eth0/disable_ipv6").write_text("0")
        self.assertEqual(self.call("enable")["error"],"conflict")
        self.assertFalse(self.calls)
        self.assertEqual(m.number(m.CONF/"eth0/disable_ipv6"),0)

    def test_unexpected_global_address_stays(self):
        self.assertTrue(self.call("enable")["ok"])
        m.ADDR.write_text("20010db8000000000000000000000001 02 40 00 80 eth0\n")
        self.assertEqual(self.call("disable")["error"],"conflict")
        self.assertEqual(m.number(m.CONF/"eth0/disable_ipv6"),0)
        self.assertTrue(m.JOURNAL.exists())
        self.assertTrue(self.data)

    def test_restore_after_boot(self):
        m.private(m.PROFILE,dict(v=1,lan="eth0"))
        self.assertTrue(m.reconcile())
        self.assertEqual(m.number(m.CONF/"eth0/disable_ipv6"),0)
        self.assertTrue(m.reconcile())
        self.assertEqual(sum(bool(script) for _,script in self.calls),1)
        self.assertTrue(self.call("disable")["ok"])
        self.assertFalse(m.reconcile())

    def test_drift_never_deletes_other_table(self):
        self.assertTrue(self.call("enable")["ok"])
        self.data[1]["chain"]["name"]="someone_else"
        self.assertEqual(m.status()["state"],"conflict")
        self.assertEqual(self.call("disable")["error"],"conflict")
        self.assertTrue(self.data)
        self.assertFalse(any(args[0]=="delete" for args,_ in self.calls))

    def test_missing_owner_does_not_claim_table(self):
        self.data=[{"table":{"handle":44}}]
        self.assertEqual(self.call("enable")["error"],"conflict")
        self.assertEqual(m.number(m.CONF/"eth0/disable_ipv6"),1)

    def test_failure_rolls_back_sysctls(self):
        original=m.write
        def fail(journal,key,value):
            if key=="autoconf" and value==0:
                raise OSError("fixture")
            original(journal,key,value)
        with patch.object(m,"write",side_effect=fail):
            self.assertEqual(self.call("enable")["error"],"unavailable")
        self.assertIsNone(self.data)
        self.assertFalse(m.JOURNAL.exists())
        self.assertFalse(m.PROFILE.exists())
        for key in m.SETTINGS+("disable_ipv6",):
            self.assertEqual(m.number(m.CONF/"eth0"/key),1)

    def test_only_whitelisted_lans(self):
        for name in ("all","default","eth1:0","/eth0","eth0\n","lo","../eth1","wpan0","wlan0"):
            self.assertEqual(self.call("enable",name)["error"],"invalid")
        self.assertEqual(m.invoke(b'{"action":"status","action":"enable","lan":"eth0"}')["error"],"invalid")
        self.assertFalse(self.calls)

    def test_failed_activation_of_observer_rolls_back(self):
        self.monitor.side_effect = OSError("systemd unavailable")
        self.assertFalse(self.call("enable")["ok"])
        self.assertIsNone(self.data)
        self.assertFalse(m.PROFILE.exists())
        self.assertFalse(m.JOURNAL.exists())
        self.assertEqual(m.number(m.CONF/"eth0"/"disable_ipv6"),1)

    def test_busy(self):
        with patch.object(m,"quiescent",side_effect=ValueError("busy")):
            self.assertEqual(self.call("enable")["error"],"busy")
        self.assertFalse(self.calls)


    def test_link_loss_waits_without_replacing_firewall(self):
        self.assertTrue(self.call("enable")["ok"])
        carrier = m.SYS / "eth0" / "carrier"
        m.ADDR.write_text("fe800000000000000000000000000001 02 40 20 80 eth0\n")
        original = m.JOURNAL.read_bytes()
        for i in range(20):
            carrier.write_text(str(i%2))
            self.assertTrue(m.reconcile())
            status=m.status()
            self.assertEqual(status["state"],"ready" if i%2 else "waiting")
            self.assertEqual(status["address"],"fe80::1" if i%2 else "")
            self.assertEqual(m.JOURNAL.read_bytes(),original)
        self.assertEqual(sum(bool(script) for _,script in self.calls),1)

    def test_recover_ipv6_only_with_original_rules(self):
        self.assertTrue(self.call("enable")["ok"])
        flag = m.CONF/"eth0/disable_ipv6"
        flag.write_text("1")
        self.assertTrue(m.reconcile())
        self.assertEqual(m.number(flag),0)
        previous = self.data[1]["chain"]["name"]
        self.data[1]["chain"]["name"]="foreign"
        with self.assertRaises(ValueError):
            m.reconcile()
        self.assertEqual(m.number(flag),1)
        self.assertEqual(self.data[1]["chain"]["name"],"foreign")
        self.data[1]["chain"]["name"]=previous
        self.assertTrue(m.reconcile())
        self.assertEqual(m.number(flag),0)

    def test_corrupt_journal_preserves_foreign_state(self):
        self.assertTrue(self.call("enable")["ok"])
        info=m.load(m.JOURNAL)
        for patching in (dict(prior=[]),dict(v=True),dict(index=0),dict(tag="different")):
            m.private(m.JOURNAL, dict(info,**patching))
            self.assertEqual(m.invoke(b'{"action":"status"}')["error"],"conflict")
            self.assertEqual(self.call("disable")["error"],"conflict")
        self.assertTrue(self.data and m.PROFILE.exists())
