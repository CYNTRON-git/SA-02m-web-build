#!/usr/bin/env python3
"""Check RTC delivery, not RTC hardware (bash, git, openssl and systemd tools).

Run: python3 scripts/dev/test-rtc-delivery.py -v
RED: SA02M_RTC_DELIVERY_TREE=path/to/pre-delivery python3 scripts/dev/test-rtc-delivery.py -v
The test only builds isolated package/manifests and a temporary image root.
It does not run the general installer, the actual updater entrypoint, or PID 1.
"""
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(os.environ.get("SA02M_RTC_DELIVERY_TREE", Path(__file__).resolve().parents[2])).resolve()
RTC = "etc/sa02m-rtc-sync.sh"
EXEC = "/usr/local/sbin/sa02m-rtc-sync.sh"
LIB = "www/network_config/cgi-bin/lib_rtc.sh"
PRE = "etc/systemd/sa02m-pre-start.service"
SERVICE = "etc/systemd/sa02m-rtc-sync.service"
TIMER = "etc/systemd/sa02m-rtc-sync.timer"
VERSION = "www/network_config/VERSION"
RUNNER = "etc/sa02m-update-runner.sh"
ITEMS = {
    RTC: (EXEC, "0755", "root:root"),
    PRE: ("/etc/systemd/system/sa02m-pre-start.service", "0644", "root:root"),
    SERVICE: ("/etc/systemd/system/sa02m-rtc-sync.service", "0644", "root:root"),
    TIMER: ("/etc/systemd/system/sa02m-rtc-sync.timer", "0644", "root:root"),
}
ENV = {key: value for key, value in os.environ.items()
       if key not in {"BASH_ENV", "ENV", "GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE"}}


def run(args, *, where=ROOT, env=None):
    command = subprocess.run(args, cwd=where, env=env or ENV,
                             check=False, text=True, capture_output=True, timeout=30)
    if command.returncode:
        raise AssertionError(f"{args[0]} rc={command.returncode}: {command.stdout}\n{command.stderr}")
    return command.stdout


def packer():
    spec = importlib.util.spec_from_file_location("rtc_delivery_packer", ROOT / "scripts/pack-offline-update.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def section(text, start, end):
    return text[text.index(start):text.index(end, text.index(start))]


def function(text, name):
    match = re.search(rf"(?ms)^{re.escape(name)}\(\) \{{\n.*?^\}}\n", text)
    if not match:
        raise AssertionError(f"missing shipped shell function: {name}")
    return match.group(0)


def installer_block(text, script):
    match = re.search(rf'(?ms)^if \[ -f "\$ETC_REPO/{re.escape(script)}" \]; then\n.*?^fi\n', text)
    if not match:
        raise AssertionError(f"missing installation block: {script}")
    return match.group(0)


class RtcDeliveryTest(unittest.TestCase):
    def setUp(self):
        storage = tempfile.TemporaryDirectory(prefix="rtc-delivery-")
        self.addCleanup(storage.cleanup)
        self.scratch = Path(storage.name)
        self.incoming = self.scratch / "incoming"
        for name in (*ITEMS, LIB, VERSION):
            dst = self.incoming / name
            dst.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(ROOT / name, dst)

    def verify_items(self, manifest):
        for src, (dst, mode, owner) in ITEMS.items():
            selected = [item for item in manifest["deploy"] if item["src"] == src]
            self.assertEqual(selected, [{"src": src, "dst": dst, "mode": mode, "owner": owner}],
                             f"RTC delivery gap for {src}")
        self.assertNotIn(EXEC.removesuffix(".sh"), {item["dst"] for item in manifest["deploy"]})
        keep_disabled = {
            "sa02m-rtc-sync.timer", "sa02m-rtc-sync.service", "sa02m-rtc-sync",
            "sa02m-pre-start.service", "sa02m-pre-start",
        }
        services = manifest["services"]
        self.assertIs(services["daemon_reload"], True)
        for key in ("enable", "restart", "restart_if_active", "restart_if_changed", "stop_before_apply"):
            self.assertFalse(keep_disabled.intersection(services.get(key, ())), key)

    def test_signed_offline_keeps_helper_timer_and_units(self):
        package = packer()
        run(["git", "init", "-q"], where=self.incoming)
        run(["git", "add", "--", "."], where=self.incoming)
        package.ROOT = self.incoming
        allowed = package.list_allowlisted_files(package.load_allowlist_patterns())
        deploy = package.build_deploy_list(allowed, package.load_deploy_map(), "1.0.8.3",
                                           overlay=self.incoming)
        payload, size = package.make_payload_tar_gz(self.incoming, allowed)
        manifest = package.build_manifest(
            version="1.0.8.4", commit="1" * 40, key_id="rtc-delivery-fixture", payload_gz=payload,
            uncompressed_size=size, deploy=deploy, min_updater="1.0.8.3",
        )
        key = self.scratch / "test-private.pem"
        keys = self.scratch / "test-trusted"
        keys.mkdir()
        run(["openssl", "genpkey", "-algorithm", "Ed25519", "-out", str(key)])
        run(["openssl", "pkey", "-in", str(key), "-pubout",
             "-out", str(keys / "rtc-delivery-fixture.pem")])
        artifact = self.scratch / "fixture.sa02m"
        package.write_outer_package(artifact, manifest=manifest,
                                    sig_b64=package.sign_manifest(manifest, key, "openssl"),
                                    payload_gz=payload)
        staging = self.scratch / "verified-stage"
        validator = r'''
import json, sys
from pathlib import Path
sys.path.insert(0, sys.argv[1])
from lib import PackageError
from lib.validate_package import validate_package
# Exact published source has VERSION 1.0.8.4. Verify the existing release
# admission separately rather than weakening it in this isolated test.
try:
    validate_package(Path(sys.argv[2]), trusted_keys_dir=Path(sys.argv[3]),
                     installed_version="1.0.8.4", runner_version="1.0.8.4", check_compat=True)
except PackageError as error:
    if error.code != "E_COMPAT" or "must be > installed" not in str(error):
        raise
else:
    raise AssertionError("an equal-version OTA must not pass")
result = validate_package(Path(sys.argv[2]), trusted_keys_dir=Path(sys.argv[3]),
                          installed_version="1.0.8.3", runner_version="1.0.8.3",
                          check_compat=True, extract_to=Path(sys.argv[4]))
print(json.dumps({"signature_ok": result["signature_ok"], "manifest": result["manifest"]}))
'''
        result = json.loads(run([sys.executable, "-I", "-B", "-c", validator, str(ROOT / "opt/sa02m-update"),
                                 str(artifact), str(keys), str(staging)]))
        self.assertIs(result["signature_ok"], True)
        self.verify_items(result["manifest"])
        for src in (*ITEMS, LIB):
            self.assertEqual((staging / "overlay" / src).read_bytes(), (ROOT / src).read_bytes(), src)

    def test_actual_online_generator_keeps_full_helper_path(self):
        reader = (ROOT / RUNNER).read_text(encoding="utf-8")
        producer = section(reader, "\nprepare_github_overlay() {", "\n# --- validate + extract")
        prefix = r'''
set -euo pipefail
txn_get() {
    case "$1" in
        overlay_path) printf '%s' "$FIXTURE_CHECKOUT" ;;
        target_version|previous_version) printf '1.0.8.4' ;;
        target_commit) printf '%040d' 1 ;;
        *) return 2 ;;
    esac
}
log() { :; }
die() { printf '%s\n' "$*" >&2; exit 1; }
'''
        state = self.scratch / "ota"
        run(["bash", "-c", prefix + producer + "\nprepare_github_overlay rtc-fixture\n"],
            env={**ENV, "FIXTURE_CHECKOUT": str(self.incoming), "STATEDIR": str(state),
                 "SA02M_NGINX_SITE": str(self.scratch / "disabled-nginx-site")})
        staged = state / "staging/rtc-fixture"
        result = json.loads((staged / "meta/manifest.json").read_bytes())
        self.verify_items(result)
        for src in (*ITEMS, LIB):
            self.assertEqual((staged / "overlay" / src).read_bytes(), (ROOT / src).read_bytes(), src)

    def test_clean_image_runs_real_rtc_install_blocks_and_creates_enable_links(self):
        installer = (ROOT / "scripts/01-system.sh").read_text(encoding="utf-8")
        entry = (ROOT / "install.sh").read_text(encoding="utf-8")
        self.assertRegex(entry, r"(?m)^sa02m_run_module 01-system\.sh$")
        script = "\n".join(installer_block(installer, file) for file in ("sa02m-pre-start.sh", "sa02m-rtc-sync.sh"))
        target = self.scratch / "image-root"
        for name in ("usr/local/sbin", "etc/systemd/system"):
            (target / name).mkdir(parents=True)
        allowed = (
            rf"(?<!\S)(?:{re.escape(EXEC)}|/usr/local/sbin/sa02m-pre-start\.sh|"
            r"/usr/local/lib(?:/sa02m-lib-rtc\.sh)?|"
            r"/etc/systemd/system/sa02m-(?:pre-start\.service|rtc-sync\.(?:service|timer)))(?!\S)"
        )
        rendered, replacements = re.subn(allowed, lambda match: str(target) + match[0], script)
        self.assertEqual(replacements, 7)
        self.assertEqual(rendered.replace(str(target), ""), script)
        library = (ROOT / "scripts/lib.sh").read_text(encoding="utf-8")
        real_functions = "\n".join(function(library, fn) for fn in (
            "sa02m_atomic_install", "sa02m_svc_apply", "_sa02m_svc_apply_infra",
            "_sa02m_unit_name", "sa02m_systemctl",
        ))
        prefix = r'''
set -euo pipefail
log() { :; }
systemctl() {
    # Never use the host manager. daemon-reload is not needed for --root enable.
    if [[ "$*" == daemon-reload || "$*" == "--root=$SA02M_ROOTFS_ROOT daemon-reload" ]]; then
        return 0
    fi
    if [[ "$*" == "--root=$SA02M_ROOTFS_ROOT enable sa02m-rtc-sync.timer" ||
          "$*" == "--root=$SA02M_ROOTFS_ROOT enable sa02m-pre-start.service" ]]; then
        command systemctl "$@"
        return $?
    fi
    printf 'unexpected systemctl call: %s\n' "$*" >&2
    return 99
}
'''
        run(["bash", "-c", prefix + real_functions + "\n" + rendered],
            env={**ENV, "ETC_REPO": str(ROOT / "etc"), "SCRIPT_DIR": str(ROOT / "scripts"),
                 "LOG_FILE": str(target / "test-installer.log"),
                 "SA02M_ROOTFS_BUILD": "1", "SA02M_ROOTFS_ROOT": str(target)})
        for src, (dst, mode, _) in {**ITEMS, LIB: ("/usr/local/lib/sa02m-lib-rtc.sh", "0755", "root:root")}.items():
            written = target / dst.lstrip("/")
            self.assertEqual(written.read_bytes(), (ROOT / src).read_bytes())
            self.assertEqual(stat.S_IMODE(written.stat().st_mode), int(mode, 8))
        for caller, directive in ((PRE, "ExecStop"), (SERVICE, "ExecStart")):
            path = target / ITEMS[caller][0].lstrip("/")
            self.assertRegex(path.read_text(encoding="utf-8"), rf"(?m)^{directive}={re.escape(EXEC)}$")
        for link in ("timers.target.wants/sa02m-rtc-sync.timer",
                     "sysinit.target.wants/sa02m-pre-start.service"):
            found = target / "etc/systemd/system" / link
            self.assertTrue(found.is_symlink(), found)
            self.assertEqual(os.path.basename(os.readlink(found)), found.name)


if __name__ == "__main__":
    unittest.main()
