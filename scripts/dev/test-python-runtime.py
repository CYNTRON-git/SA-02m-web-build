#!/usr/bin/python3
# comment-mutation-proof-exempt: exercises wheel contents, runtime entry points, native integrity and refusal on filesystem mutations.
"""Offline product catalogue, trust and consumer-boundary regressions."""
from contextlib import ExitStack, redirect_stdout
from email.parser import BytesParser
import hashlib
import io
import json
import os
import runpy
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest.mock import patch
import zipfile

ROOT=Path(__file__).resolve().parents[2]
CAT=ROOT/"opt/sa02m-python-manager"
sys.path.insert(0,str(CAT))
from integrity import Unavailable, sha, tree_digest, trusted
from native_guard import stamp,check
import runtime
from runtime import Catalogue

sys.path.insert(0,str(ROOT/"opt/sa02m-runtime-transition"))
import retirement


class RuntimeTest(unittest.TestCase):
    def setUp(self):
        self.manifest=json.loads((CAT/"runtime.json").read_bytes())
        self.map=json.loads((CAT/"consumers.json").read_bytes())

    def test_exact_wheels_and_transitive_requirements(self):
        data=self.manifest
        pins=data["packages"]
        wheelhouse=CAT/"wheelhouse"/data["wheelset"]
        self.assertEqual(set(p.name for p in wheelhouse.iterdir()),{r["file"] for r in pins.values()})
        for name,row in pins.items():
            path=wheelhouse/row["file"]
            self.assertEqual((path.stat().st_size,sha(path)),(row["bytes"],row["sha256"]))
            with zipfile.ZipFile(path) as archive:
                metadata,=[p for p in archive.namelist() if p.endswith(".dist-info/METADATA")]
                meta=BytesParser().parsebytes(archive.read(metadata))
                self.assertEqual(meta["Version"],row["version"])
                self.assertFalse(any(p.endswith(".pth") for p in archive.namelist()))
        for group, config in data["groups"].items():
            expected=[f"{n}=={pins[n]['version']} --hash=sha256:{pins[n]['sha256']}" for n in config["packages"]]
            self.assertEqual((CAT/(group+".lock")).read_text().splitlines(),expected)

    def test_runtime_group_tracks_exact_consumers(self):
        entries=self.map["entries"]
        for name,row in entries.items():
            self.assertIn(row["group"],self.manifest["groups"])
            self.assertTrue((ROOT/row["source"]).is_file(),name)
            if row["kind"]=="script":
                path=row["target"].replace("/usr/local/libexec/sa02m-phase-energy","/opt/sa02m-phase-energy")
                self.assertTrue((ROOT/path.removeprefix("/")).is_file(),name)
            if name.startswith("sa02m-"):
                self.assertIn("ExecStart=",(ROOT/row["source"]).read_text())
        for service in ("sa02m-modbus-mqtt","sa02m-telemetry","sa02m-rs485-roster","sa02m-phase-energy"):
            self.assertEqual(entries[service]["group"],"mqtt")
        for item in self.map["preserved"]:
            self.assertTrue(all((ROOT/path).is_file() for path in item["sources"]))

    def test_bridge_has_exact_native_targets_and_single_metadata(self):
        rows=json.loads((CAT/"bridge.json").read_bytes())
        self.assertEqual(sha(CAT/"bridge.json"),self.manifest["bridge_sha256"])
        files={r["path"] for r in rows["files"]}
        self.assertEqual(len(files),len(rows["files"]))
        self.assertEqual(set(rows["packages"]),{"python3-cffi-backend","python3-cryptography"})
        self.assertTrue(any(p.endswith("_rust.abi3.so") for p in files))
        self.assertTrue(any(p.startswith("_cffi_backend.") and p.endswith(".so") for p in files))
        self.assertFalse(any("cryptography.egg-info" in p or p.endswith((".pth",".pyc")) for p in files))

    def test_opcua_uses_private_native_closure_and_new_entry(self):
        group=self.manifest["groups"]["opcua"]
        self.assertFalse(group["bridge"])
        self.assertEqual(len(group["packages"]),13)
        self.assertTrue({"cryptography","asyncua","cffi","pycparser"}<=set(group["packages"]))
        entry=self.map["entries"]["sa02m-mqtt-opcua"]
        self.assertEqual(entry["group"],"opcua")
        self.assertTrue(entry["target"].endswith("/sa02m-mqtt-opcua-managed.py"))
        self.assertTrue((ROOT/entry["source"]).read_text().count("/sa02m-mqtt-opcua.py -c")==1)
        native=group["native"]
        self.assertEqual(native["openssl"],"4.1.1")
        self.assertEqual(self.manifest["packages"]["cryptography"]["version"], "51.0.1")
        path=CAT/"wheelhouse"/self.manifest["wheelset"]
        for pin,ident in native["members"].items():
            with zipfile.ZipFile(path/self.manifest["packages"][pin]["file"]) as wheel:
                import hashlib
                self.assertEqual(hashlib.sha256(wheel.read(ident["path"])).hexdigest(),ident["sha256"])

    def test_hostile_pythonpath_and_foreign_runtime(self):
        with tempfile.TemporaryDirectory() as tmp:
            script=Path(tmp)/"sitecustomize.py"
            script.write_text("raise SystemExit(69)")
            env=dict(os.environ,PYTHONPATH=tmp,PYTHONUSERBASE=tmp)
            proc=subprocess.run([sys.executable,"-I","-B",str(CAT/"launch.py"),"missing"],env=env,capture_output=True,text=True)
            self.assertNotEqual(proc.returncode,0)
            self.assertIn("KeyError",proc.stderr)
            proc=subprocess.run([sys.executable,"-I","-S","-B",str(CAT/"runtime.py"),"verify","../bad"],env=env,capture_output=True,text=True)
            self.assertEqual(proc.returncode,1)
            self.assertEqual(json.loads(proc.stdout)["code"],"verification_failed")

    def test_native_guard_rejects_sticky_ancestor(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            target=root/"native.so"
            target.write_bytes(b"native-fixture")
            signature=[42,43,14,5,6]
            (root/"native-guard.json").write_text(json.dumps({"all":[str(target)],"mqtt":[],
                    "signatures":{str(target):{"stat":signature,"sha256":sha(target)}}}))
            with self.assertRaisesRegex(ValueError,"unsafe native"):check(root/"mqtt")

    @unittest.skipUnless(os.geteuid()==0, "requires root-owned fixture under /run")
    def test_native_guard_accepts_identical_clone_and_rejects_changed_bytes(self):
        with tempfile.TemporaryDirectory(dir="/run") as tmp:
            root=Path(tmp)
            target=root/"native.so"
            target.write_bytes(b"original")
            signature={"stat":stamp(target),"sha256":sha(target)}
            (root/"native-guard.json").write_text(json.dumps({"all":[str(target)],"mqtt":[],
                    "signatures":{str(target):signature}}))
            check(root/"mqtt")
            replacement=root/"copy"
            replacement.write_bytes(target.read_bytes())
            replacement.replace(target)
            check(root/"mqtt")
            target.write_bytes(b"modified")
            with self.assertRaisesRegex(ValueError,"native runtime changed"):check(root/"mqtt")

    def test_insecure_ancestor_and_wrong_owner_or_type(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)/"empty"
            p.touch()
            with self.assertRaises(Unavailable):trusted(p)
            with self.assertRaises(ValueError):stamp(Path(tmp))

    def test_startup_hook_or_extra_symlink_is_not_accepted(self):
        with tempfile.TemporaryDirectory() as tmp:
            p=Path(tmp)
            (p/"hidden.pth").touch()
            with self.assertRaises(Unavailable):tree_digest(p,{})
            (p/"hidden.pth").unlink()
            (p/"global").symlink_to("/usr/local")
            with self.assertRaises(Unavailable):tree_digest(p,{})

    @unittest.skipUnless(os.geteuid()==0,"requires a trusted catalogue fixture under /run")
    def test_wheelset_refuses_missing_corrupt_or_untracked_wheel(self):
        with tempfile.TemporaryDirectory(dir="/run") as tmp:
            clone=Path(tmp)/"manager"
            shutil.copytree(CAT,clone)
            # Bind-mount modes on a Windows test host can be broader than the
            # production install. Make trust properties explicit in the fixture.
            for path in (clone,*clone.rglob("*")):
                path.chmod(0o755 if path.is_dir() else 0o644)
            cat=Catalogue(clone)
            prior=cat.wheels.parent/"old-release"
            prior.mkdir()
            (prior/"obsolete.whl").touch()
            with patch("runtime.validate_abi"),patch("runtime.validate_bridge"),patch("runtime.validate_native"):
                cat.validate()
                unknown=cat.wheels/"untracked.whl"
                unknown.touch()
                with self.assertRaisesRegex(Unavailable,"wheelhouse inventory mismatch"):cat.validate()
                unknown.unlink()
                wheel=next(cat.wheels.glob("*.whl"))
                saved=wheel.read_bytes()
                wheel.unlink()
                with self.assertRaises(FileNotFoundError):cat.validate()
                wheel.write_bytes(bytes(len(saved)))
                with self.assertRaisesRegex(Unavailable,"file mismatch"):cat.validate()

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0, "requires root-owned cache under /run")
    def test_stage_homekit_from_full_kit_refuses_stale_or_foreign_wheels(self):
        stage = runpy.run_path(str(ROOT/"scripts/stage-homekit-wheels.py"))["stage"]
        with tempfile.TemporaryDirectory(dir="/run") as folder:
            root = Path(folder)
            src, dest = root/"source", root/"destination"
            wheels = src/"vendor/homekit"
            refs = src/"vendor-src/admission/homekit"
            lockbase = src/"opt/sa02m-homekit"
            for path in (wheels,refs,lockbase):
                path.mkdir(parents=True)
            blob = b"the authenticated distribution"
            digest = hashlib.sha256(blob).hexdigest()
            name = "private-1.0-cp312-cp312-linux_armv7l.whl"
            (wheels/name).write_bytes(blob)
            (refs/"package-files.json").write_text(json.dumps({"wheels":{name:{"bytes":len(blob),"sha256":digest}}}))
            (lockbase/"requirements.lock").write_text("private==1.0 --hash=sha256:"+digest+"\n")
            self.assertEqual(stage(src,dest),1)
            self.assertEqual((dest/name).read_bytes(),blob)
            (wheels/name).write_bytes(b"changed")
            with self.assertRaisesRegex(ValueError,"incorrect locked wheel"):
                stage(src,dest)
            self.assertEqual((dest/name).read_bytes(),blob)
            (wheels/name).write_bytes(blob)
            foreign = dest/"user-1-py3-none-any.whl"
            foreign.write_bytes(b"retain")
            with self.assertRaisesRegex(ValueError,"unrecognized existing wheel"):
                stage(src,dest)
            self.assertEqual(foreign.read_bytes(),b"retain")

    def test_bind_aliases_use_decoded_underlying_mount_root(self):
        folder = Path("/real base/releases/old")
        own, alias = list(retirement.mounts(
            b"12 1 8:1 / / rw - ext4 /dev/root rw\n"
            b"14 1 8:1 /real\\040base/releases/old /alt rw - ext4 /dev/root rw\n"))
        self.assertFalse(retirement.mounted_alias(folder, b"8:1", folder, own, [own]))
        self.assertTrue(retirement.mounted_alias(folder, b"8:1", folder, own, [own,alias]))
        self.assertTrue(retirement.mounted_alias(folder, b"8:1", folder, own,
                        [own,(b"8:1",folder.parent,Path("/another"))]))

    @unittest.skipUnless(sys.platform == "linux" and os.geteuid() == 0, "requires root-owned release state on Linux")
    def test_retire_only_previous_stock_after_new_boot_and_retry(self):
        with tempfile.TemporaryDirectory(dir="/run") as tmp, ExitStack() as patches:
            root = Path(tmp)
            base, wheels, state = (root / name for name in ("python", "wheels", "state"))
            for dest in (base/"releases", wheels, state):
                dest.mkdir(parents=True)
            oldhash = sorted(retirement.OLD_MANIFESTS)[0]
            rid, newrid, manifest = "1"*64, "2"*64, "3"*64
            old = base/"releases"/rid
            old.mkdir()
            (old/"owned").write_text("owned")
            selected = {"release_id": newrid, "manifest_sha256": manifest}
            previous = {"boot_id":"previous", "phase":"owned", "source":"source"}
            result = {"phase":"complete", "source":"source", "boot_id":"current", "runtime":selected}
            index = base/("prepared-"+oldhash+".json")
            index.write_text(json.dumps({"release_id":rid}))
            (state/"active").write_text(json.dumps(selected))
            for key, value in (("BASE",base),("STATE",state),("WHEELS",wheels),("PENDING",state/"pending"),
                               ("ACTIVE",state/"active")):
                patches.enter_context(patch.object(retirement,key,value))
            catalogue = SimpleNamespace(identity=manifest,manifest={"wheelset":"new","groups":{}})
            patches.enter_context(patch.object(runtime,"Catalogue",return_value=catalogue))
            def verify(folder, *args):
                self.assertEqual((folder/"owned").read_text(), "owned")
            patches.enter_context(patch.object(retirement,"verify_release",side_effect=verify))
            sentinel = base/"releases"/("9"*64)
            sentinel.mkdir()
            (sentinel/"foreign").write_text("retain")
            retirement.retire(dict(previous,boot_id="current"),result,"current")
            self.assertTrue(old.exists())
            (state/"pending").write_text("{}")
            with self.assertRaisesRegex(ValueError, "previous_python_release_unverified"):
                retirement.retire(dict(previous, boot_id="current"), result, "current")
            self.assertTrue(old.exists() and index.exists())
            (state/"pending").unlink()
            with (old/"owned").open() as handle:
                with self.assertRaises(BlockingIOError):
                    retirement.retire(previous,result,"current")
                self.assertEqual(handle.read(), "owned")
            self.assertTrue((state/"pending").is_file())
            with patch.object(retirement.shutil,"rmtree",side_effect=OSError("power loss after rename")):
                with self.assertRaisesRegex(OSError,"power loss"):
                    retirement.retire(previous,result,"current")
            self.assertTrue((old.parent/(".retired-pyca50-"+rid)).exists())
            self.assertTrue(index.is_file())
            retirement.retire(dict(previous,boot_id="current"),result,"current")
            self.assertFalse(index.exists() or old.exists() or (state/"pending").exists())
            self.assertTrue((sentinel/"foreign").is_file())
            self.assertEqual(json.loads((state/"active").read_bytes()),selected)

    @unittest.skipUnless(os.geteuid() == 0, "requires a trusted venv under /run")
    def test_group_probe_budget_for_preparation_and_verification(self):
        interpreter = Path(sys.executable).resolve()
        target = {"interpreter": {"path": str(interpreter)}, "python": f"{sys.version_info.major}.{sys.version_info.minor}"}
        group = {"imports": [], "packages": [], "bridge": False}
        cat = SimpleNamespace(dir=CAT, target=target, manifest={"groups": {"home": group}, "packages": {}})
        manager = runtime.Manager(cat)
        with tempfile.TemporaryDirectory(dir="/run") as tmp:
            path = Path(tmp)/"home"
            subprocess.run([str(interpreter), "-I", "-m", "venv", "--without-pip", str(path)], check=True)
            with patch.object(runtime, "run", wraps=runtime.run) as probe:
                prepared = manager.inspect("home", path)
                verified = manager.inspect("home", path, prepared["tree_sha256"])
                self.assertEqual(prepared, verified)
                self.assertEqual(prepared["distributions"], {})
                self.assertEqual(probe.call_count, 2)
                for call in probe.call_args_list:
                    argv, timeout = call.args
                    self.assertEqual(argv[:4], [str(path/"bin/python"), "-I", "-B", str(CAT/"probe.py")])
                    self.assertEqual(timeout, 120)
                (path/"unexpected").touch()
                with self.assertRaisesRegex(Unavailable, "runtime bytes changed"):
                    manager.inspect("home", path, prepared["tree_sha256"])
                self.assertEqual(probe.call_count, 2)

    def test_verify_retries_only_a_real_subprocess_deadline(self):
        def expired():
            subprocess.run([sys.executable, "-c", "import time; time.sleep(10)"], timeout=0.04)

        def corrupt():
            raise ValueError("file mismatch: timed out after 35 seconds")

        def passed():
            return {"ok": True}

        cases = (
            ("verify", [expired, passed], 0, None, 1),
            ("verify", [expired, expired], 1, "verification_timeout", 1),
            ("verify", [corrupt], 1, "verification_failed", 0),
            ("verify", [expired, corrupt], 1, "verification_failed", 1),
            ("prepare", [expired], 1, "verification_failed", 0),
        )
        for action, steps, expected_rc, code, retries in cases:
            with self.subTest(action=action, steps=[step.__name__ for step in steps]):
                argv = ["runtime.py", action] + (["a"*64] if action == "verify" else [])
                attempts = iter(steps)
                output = io.StringIO()
                with (patch.object(sys, "argv", argv),
                      patch.object(runtime, "sys", SimpleNamespace(flags=SimpleNamespace(isolated=1, no_site=1))),
                      patch.object(runtime, "Catalogue"), patch.object(runtime, "Manager") as manager,
                      patch.object(runtime, "sleep", create=True) as pause, redirect_stdout(output)):
                    command = getattr(manager.return_value, action)
                    command.side_effect = lambda *args: next(attempts)()
                    self.assertEqual(runtime.main(), expected_rc)
                result = json.loads(output.getvalue())
                self.assertIs(result["ok"], expected_rc == 0)
                self.assertEqual(result.get("code"), code)
                self.assertEqual(command.call_count, len(steps))
                self.assertEqual(manager.call_count, len(steps))
                if code == "verification_timeout":
                    self.assertNotIn(sys.executable, result["error"])
                self.assertEqual(pause.call_count, retries)

    def test_system_manager_requires_no_site_and_returns_json(self):
        p=subprocess.run([sys.executable,"-I","-B",str(CAT/"runtime.py"),"prepare"],capture_output=True,text=True)
        self.assertEqual(p.returncode,1)
        self.assertIn("without site",json.loads(p.stdout)["error"])


if __name__=="__main__":
    unittest.main()
