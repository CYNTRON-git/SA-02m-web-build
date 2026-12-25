#!/usr/bin/env python3
# comment-mutation-proof-exempt: drives real packaged destinations and both old and current migration callbacks with disposable state only.
"""A 1.0.8.13 file update invokes the MAC pin command before service restarts."""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "opt/sa02m-update"))
from lib import PackageError, validate_package as vp

spec = importlib.util.spec_from_file_location("pack14", ROOT / "scripts/pack-offline-update.py")
pack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pack)
RECEIVERS = ("a9f6b48ea3d3ff245d758dfc4cf194f425e8990d", "00b7715f8047b22ccbd4d92fbd9b6361526611d5")
MIGRATION_TEST = b"""import sys
from pathlib import Path
assert sys.argv[1:] == ['pin-active'] and sys.flags.isolated
Path('called').write_text('active')
if Path('rejected').exists(): sys.exit(1)
"""


def delivered(blob):
    directory = os.environ.get("SA02M_RELEASED_UPDATER_BLOBS")
    raw = ((Path(directory) / blob).read_bytes() if directory else
           subprocess.check_output(["git", "cat-file", "blob", blob], cwd=ROOT))
    assert hashlib.sha1(b"blob " + str(len(raw)).encode() + b"\0" + raw).hexdigest() == blob
    return raw.decode()


class PinTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.r = Path(tmp.name).resolve()
        self.stage = self.r / "staging/fixture"
        self.ota = self.stage / "overlay"
        self.meta = self.stage / "meta"
        self.meta.mkdir(parents=True)
        self.probe = self.r / vp._MAC_PIN
        self.probe.parent.mkdir(parents=True)
        self.probe.write_bytes(MIGRATION_TEST)
        self.probe.chmod(0o755)
        self.marker = self.r / "called"
        (self.meta / "signature_ok").write_bytes(b"1\n")
        paths = set(vp._MAC_INPUTS)
        for path in paths:
            self.assertTrue(any(pack.path_matches(path, p) for p in pack.load_allowlist_patterns()))
            dst = self.ota / path
            dst.parent.mkdir(exist_ok=True, parents=True)
            shutil.copyfile(ROOT / path, dst)
        (self.ota / vp._MAC_PIN).write_bytes(MIGRATION_TEST)
        deploy = pack.build_deploy_list(sorted(paths), pack.load_deploy_map(), "1.0.8.3")
        self.mf = dict(version="1.0.8.14", services=pack.build_services_block("1.0.8.3"), deploy=deploy)
        self.mf["migrations"] = [vp.mac_pin_descriptor(self.mf, self.ota)]
        # Retarget only the two trusted roots, operator uid and interpreter.
        # No host update state, networking, MPLC files or real key is used.
        v = Path(vp.__file__)
        content = v.read_text()
        for needle, subst in (
            ('Path("/var/lib/sa02m-update/staging")', 'Path(' + repr(str(self.stage.parent)) + ')'),
            ('command = Path("/") / _MAC_PIN', 'command = Path(' + repr(str(self.r)) + ') / _MAC_PIN'),
            ('["/usr/bin/python3", "-I", "-B", str(command)', '[sys.executable, "-I", "-B", str(command)'),
            ('if (os.geteuid() != 0 or staging.parent', 'if (staging.parent'),
            ('st.st_uid or ', 'st.st_uid != os.geteuid() or '),
        ):
            self.assertIn(needle, content)
            content = content.replace(needle, subst)
        self.validator = self.r / v.name
        self.validator.write_text(content)
        for name in ("__init__.py", "semver.py"):
            shutil.copyfile(v.parent / name, self.r / name)
        self.runner = (ROOT / "etc/sa02m-update-runner.sh").read_text()

    def callback(self, ok, source=None):
        source = source or self.runner
        (self.meta / "manifest.json").write_text(json.dumps(self.mf))
        self.marker.unlink(missing_ok=True)
        caller = "set -eu\nSTATEDIR=$PWD\nVALIDATE_PY=$PWD/validate_package.py\nlog() { :; }\n"
        for function in ("manifest_path", "run_migrations"):
            block = re.search("^" + function + r"\(\) \{.*?^\}", source, re.M | re.S)
            self.assertIsNotNone(block)
            caller += block.group() + "\n"
        result = subprocess.run(["bash", "-c", caller + "run_migrations fixture"], cwd=self.r,
                                text=True, timeout=12, capture_output=True)
        self.assertEqual(result.returncode == 0, ok, result.stderr)

    def test_installed_and_proposed_receivers(self):
        for source in (self.runner, *map(delivered, RECEIVERS)):
            with self.subTest(receiver=hashlib.sha256(source.encode()).hexdigest()[:8]):
                self.assertLess(source.index('if ! apply_deploy_items "$txn"'),
                                source.index('if ! run_migrations "$txn"'))
                self.assertLess(source.index('if ! run_migrations "$txn"'),
                                source.index('if ! restart_services_and_health "$txn"'))
                self.callback(True, source)
                self.assertEqual(self.marker.read_text(), "active")
                (self.r / "rejected").touch()
                self.callback(False, source)
                self.assertTrue(self.marker.is_file())
                (self.r / "rejected").unlink()

    def test_no_migration_for_unrelated_delivery(self):
        self.mf["migrations"] = []
        self.callback(True)
        self.assertFalse(self.marker.exists())

    def test_unsigned_upload_and_substitution_rejected(self):
        (self.meta / "signature_ok").write_bytes(b"0\n")
        self.callback(False)
        self.assertFalse(self.marker.exists())
        (self.meta / "signature_ok").write_bytes(b"1\n")
        self.probe.write_bytes(MIGRATION_TEST + b"\n")
        self.callback(False)
        self.assertFalse(self.marker.exists())

    def test_unsupported_action_rejected(self):
        self.mf["migrations"][0]["script"] = "usr/local/sbin/other"
        self.callback(False)
        self.assertFalse(self.marker.exists())

    def test_incomplete_delivery_or_preemptive_stop_rejected(self):
        self.mf["services"]["stop_before_apply"].append("mplc4.service")
        with self.assertRaises(PackageError):
            vp.mac_pin_descriptor(self.mf, self.ota)
        self.mf["services"]["stop_before_apply"].pop()
        self.mf["deploy"][0]["dst"] += ".old"
        with self.assertRaises(PackageError):
            vp.mac_pin_descriptor(self.mf, self.ota)


if __name__ == "__main__":
    unittest.main()
