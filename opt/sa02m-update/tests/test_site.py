"""Exercise the actual online check, controller reservation and locked handoff."""
import io
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
LIB = ROOT / "opt/sa02m-update"
sys.path.insert(0, str(LIB))
from lib import PackageError, site, transaction as tx  # noqa: E402
from lib.control import Controller  # noqa: E402


def release(version="1.0.8.10"):
    return dict(schema=1, product="SA-02m", model="A40i", arch="armv7l", channel="stable",
                version=version, min_version="1.0.5.60", min_updater="1.0.8.3",
                file=f"SA-02m-update-{version}.sa02m", size=3, sha256="a" * 64, repo_commit="c" * 40)


class SiteTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.version = self.root / "VERSION"
        self.version.write_text("# local\n1.0.8.9\n")
        self.cache = self.root / "legacy" / "check.json"
        self.controller = Controller(self.root, systemctl="/bin/true", require_secure=False,
                                     check_path=self.cache, version_file=self.version)

    def check(self, data, **kwargs):
        with patch.object(site, "_read", return_value=json.dumps(data)) as http, \
             patch.object(site, "_github", side_effect=AssertionError("unexpected GitHub call")):
            obj = site.check("1.0.8.9", kwargs.get("runner", "1.0.8.9"), "main", "")
            http.assert_called_once_with(site.SITE + "index.json")
        tx.atomic_write_json(self.cache, dict(obj, checked_at=tx.utc_now_iso()))
        return obj

    def test_site_authoritative_even_if_current_or_older(self):
        for version, expected in [("1.0.8.10", True), ("1.0.8.9", False), ("1.0.8.7", False)]:
            result = self.check(release(version))
            self.assertEqual(result["source"], "site")
            self.assertIs(result["update_available"], expected)
            if not expected:
                with self.assertRaises(PackageError):
                    site.reserve(self.cache, "1.0.8.9")

    def test_invalid_or_incompatible_release_never_enables_legacy_checkout(self):
        for changes in (dict(file="../other.sa02m"), dict(product="WB"), dict(model="other"),
                        dict(channel="testing"), dict(size=True), dict(size=2**30),
                        dict(sha256="z" * 64), dict(url="https://example.org/"), dict(schema=True)):
            self.assertEqual(self.check(dict(release(), **changes))["error"], "invalid_catalog")
        self.assertEqual(self.check(release(), runner="1.0.8.2")["error"], "incompatible_update")
        with patch.object(site, "_read", side_effect=ValueError("TLS failed")), \
             patch.object(site, "_github", side_effect=AssertionError):
            self.assertEqual(site.check("1.0.8.9", "1.0.8.9", "main", "")["error"], "invalid_catalog")

    def test_transport_then_github_and_both_unavailable(self):
        with patch.object(site, "_read", side_effect=ConnectionError) as http, \
             patch.object(site, "_github", return_value=("d" * 40, "1.0.8.10")) as github:
            obj = site.check("1.0.8.9", "1.0.8.9", "main", "")
            http.assert_called_once()
            self.assertEqual(obj["source"], "github")
            tx.atomic_write_json(self.cache, dict(obj, checked_at=tx.utc_now_iso()))
            self.assertEqual(site.reserve(self.cache, "1.0.8.9")["target_commit"], "d" * 40)
            github.side_effect = ConnectionError
            failed = site.check("1.0.8.9", "1.0.8.9", "main", "")
            self.assertIsNone(failed["update_available"])
            self.assertEqual(failed["error"], "network_or_git_failed")
            http.reset_mock()
            site.check("1.0.8.9", "1.0.8.9", "dev", "")
            http.assert_not_called()

    def test_controller_pins_displayed_version_and_reserves_once(self):
        old = self.check(release())["selection"]
        new = self.check(release("1.0.8.11"))["selection"]
        with self.assertRaises(PackageError) as exc:
            self.controller.execute(["online", old], io.BytesIO())
        self.assertEqual(exc.exception.code, "E_CHECK_STALE")
        self.assertIsNone(tx.load_transaction(self.root))
        first = self.controller.execute(["online", new], io.BytesIO())
        self.assertEqual(first, self.controller.execute(["online", new], io.BytesIO()))
        self.check(release("1.0.8.12"))
        txn = tx.load_transaction(self.root)
        self.assertEqual(txn["release"], release("1.0.8.11"))
        self.assertEqual(txn["source"], "file")
        self.assertEqual(txn["download_source"], "site")

    def test_stale_or_modified_check_rejected(self):
        good = self.check(release())
        for changes in (dict(checked_at="2000-01-01T00:00:00Z"), dict(target="other", source="other"),
                        dict(release=dict(release(), size=1)), dict(remote_commit="1" * 40)):
            tx.atomic_write_json(self.cache, {**good, "checked_at": tx.utc_now_iso(), **changes})
            with self.assertRaises(PackageError) as exc:
                site.reserve(self.cache, "1.0.8.9")
            self.assertEqual(exc.exception.code, "E_CHECK_STALE")

    def executable(self, name, body):
        f = self.root / name
        f.write_text("#!/bin/bash\nset -eu\n" + body + "\n")
        f.chmod(0o755)
        return str(f)

    @unittest.skipUnless(shutil.which("flock"), "Linux launcher needs util-linux")
    def test_real_launcher_rejects_bad_hash_without_git_or_runner(self):
        fixture = release()
        self.executable("curl", """while test "$1" != -o; do shift; done
if [[ "${!#}" == */index.json ]]; then cp "$FIXTURE" "$2"; else printf bad >"$2"; fi
printf 200""")
        self.executable("git", 'echo git >> "$UNEXPECTED"; exit 1')
        runner = self.executable("runner", '''if [ "$1" = capabilities ]; then
 echo '{"control_v1":true,"port_maintenance_v1":true}'
else echo apply >> "$UNEXPECTED"; fi''')
        self.executable("systemctl", "exit 0")
        (self.root / "release").write_text(json.dumps(fixture))
        env = dict(os.environ, SA02M_UPDATE_LIB_ROOT=str(LIB), SA02M_WEB_BUILD_STATEDIR=str(self.cache.parent),
                   SA02M_WEB_VERSION_FILE=str(self.version), SA02M_UPDATE_STATEDIR=str(self.root),
                   PATH=str(self.root) + ":" + os.environ["PATH"], SA02M_UPDATE_RUNNER=runner,
                   FIXTURE=str(self.root / "release"), UNEXPECTED=str(self.root / "unexpected"))
        subprocess.run(["bash", str(ROOT / "etc/sa02m-web-update-check.sh")],
                       env=env, check=True, timeout=10)
        result = self.controller.execute(["online", json.loads(self.cache.read_text())["selection"]], io.BytesIO())
        launcher = ROOT / "etc/sa02m-web-update-apply.sh"
        proc = subprocess.run(["bash", str(launcher)], env=env, capture_output=True, timeout=12)
        self.assertNotEqual(proc.returncode, 0)
        failed = tx.load_transaction(self.root)
        self.assertEqual((failed["id"], failed["stage"], failed["error_code"]),
                         (result["transaction_id"], "error", "E_HASH"), proc)
        self.assertFalse((self.root / "unexpected").exists())
        self.assertFalse((self.root / "incoming/package.sa02m").exists())

    def test_declared_version_file_is_required_after_restart(self):
        src = (ROOT / "etc/sa02m-update-runner.sh").read_text()
        fn = src.split("health_check() {", 1)[1].split("\n}", 1)[0]
        body = 'manifest_path(){ echo "$MANIFEST"; }\nlog(){ :; }\nhealth_check() {' + fn + '\n}\nhealth_check txn'
        path = self.root / "manifest.json"
        path.write_text(json.dumps(dict(version="1.0.8.9", services=dict(health=dict(version_file=str(self.version))))))
        def probe():
            return subprocess.run(["bash", "-c", body], env=dict(os.environ, MANIFEST=str(path)),
                                  capture_output=True, timeout=10).returncode
        self.assertEqual(probe(), 0)
        self.version.unlink()
        self.assertNotEqual(probe(), 0)
        self.version.write_text("1.0.8.8\n")
        self.assertNotEqual(probe(), 0)

    @unittest.skipUnless(shutil.which("flock"), "Linux launcher needs util-linux")
    def test_git_clone_must_match_checked_sha_and_version(self):
        self.executable("git", """case " $* " in
 *" clone "*) mkdir -p "${!#}/www/network_config"
              printf '%s\\n' "$CLONED_VERSION" > "${!#}/www/network_config/VERSION" ;;
 *" remote get-url "*) echo https://github.com/CYNTRON-git/SA-02m-web-build.git ;;
 *" rev-parse "*) echo "$CLONED_SHA" ;;
 *) exit 10 ;;
esac""")
        runner = self.executable("runner", '''if [ "$1" = capabilities ]; then
 echo '{"control_v1":true,"port_maintenance_v1":true}'
else echo apply >> "$UNEXPECTED"; fi''')
        self.executable("systemctl", "exit 0")
        with patch.object(site, "_read", side_effect=ConnectionError), \
             patch.object(site, "_github", return_value=("d" * 40, "1.0.8.10")):
            result = site.check("1.0.8.9", "1.0.8.9", "main", "")
        tx.atomic_write_json(self.cache, dict(result, checked_at=tx.utc_now_iso()))
        for sha, version in [("a" * 40, "1.0.8.10"), ("d" * 40, "1.0.8.11")]:
            accepted = self.controller.execute(["online", result["selection"]], io.BytesIO())
            env = dict(os.environ, SA02M_WEB_BUILD_STATEDIR=str(self.cache.parent),
                       SA02M_UPDATE_STATEDIR=str(self.root), SA02M_UPDATE_RUNNER=runner,
                       PATH=str(self.root) + ":" + os.environ["PATH"], CLONED_SHA=sha,
                       CLONED_VERSION=version, UNEXPECTED=str(self.root / "unexpected"))
            proc = subprocess.run(["bash", str(ROOT / "etc/sa02m-web-update-apply.sh")],
                                  capture_output=True, env=env, timeout=12)
            self.assertNotEqual(proc.returncode, 0)
            failed = tx.load_transaction(self.root)
            self.assertEqual((failed["id"], failed["stage"], failed["error_code"]),
                             (accepted["transaction_id"], "error", "E_CHECK_STALE"), proc)
            self.assertFalse((self.root / "unexpected").exists())
