#!/usr/bin/env python3
"""Exercise the actual unit command chain offline, never starting PID 1 units.
Redirect only protected /run paths and the expected owner UID to the temporary
test user. No probe, reboot, serial port, broker or hardware command is used.
Pass --source /path/to/old/tree for the fail-before comparison.
"""
import argparse
import configparser
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile
import unittest

ap = argparse.ArgumentParser(add_help=False)
ap.add_argument("--source", type=Path, default=Path(__file__).resolve().parents[2])
args, rest = ap.parse_known_args()
ROOT = args.source.resolve()
NAMES = ("sa02m-flasher", "sa02m-serial-gateway", "sa02m-modbus-mqtt", "sa02m-port-coordinator")
UID = "618a4604-df3f-4b1f-b72a-eec9dafd1ef1"
DROP = "60-sa02m-boot-admission.conf"
UPDATE = "/usr/local/libexec/sa02m-update-runner"
REC = "sa02m-update-recover.service"


def unit(path):
    ini = configparser.ConfigParser(interpolation=None, strict=False)
    ini.read(path)
    return ini


class BootAdmission(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.t = Path(temp.name)
        self.state = self.t / "state"
        self.state.mkdir()
        (self.state / "controller-state-v1").write_text("1")
        self.run = self.t / "run"
        self.run.mkdir()
        self.ready = self.run / "sa02m-boot-writers.ready"
        self.candidate = self.run / "sa02m-boot-writers.candidate"
        self.tx = self.state / "transaction.json"
        self.calls = self.t / "calls"
        self.calls.touch()
        self.bin = self.t / "bin"
        self.bin.mkdir()
        self.client = self.t / "client"
        self.client.write_text((ROOT / "etc/sa02m-update-runner.sh").read_text().replace("/run/sa02m-port-coordinator/maintenance.lock", str(self.run / "coordinator/maintenance.lock")).replace("/run/systemd/system/", str(self.run / "units")+"/").replace("/run/sa02m-update-inactive-port-permit", str(self.run / "port-permit")))
        lib = self.t / "pkg/lib"
        shutil.copytree(ROOT / "opt/sa02m-update/lib", lib)
        secure = lib / "state_security.py"
        secure.write_text(secure.read_text().replace("OWNER_UID = 0", "OWNER_UID = os.geteuid()"))
        # Every service/control operation is inert; the queue can be refused.
        for name in ("systemctl", "systemd-run", "busctl", "sync"):
            shim = self.bin / name
            shim.write_text("""#!/bin/sh
echo "${0##*/} $*" >> "$CALLS"
case "${0##*/}:$*" in
   "systemctl:start --no-block sa02m-update-verify.service"|"systemd-run:"*) exit "${QUEUE_RC:-0}";;
   "busctl:"*) exit 1;;
esac
exit 0
""")
            shim.chmod(0o755)
        self.env = dict(PATH=str(self.bin)+":/usr/bin:/bin", LC_ALL="C", CALLS=str(self.calls),
                        SA02M_UPDATE_STATEDIR=str(self.state), SA02M_WEB_BUILD_STATEDIR=str(self.t / "legacy"),
                        SA02M_IMAGING_LOCK=str(self.run / "imaging"), SA02M_BOOT_CANDIDATE=str(self.candidate),
                        SA02M_UPDATE_VALIDATE_PY=str(lib / "validate_package.py"),
                        SA02M_WEB_VERSION_FILE=str(self.t / "VERSION"))
        self.unit = unit(ROOT / "etc/systemd" / REC)

    def journal(self, stage, result="pending", **kw):
        row = dict(schema_version=1, id=UID, operation="update", source="file", stage=stage, result=result,
                   finished_at="2026-01-01T10:00:00Z", runtime_wdt_prev_usec="", files_done=3, files_total=3, target_version="9.9")
        row.update(kw)
        self.tx.write_text(json.dumps(row))
        return row

    def execute(self, args):
        # The real unit commands and arguments, scoped to this disposable tmp.
        cmd = shlex.split(args)
        if cmd[0] == UPDATE:
            cmd = ["bash", str(self.client), *cmd[1:]]
        else:
            assert cmd[0] in ("/usr/bin/rm", "/usr/bin/mv")
            cmd = [s.replace("/run/sa02m-", str(self.run) + "/sa02m-") for s in cmd]
        return subprocess.run(cmd, check=False, env=self.env, cwd=self.t, capture_output=True, timeout=15)

    def boot(self):
        if self.unit.has_option("Service", "Environment"):
            k, v = self.unit["Service"]["Environment"].split("=", 1)
            self.env[k] = v
        for key in ("ExecStartPre", "ExecStart", "ExecStartPost"):
            if key in self.unit["Service"]:
                run = self.execute(self.unit["Service"][key])
                if run.returncode:
                    break
        return run

    def can_start(self):
        paths = []
        for n in NAMES:
            ini = unit(ROOT / "etc/systemd/system" / (n+".service.d") / DROP)
            paths.append(ini.get("Unit", "ConditionPathExists", fallback=None))
        # Against the old tree no guard exists: writers are not blocked by a
        # failed predecessor. This only evaluates the shipped path condition,
        # not systemd's complete unit graph or a running physical device.
        return [not p or Path(p.replace("/run/", str(self.run)+"/", 1)).exists() for p in paths]

    def closed(self):
        run = self.boot()
        self.assertEqual(self.can_start(), [False]*4, run.stderr.decode())
        self.assertNotEqual(run.returncode, 0)
        self.assertFalse(self.ready.exists())

    def test_clean_boot_and_no_runtime_conflict(self):
        run = self.boot()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertEqual(self.can_start(), [True]*4)
        self.assertEqual(self.ready.read_text().strip(), "clear")
        for op in ("apply", "reclaim", "verify"):
            self.assertEqual(self.execute(UPDATE+" "+op).returncode, 0)
            self.assertTrue(self.ready.is_file())
        self.assertNotIn("start sa02m-update-recover", self.calls.read_text())

    def test_unmodified_runner_entrypoint_clean_then_damaged(self):
        # These two branches do not touch the real fixed UART paths. Execute
        # the release runner byte-for-byte, not the path-rebased fixture.
        self.client = ROOT/"etc/sa02m-update-runner.sh"
        run = self.boot()
        self.assertEqual(run.returncode, 0, run.stderr)
        self.assertTrue(self.ready.is_file())
        self.tx.write_text("{")
        self.closed()

    def test_proven_abandoned_preapply_survives_two_boots_but_no_generic_error(self):
        for phase in ("uploaded","validating","cancelled"):
            with self.subTest(phase=phase):
                self.journal(phase, "cancelled" if phase == "cancelled" else "pending",files_done=0,files_total=0)
                for _ in range(2):
                    self.ready.unlink(missing_ok=True)
                    r=self.boot()
                    self.assertEqual(r.returncode,0,r.stderr)
                    self.assertEqual(self.ready.read_text().strip(),"failed-before-deploy")
                data=json.loads(self.tx.read_text())
                self.assertEqual((data["stage"],data["error_code"],data["predeploy_failure"]["stage"]),("error","E_POWER",phase))
                data["predeploy_failure"]["id"]="not-this-transaction"
                self.tx.write_text(json.dumps(data))
                self.closed()
        self.journal("error","failed",files_done=0,files_total=0,error_code="E_POWER",error_message="power loss before apply")
        self.closed()

    def test_early_stage_with_durable_deploy_residue_is_not_wiped_or_granted(self):
        self.journal("uploaded",files_done=0,files_total=0)
        journal=self.state/"staging"/UID/"journal.jsonl"
        journal.parent.mkdir(parents=True)
        journal.write_text("keep evidence")
        for _ in range(2):
            self.closed()
            self.assertEqual(journal.read_text(),"keep evidence")
            self.assertEqual(json.loads(self.tx.read_text())["stage"],"uploaded")

    def test_real_file_signature_rejection_never_admits_package_but_recovers_ports_twice(self):
        import hashlib, runpy
        support = runpy.run_path(str(ROOT/"opt/sa02m-update/tests/test_validate_package.py"))
        payload = support["_build_payload_gz"]()
        manifest = support["_sample_manifest"](payload_sha256=hashlib.sha256(payload).hexdigest(),payload_size=len(payload))
        package=self.t/"rejected.sa02m"
        package.write_bytes(support["_build_sa02m"](manifest,payload,"!not-base64!"))
        self.journal("validating",files_done=0,files_total=0,package_path=str(package))
        # Substitute only the external maintenance broker's read-only idle
        # assertion. Package validation and the E_SIG path are the shipped code.
        coord=self.t/"coordinator";coord.mkdir()
        (coord/"sa02m_ports.py").write_text("def assert_idle_for_maintenance(): pass")
        self.client.write_text(self.client.read_text().replace('"/opt/sa02m-port-coordinator"',json.dumps(str(coord))).replace("/var/lib/sa02m-runtime-transition/capture.json",str(self.t/"capture")))
        self.env["SA02M_WEB_LOG_SCRUB_LIB"]=str(self.t/"no-scrub")
        r=self.execute(UPDATE+" apply")
        self.assertNotEqual(r.returncode,0)
        self.assertIn(b"manifest.sig is not valid base64",r.stderr)
        row=json.loads(self.tx.read_text())
        self.assertEqual((row["result"],row["error_code"],row["predeploy_failure"]["origin"]),("failed","E_SIG","file-validator-rejected"))
        for _ in range(2):
            self.ready.unlink(missing_ok=True)
            r=self.boot()
            self.assertEqual(r.returncode,0,r.stderr)
            self.assertEqual(self.ready.read_text().strip(),"failed-before-deploy")
            self.assertEqual(json.loads(self.tx.read_text())["result"],"failed")
        (self.state/"maintenance").touch()
        self.closed()

    def maintenance_broker(self, refuse):
        coord = self.t/"busy-coordinator"
        coord.mkdir(exist_ok=True)
        (coord/"sa02m_ports.py").write_text(
            "from pathlib import Path\n"
            "def assert_idle_for_maintenance():\n"
            "    Path('maintenance-probe-called').touch()\n"
            + ("    raise RuntimeError('fixture bus in use')\n" if refuse else "")
        )
        self.client.write_text(self.client.read_text().replace('"/opt/sa02m-port-coordinator"', json.dumps(str(coord)))
                               .replace("/var/lib/sa02m-runtime-transition/capture.json", str(self.t/"capture")))
        self.env["SA02M_WEB_LOG_SCRUB_LIB"] = str(self.t/"no-scrub")

    def test_early_busy_never_applies_or_stops_services_and_two_boots_admit(self):
        self.maintenance_broker(refuse=True)
        for phase in ("uploaded", "validating"):
            with self.subTest(phase=phase):
                pkg = self.state/"incoming"/"package.sa02m"
                pkg.parent.mkdir(exist_ok=True)
                pkg.write_bytes(b"fixture preserved")
                self.journal(phase, files_done=0, files_total=0, package_path=str(pkg))
                r = self.execute(UPDATE+" apply")
                self.assertNotEqual(r.returncode, 0)
                self.assertIn(b"fixture bus in use", r.stderr)
                self.assertTrue((self.t/"maintenance-probe-called").exists())
                row = json.loads(self.tx.read_text())
                self.assertEqual((row["stage"], row["result"], row["error_code"]), ("error", "failed", "E_BUSY"))
                self.assertEqual(self.calls.read_text(), "")
                self.assertEqual(pkg.read_bytes(), b"fixture preserved")
                for path in (self.state/"maintenance", self.state/"maintenance.tmp", self.state/"staging"/UID,
                             self.state/"runner"/UID, self.run/"imaging"):
                    self.assertFalse(path.exists(), str(path))
                boots = []
                for _ in range(2):
                    self.ready.unlink(missing_ok=True)
                    r = self.boot()
                    boots.append((r.returncode, self.can_start()))
                    self.assertEqual(json.loads(self.tx.read_text()), row)
                self.assertEqual(boots, [(0, [True]*4)]*2, r.stderr)
                self.assertEqual(row["predeploy_failure"],
                                 {"id": UID, "version": 1, "origin": "early-port-maintenance-refused", "stage": phase})

    def test_same_busy_message_is_not_authority_for_resumed_or_later_apply(self):
        self.maintenance_broker(refuse=True)
        self.journal("applying", files_done=0, files_total=0)
        failure = self.execute(UPDATE+" apply")
        row = json.loads(self.tx.read_text())
        self.assertIn(b"fixture bus in use", failure.stderr)
        self.assertEqual((row["stage"], row["error_code"]), ("error", "E_BUSY"))
        self.assertIsNone(row.get("predeploy_failure"))
        for _ in range(2):
            self.closed()
        self.journal("uploaded", files_done=0, files_total=0)
        self.env["SA02M_UPDATE_REEXEC"] = "1"
        failure = self.execute(UPDATE+" apply")
        self.assertIn(b"fixture bus in use", failure.stderr)
        self.assertIsNone(json.loads(self.tx.read_text()).get("predeploy_failure"))
        self.closed()

    def test_early_busy_with_a_durable_deploy_record_is_not_admitted(self):
        self.maintenance_broker(refuse=True)
        self.journal("uploaded", files_done=0, files_total=0)
        journal = self.state/"staging"/UID/"journal.jsonl"
        journal.parent.mkdir(parents=True)
        journal.write_text("keep evidence")
        failure = self.execute(UPDATE+" apply")
        self.assertIn(b"fixture bus in use", failure.stderr)
        self.assertIsNone(json.loads(self.tx.read_text()).get("predeploy_failure"))
        for _ in range(2):
            self.closed()
            self.assertEqual(journal.read_text(), "keep evidence")

    def test_bad_json_reboot_and_same_boot_failed_retry(self):
        self.assertEqual(self.boot().returncode, 0)
        self.tx.write_text("{")
        self.closed()
        self.assertEqual(self.tx.read_text(), "{")

    def test_nonzero_lock_failure_even_with_prior_permit(self):
        import fcntl
        self.assertEqual(self.boot().returncode, 0)
        with (self.state/"update.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            self.closed()

    def test_unsafe_ownership_mode_or_missing_bootstrap_does_not_get_healed(self):
        (self.state/"controller-state-v1").unlink()
        self.closed()
        (self.state/"controller-state-v1").write_text("1")
        self.state.chmod(0o777)
        self.closed()
        self.assertEqual(self.state.stat().st_mode & 0o777, 0o777)

    def test_dangling_journal_and_orphan_maintenance(self):
        self.tx.symlink_to(self.t/"nowhere")
        self.closed()
        self.tx.unlink()
        (self.state/"maintenance").touch()
        self.closed()

    def test_unknown_partial_contradictory_or_failed_rollback_not_admitted(self):
        for row in ({"stage":"done"}, self.journal("done", "pending"), self.journal("error", "failed"),
                    self.journal("rolling_back", port_restore_pending="true"), self.journal("unknown"),
                    self.journal("done","success",port_services={"sa02m-flasher":1})):
            with self.subTest(row=row):
                self.tx.write_text(json.dumps(row))
                self.closed()

    def test_incomplete_rollback_rc_zero_from_inner_handler_is_not_success(self):
        self.journal("applying", rollback_archive=None)
        self.closed()
        row = json.loads(self.tx.read_text())
        self.assertEqual((row["stage"], row["result"]), ("error", "failed"))
        self.assertIn("rollback incomplete", row["error_message"])

    def test_factory_reset_pending_vs_terminal(self):
        self.journal("confirmed", operation="factory_reset")
        self.closed()
        self.journal("done","success",operation="factory_reset")
        run = self.boot()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(self.can_start(), [True]*4)

    def test_static_verify_handoff_health_not_claimed(self):
        self.journal("verifying")
        base = self.state/"staging"/UID/"meta"
        base.mkdir(parents=True)
        manifest = dict(schema_version=1,product="SA-02m",model="A40i",arch="armv7l",version="9.9",
                        services={"health":{"units_active":["nginx"]}},
                        deploy=[dict(src=f"opt/sa02m-demo/{n}",dst=f"/opt/sa02m-demo/{n}",mode="0644",owner="root:root") for n in range(4)])
        (base/"profile.exclude").write_text("/opt/sa02m-demo/3\n")
        (base/"manifest.json").write_text(json.dumps(manifest))
        (self.t/"VERSION").write_text("9.9\n")
        run = self.boot()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(self.can_start(), [True]*4)
        self.assertEqual(self.ready.read_text().strip(), "complete-deploy-pending-health")
        self.assertIn("systemctl start --no-block sa02m-update-verify.service", self.calls.read_text())
        self.assertEqual(json.loads(self.tx.read_text())["stage"], "verifying")
        (base/"manifest.json").write_text("{}")
        self.closed()
        (base/"manifest.json").write_text(json.dumps(manifest))
        self.env["QUEUE_RC"] = "1"
        self.env["BOOT_VERIFY_QUEUED"] = "1"
        self.closed()

    def test_rollback_restore_handoff_requires_successful_queue_and_real_flag(self):
        self.journal("rolling_back",port_restore_pending=True)
        run = self.boot()
        self.assertEqual(run.returncode,0,run.stderr)
        self.assertEqual(self.ready.read_text().strip(),"restored-files-pending-services")
        self.env["QUEUE_RC"]="1"
        self.closed()

    def test_original_unit_graph_keeps_diagnostics_and_verify_outside_gate(self):
        self.assertNotIn("Requires=", (ROOT/"etc/systemd"/REC).read_text())
        for n in NAMES:
            cfg = unit(ROOT/"etc/systemd/system"/(n+".service.d")/DROP)
            self.assertEqual(cfg["Unit"]["After"], REC)
            self.assertNotIn("Requires", cfg["Unit"])
            self.assertNotIn("Wants", cfg["Unit"])
        for n in ("nginx","fcgiwrap","sa02m-update","sa02m-update-verify","sa02m-devices-api"):
            self.assertFalse((ROOT/"etc/systemd/system"/(n+".service.d")/DROP).exists())


if __name__ == "__main__":
    unittest.main(argv=[sys.argv[0], *rest], verbosity=2)
