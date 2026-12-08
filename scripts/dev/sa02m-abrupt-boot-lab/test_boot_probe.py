from pathlib import Path
import tempfile
import unittest

from boot_probe import assemble, unit_report, boot_marker

def fake(fields, code=0):
    def run(argv,timeout):
        assert timeout==3
        if argv[0]=="journalctl":
            return 0,"REBOOT REASON: unexpected — no clean-shutdown marker"
        assert argv[:3]==["systemctl","--no-pager","show"]
        return code, "\n".join(f"{k}={v}" for k,v in {"Id":argv[-1], **fields}.items())
    return run

class Boot(unittest.TestCase):
    def setUp(self):
        tmp=tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.unit="sa02m-example.service"
        self.catalog={"format":1,"units":{self.unit:None}}
        self.runner=fake({"LoadState":"loaded","ActiveState":"active","Result":"success",
                          "UnitFileState":"enabled","NRestarts":"0"})
        self.write("proc/sys/kernel/random/boot_id","e37b11f9-a22c-4c48-bdb6-ff120b84a123")
        self.write("proc/uptime","40.301 10.02")
        self.write("proc/self/mountinfo","15 1 4:3 / / rw,relatime - ext4 /dev/mmcblk0p1 rw")
    def write(self, name, text):
        p=self.root/name
        p.parent.mkdir(parents=True,exist_ok=True)
        p.write_text(text+"\n")
    def test_active_not_functional(self):
        report=assemble(self.catalog,[self.unit],self.root,"sa-fixture",self.runner)
        self.assertEqual(report["status"],"UNITS_OBSERVED_FUNCTIONAL_CHECK_REQUIRED")
        self.assertFalse(report["functions_verified"])
        self.assertFalse(report["physical_power_cut_verified"])
    def test_same_boot_and_different_profile(self):
        before=assemble(self.catalog,[],self.root,"sa-fixture",self.runner)
        report=assemble(self.catalog,[self.unit],self.root,"sa-fixture",self.runner,before)
        self.assertEqual(report["status"],"BLOCKED")
        self.assertIn(("boot","same or unknown boot ID"),report["issues"])
        self.assertIn(("profile","different expected services"),report["issues"])
    def test_different_boot_not_power_loss_proof(self):
        before=assemble(self.catalog,[self.unit],self.root,"sa-fixture",self.runner)
        self.write("proc/sys/kernel/random/boot_id","e37b11f9-a22c-4c48-bdb6-ff120b84a122")
        after=assemble(self.catalog,[self.unit],self.root,"sa-fixture",self.runner,before)
        self.assertTrue(after["boot_id_changed"])
        self.assertFalse(after["physical_power_cut_verified"])
    def test_failed_or_restarting_service_is_blocked(self):
        for fields, reason in [
            ({"LoadState":"loaded","ActiveState":"active","Result":"success","NRestarts":"5"},"service_restarted_check_history"),
            ({"LoadState":"loaded","ActiveState":"failed","Result":"signal"},"unit_failed"),
            ({"LoadState":"loaded","ActiveState":"inactive","ConditionResult":"no"},"condition_or_assertion_not_met"),
            ({"LoadState":"not-found","ActiveState":"inactive"},"not_loaded"),
        ]:
            with self.subTest(fields=fields):
                x=assemble(self.catalog,[self.unit],self.root,"sa-fixture",fake(fields))
                self.assertEqual(x["status"],"BLOCKED")
                self.assertIn((self.unit,reason),x["issues"])
    def test_oneshot_needs_nonzero_boot_record(self):
        params={"LoadState":"loaded","ActiveState":"inactive","Type":"oneshot","Result":"success","ExecMainStatus":"0"}
        for n in (0,25):
            expected="UNITS_OBSERVED_FUNCTIONAL_CHECK_REQUIRED" if n else "BLOCKED"
            x=assemble(self.catalog,[self.unit],self.root,"sa-fixture",fake({**params,"ExecMainStartTimestampMonotonic":str(n)}))
            self.assertEqual(x["status"],expected)
    def test_secret_fields_not_published_by_report(self):
        u=unit_report(self.unit,fake({"LoadState":"loaded","ActiveState":"active",
                      "ExecStart":"/bin/unit --token hidden","Environment":"SECRET=hidden"}))
        self.assertNotIn("hidden",repr(u))
    def test_boot_marker_contradiction_requires_manual_review(self):
        def read(*args,**kwargs):
            return 0,"prev shutdown: CLEAN (redacted)\nREBOOT REASON: unexpected — no clean-shutdown marker"
        self.assertEqual(boot_marker(read),"conflicting_marker_messages")
        self.assertFalse(assemble(self.catalog,[self.unit],self.root,"sa-fixture",self.runner)["physical_power_cut_verified"])
    def test_error_id_is_not_success(self):
        r=unit_report(self.unit,lambda *a,**k:(1,"stderr-is-not-unit-data"))
        self.assertEqual(r,{"query":"unavailable"})
if __name__=="__main__":
    unittest.main()
