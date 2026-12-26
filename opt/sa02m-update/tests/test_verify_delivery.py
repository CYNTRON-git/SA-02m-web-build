"""Check the contents of signed Home updates and synthetic FULL filesystems."""
from __future__ import annotations

import contextlib
import gzip
import hashlib
import importlib.util
import io
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys
import tarfile
import tempfile
import unittest
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "opt/sa02m-update")]
from lib import PackageError, fit, validate_package as vp  # noqa: E402
from tools.update import verify_delivery as delivery  # noqa: E402

spec = importlib.util.spec_from_file_location("delivery_packer", ROOT / "scripts/pack-offline-update.py")
pack = importlib.util.module_from_spec(spec)
spec.loader.exec_module(pack)

# Independent expectations catch a change to either the packer map or the verifier.
CLIENT = "opt/sa02m-alice/sa02m_alice/client/"
RULES = "opt/sa02m-rules/sa02m_rules/"
HOME = (
    *(CLIENT + name + ".py" for name in ("auto_provision", "converters", "device_registry", "main", "state_sender")),
    RULES + "engine.py", RULES + "logic_templates.py",
)
BRIDGES = (
    "opt/sa02m-modbus-mqtt/bridge_mr02m.py",
    "opt/sa02m-modbus-mqtt/bridge_dtv_ce.py",
)
EARLY_ETHERNET = {
    "usr/local/sbin/sa02m-eth-early.sh": "/usr/local/sbin/sa02m-eth-early.sh",
    "etc/systemd/sa02m-eth-early.service": "/etc/systemd/system/sa02m-eth-early.service",
}
PIN = "usr/local/sbin/sa02m-mplc-identity.py"
VERSION = "www/network_config/VERSION"
DESTINATIONS = {
    VERSION: "/var/www/network_config/VERSION",
    **EARLY_ETHERNET,
    **{src: "/" + src for src in (
        *HOME, *BRIDGES, PIN, "usr/local/sbin/sa02m-net-identity.py",
        "etc/systemd/system/sa02m-iface-canonical-retry.service",
        "opt/sa02m-update/lib/validate_package.py", "opt/sa02m-update/lib/config_archive_policy.py",
    )},
    "etc/sa02m-pre-start.sh": "/usr/local/sbin/sa02m-pre-start.sh",
    "etc/systemd/sa02m-iface-canonical.service": "/etc/systemd/system/sa02m-iface-canonical.service",
    "etc/sa02m-update-runner.sh": "/usr/local/libexec/sa02m-update-runner",
    "etc/fix-eth.sh": "/usr/local/bin/fix-eth.sh",
    "etc/sa02m-iface-conf-write.sh": "/usr/local/sbin/sa02m-iface-conf-write.sh",
    "etc/sa02m-restore-backup.sh": "/usr/local/sbin/sa02m-restore-backup.sh",
    "etc/sa02m-web-backup.sh": "/usr/local/sbin/sa02m-web-backup.sh",
    "etc/sa02m-factory-reset-runner.sh": "/usr/local/libexec/sa02m-factory-reset-runner",
}


@contextlib.contextmanager
def changed_byte(path, offset=-1):
    data = path.read_bytes()
    changed = bytearray(data)
    changed[offset] ^= 1
    path.write_bytes(changed)
    try:
        yield
    finally:
        path.write_bytes(data)


def make_full(root):
    for src, dst in DESTINATIONS.items():
        path = root / dst.lstrip("/")
        path.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / src, path)


class TestDeployment(unittest.TestCase):
    def setUp(self):
        entries = pack.build_deploy_list(sorted(DESTINATIONS), pack.load_deploy_map(), "1.0.8.3")
        self.manifest = dict(deploy=entries, delete=[], services=pack.build_services_block("1.0.8.3"))
        delivery._check_deploy(self.manifest)
        self.version = next(entry for entry in entries if entry["src"] == VERSION)

    def test_payload_version_alone_cannot_replace_deployment(self):
        self.manifest["deploy"].remove(self.version)
        with self.assertRaisesRegex(ValueError, "VERSION"):
            delivery._check_deploy(self.manifest)

    def test_version_requires_the_exact_destination_mode_and_owner(self):
        for field, wrong in (("dst", DESTINATIONS[VERSION] + ".old"), ("mode", "0755"), ("owner", "root:root")):
            with self.subTest(field=field), patch.dict(self.version, {field: wrong}):
                with self.assertRaisesRegex(ValueError, "VERSION"):
                    delivery._check_deploy(self.manifest)

    def test_version_cannot_be_removed_or_replaced_by_an_alias(self):
        alias = DESTINATIONS[VERSION].replace("/VERSION", "/./VERSION")
        self.manifest["delete"].append(alias)
        with self.assertRaisesRegex(ValueError, "VERSION"):
            delivery._check_deploy(self.manifest)
        self.manifest["delete"].clear()
        self.manifest["deploy"].append(dict(self.version, src="www/network_config/extra", dst=alias))
        with self.assertRaisesRegex(ValueError, "VERSION"):
            delivery._check_deploy(self.manifest)

    def test_health_must_read_the_deployed_version(self):
        self.manifest["services"]["health"]["version_file"] += ".old"
        with self.assertRaisesRegex(ValueError, "VERSION"):
            delivery._check_deploy(self.manifest)

    def test_converter_must_be_installed(self):
        entries = self.manifest["deploy"]
        entries.remove(next(item for item in entries if item["src"] == CLIENT + "converters.py"))
        with self.assertRaisesRegex(ValueError, "converters.py"):
            delivery._check_deploy(self.manifest)

    def test_early_ethernet_requires_both_deployments(self):
        entries = self.manifest["deploy"]
        for src, dst in EARLY_ETHERNET.items():
            with self.subTest(src=src), patch.dict(self.manifest, {
                    "deploy": [item for item in entries if item["src"] != src]}):
                with self.assertRaises(ValueError) as failure:
                    delivery._check_deploy(self.manifest)
                self.assertIn(dst, str(failure.exception))

    def test_early_ethernet_rejects_wrong_permissions_or_destination(self):
        for src, dst in EARLY_ETHERNET.items():
            entry = next(item for item in self.manifest["deploy"] if item["src"] == src)
            wrong_mode = "0644" if src.endswith(".sh") else "0755"
            for field, value in (("mode", wrong_mode), ("owner", "www-data:www-data"), ("dst", dst + ".old")):
                with self.subTest(src=src, field=field), patch.dict(entry, {field: value}):
                    with self.assertRaises(ValueError) as failure:
                        delivery._check_deploy(self.manifest)
                    self.assertIn(dst, str(failure.exception))

    def test_health_version_follows_the_runner_numeric_line_rule(self):
        version = "1.0.8.14"
        correct = b"# release\r\n1.0.8.14\r\n"
        for body in (correct, b" 1.0.8.14\n", b"1.0.8.13\n1.0.8.14\n", b"# no version\n"):
            with self.subTest(body=body), patch.object(delivery, "_read", return_value=body):
                read = lambda src, dst, size: body
                if body == correct:
                    self.assertCountEqual(delivery._compare(ROOT, read, version), DESTINATIONS.values())
                else:
                    with self.assertRaisesRegex(ValueError, "VERSION"):
                        delivery._compare(ROOT, read, version)


class TestFitDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.keys = self.base / "trust"
        self.keys.mkdir()
        self.private = self.base / "fixture.key"
        self.new_key()
        self.image = self.base / "update.fit"
        self.overlay = self.base / "overlay"
        self.files = sorted(DESTINATIONS)
        patterns = pack.load_allowlist_patterns()
        for src in self.files:
            self.assertTrue(any(pack.path_matches(src, p) for p in patterns), src)
        self.assertEqual(pack.overlay_workdir_files(self.files, self.overlay), len(self.files))

    def new_key(self):
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.private], check=True)
        subprocess.run(["openssl", "pkey", "-in", self.private, "-pubout",
                        "-out", self.keys / "fixture.pem"], check=True)

    def prepare(self, *, omit=None, version="1.0.8.14"):
        if version != "1.0.8.14":
            (self.overlay / VERSION).write_text(version + "\n", encoding="ascii")
        files = [src for src in pack.iter_overlay_files(self.overlay) if src != omit]
        self.payload, size = pack.make_payload_tar_gz(self.overlay, files)
        deploy = pack.build_deploy_list(self.files, pack.load_deploy_map(), "1.0.8.3", overlay=self.overlay)
        self.manifest = pack.build_manifest(
            version=version, commit="a" * 40, key_id="fixture", min_updater="1.0.8.3",
            payload_gz=self.payload, uncompressed_size=size, deploy=deploy)
        if version == "1.0.8.14":
            self.manifest["migrations"] = [vp.mac_pin_descriptor(self.manifest, self.overlay)]

    def seal(self):
        package = self.base / "update.sa02m"
        signature = pack.sign_manifest(self.manifest, self.private, "openssl")
        pack.write_outer_package(package, manifest=self.manifest, sig_b64=signature, payload_gz=self.payload)
        self.image.unlink(missing_ok=True)
        info = fit.build_fit(package, self.image, trusted_keys_dir=self.keys)
        self.assertTrue(info["signature_ok"])

    def verify(self):
        return delivery.verify_fit(self.image, ROOT, trusted_keys_dir=self.keys)

    def test_signed_fit_and_offline_root_must_both_match(self):
        self.prepare()
        self.seal()
        root = self.base / "full"
        make_full(root)
        args = ["--fit", str(self.image), "--full-root", str(root), "--source-root", str(self.overlay)]
        with patch.object(delivery, "TRUSTED_KEYS", self.keys), contextlib.redirect_stdout(io.StringIO()) as out:
            self.assertEqual(delivery.main(args), 0)
            result = json.loads(out.getvalue())
            self.assertEqual(set(result), {"fit", "full_root"})
            for paths in result.values():
                self.assertCountEqual(paths, DESTINATIONS.values())
            for changed in (root, self.overlay):
                with self.subTest(changed=changed.name), changed_byte(changed / HOME[0]), \
                        contextlib.redirect_stdout(io.StringIO()) as partial, \
                        contextlib.redirect_stderr(io.StringIO()) as err, self.assertRaises(SystemExit) as failure:
                    delivery.main(args)
                self.assertEqual(failure.exception.code, 1)
                self.assertIn(HOME[0], err.getvalue())
                self.assertEqual(partial.getvalue(), "")

    def test_signed_same_size_change_to_each_payload_file(self):
        for src in DESTINATIONS:
            # Mutate a comment in VERSION so the FIT version check still passes.
            with self.subTest(src=src), changed_byte(self.overlay / src, 1 if src == VERSION else -1):
                self.prepare()
                self.seal()
                with self.assertRaises(ValueError) as failure:
                    self.verify()
                self.assertIn(src, str(failure.exception))

    def test_signed_payload_version_does_not_cover_missing_deploy(self):
        self.prepare()
        entries = self.manifest["deploy"]
        entries.remove(next(item for item in entries if item["src"] == VERSION))
        self.seal()
        with self.assertRaisesRegex(ValueError, "VERSION"):
            self.verify()

    def test_signed_manifest_cannot_stand_in_for_missing_bytes(self):
        for src in (*HOME, *BRIDGES, *EARLY_ETHERNET, PIN):
            with self.subTest(src=src):
                self.prepare(omit=src)
                self.seal()
                with self.assertRaises(ValueError) as failure:
                    self.verify()
                self.assertIn(src, str(failure.exception))

    def test_signed_payload_requires_exact_filename_case(self):
        source = self.overlay / CLIENT / "main.py"
        source.rename(source.with_name("MAIN.py"))
        self.assertNotIn(CLIENT + "main.py", pack.iter_overlay_files(self.overlay))
        self.prepare()
        self.seal()
        with self.assertRaisesRegex(ValueError, "main.py"):
            self.verify()

    def append_member(self, name, data):
        raw = io.BytesIO(gzip.decompress(self.payload))
        with tarfile.open(fileobj=raw, mode="a:") as archive:
            member = tarfile.TarInfo(name)
            member.size = len(data)
            archive.addfile(member, io.BytesIO(data))
        self.payload = gzip.compress(raw.getvalue(), mtime=0)
        self.manifest["payload"].update(size=len(self.payload), sha256=hashlib.sha256(self.payload).hexdigest())

    def test_signed_payload_alias_cannot_mask_a_stale_file(self):
        # The target runs Linux. A case-insensitive host extraction can merge
        # these two different tar members and leave only the second one's bytes.
        src = self.overlay / CLIENT / "main.py"
        with changed_byte(src):
            self.prepare()
        self.append_member(CLIENT + "MAIN.py", src.read_bytes())
        self.seal()
        with self.assertRaisesRegex(ValueError, "main.py"):
            self.verify()

    def test_signed_payload_cannot_overwrite_a_live_file_via_a_dot_component(self):
        self.prepare()
        self.append_member(CLIENT + "./main.py", b"stale")
        self.seal()
        with self.assertRaisesRegex(ValueError, "main.py"):
            self.verify()

    def test_signed_deploy_must_have_one_exact_live_target(self):
        src = RULES + "engine.py"
        dst = DESTINATIONS[src]
        alias = dst.replace("/engine.py", "/./engine.py")
        for case in ("absent", "redirected", "duplicate", "owner", "mode", "deleted", "deleted parent"):
            with self.subTest(case=case):
                self.prepare()
                deploy = self.manifest["deploy"]
                item = next(item for item in deploy if item["src"] == src)
                if case == "absent":
                    deploy.remove(item)
                elif case == "redirected":
                    item["dst"] += ".old"
                elif case == "duplicate":
                    deploy.append(dict(item, src=VERSION, dst=alias))
                elif case == "owner":
                    item["owner"] = "www-data:www-data"
                elif case == "mode":
                    item["mode"] = "0755"
                else:
                    self.manifest["delete"] = [alias if case == "deleted" else dst.rsplit("/", 1)[0]]
                self.seal()
                with self.assertRaises(ValueError) as failure:
                    self.verify()
                self.assertIn("/" + RULES if case == "deleted parent" else dst, str(failure.exception))

    def test_signed_mac_migration_must_match_the_deployed_script(self):
        for case in ("missing", "wrong digest", "premature stop"):
            with self.subTest(case=case):
                self.prepare()
                if case == "missing":
                    self.manifest["migrations"].clear()
                elif case == "wrong digest":
                    self.manifest["migrations"][0]["sha256"] = "0" * 64
                else:
                    self.manifest["services"]["stop_before_apply"].append("mplc4.service")
                self.seal()
                if case == "premature stop":
                    with self.assertRaisesRegex(PackageError, "E_MANIFEST.*MPLC"):
                        self.verify()
                else:
                    with self.assertRaisesRegex(ValueError, "migration"):
                        self.verify()

    def test_later_fit_still_checks_the_bytes_without_repeating_the_migration(self):
        self.prepare(version="1.0.8.15")
        reference = self.base / "later-reference"
        shutil.copytree(self.overlay, reference)
        self.seal()
        self.assertCountEqual(delivery.verify_fit(self.image, reference, trusted_keys_dir=self.keys),
                              DESTINATIONS.values())
        with changed_byte(self.overlay / PIN):
            self.prepare(version="1.0.8.15")
            self.seal()
            with self.assertRaisesRegex(ValueError, "sa02m-mplc-identity"):
                delivery.verify_fit(self.image, reference, trusted_keys_dir=self.keys)

    def test_matching_bytes_do_not_compensate_for_an_invalid_signature(self):
        self.prepare()
        self.seal()
        self.new_key()
        with self.assertRaisesRegex(PackageError, "E_SIG"):
            self.verify()


class TestFullDelivery(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.root = self.base / "full"
        make_full(self.root)

    @contextlib.contextmanager
    def missing_file(self, src):
        path = self.root / DESTINATIONS[src].lstrip("/")
        backup = path.rename(self.base / path.name)
        try:
            yield
        finally:
            backup.rename(path)

    def test_full_rejects_a_missing_bridge_module(self):
        for src in BRIDGES:
            with self.subTest(src=src), self.missing_file(src):
                with self.assertRaises(ValueError) as failure:
                    delivery.verify_full_root(self.root)
                self.assertIn(DESTINATIONS[src], str(failure.exception))

    def test_full_requires_live_version_and_converter(self):
        for src in (VERSION, CLIENT + "converters.py"):
            with self.subTest(src=src), self.missing_file(src):
                with self.assertRaises(ValueError) as failure:
                    delivery.verify_full_root(self.root)
                self.assertIn(DESTINATIONS[src], str(failure.exception))

    def test_full_requires_both_early_ethernet_files(self):
        for src, dst in EARLY_ETHERNET.items():
            with self.subTest(src=src), self.missing_file(src):
                with self.assertRaises(ValueError) as failure:
                    delivery.verify_full_root(self.root)
                self.assertIn(dst, str(failure.exception))

    def test_full_compares_each_installed_file(self):
        self.assertCountEqual(delivery.verify_full_root(self.root), DESTINATIONS.values())
        for dst in DESTINATIONS.values():
            with self.subTest(dst=dst), changed_byte(self.root / dst.lstrip("/")):
                with self.assertRaises(ValueError) as failure:
                    delivery.verify_full_root(self.root)
                self.assertIn(dst, str(failure.exception))

    def test_full_rejects_a_source_copy_in_place_of_the_live_path(self):
        src = "etc/sa02m-update-runner.sh"
        (self.root / DESTINATIONS[src].lstrip("/")).rename(self.root / src)
        with self.assertRaisesRegex(ValueError, "sa02m-update-runner"):
            delivery.verify_full_root(self.root)

    def test_full_requires_exact_filename_case(self):
        source = self.root / CLIENT / "main.py"
        source.rename(source.with_name("MAIN.py"))
        self.assertNotIn("main.py", [item.name for item in source.parent.iterdir()])
        with self.assertRaisesRegex(ValueError, "main.py"):
            delivery.verify_full_root(self.root)

    def test_full_rejects_links_even_if_the_bytes_match(self):
        target = self.root / HOME[0]
        target.unlink()
        target.symlink_to(ROOT / HOME[0])
        with self.assertRaisesRegex(ValueError, "auto_provision"):
            delivery.verify_full_root(self.root)
        folder = target.parent
        folder.rename(self.base / "moved")
        folder.symlink_to(ROOT / CLIENT, target_is_directory=True)
        with self.assertRaisesRegex(ValueError, "auto_provision"):
            delivery.verify_full_root(self.root)

    def make_image(self):
        if not (shutil.which("debugfs") and shutil.which("mke2fs")):
            self.skipTest("requires e2fsprogs")
        fs = self.base / "root.ext4"
        image = self.base / "full.img"
        subprocess.run(["mke2fs", "-q", "-t", "ext4", "-F", "-d", self.root, fs, "4M"],
                       check=True, capture_output=True, timeout=20)
        header = bytearray(1024)
        header[510:512] = b"\x55\xaa"
        struct.pack_into("<4xB3xII", header, 446, 12, 1, 1)
        struct.pack_into("<4xB3xII", header, 462, 131, 2, fs.stat().st_size // 512)
        image.write_bytes(header + fs.read_bytes())
        return image

    def test_full_raw_rejects_a_missing_inode_even_when_debugfs_exits_zero(self):
        for src in (HOME[0], *BRIDGES, *EARLY_ETHERNET):
            with self.subTest(src=src), self.missing_file(src):
                image = self.make_image()
                with self.assertRaises(ValueError) as failure:
                    delivery.verify_full_image(image)
                self.assertIn(DESTINATIONS[src], str(failure.exception))

    def test_full_raw_reads_ext4_at_the_mbr_offset_without_modifying_the_image(self):
        image = self.make_image()
        data = image.read_bytes()
        self.assertCountEqual(delivery.verify_full_image(image), DESTINATIONS.values())
        self.assertEqual(image.read_bytes(), data)
        reference = self.base / "reference"
        pack.overlay_workdir_files(list(DESTINATIONS), reference)
        for src in (PIN, *BRIDGES):
            with self.subTest(src=src), changed_byte(reference / src):
                with self.assertRaises(ValueError) as failure:
                    delivery.verify_full_image(image, reference)
                self.assertIn(src, str(failure.exception))
        for field, value in ((510, 0), (470, 1), (474, 1), (474, len(data) // 512)):
            with self.subTest(field=field, value=value):
                raw = bytearray(data)
                struct.pack_into("<I", raw, field, value)
                image.write_bytes(raw)
                with self.assertRaises(ValueError):
                    delivery.verify_full_image(image)


if __name__ == "__main__":
    unittest.main()
