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
    *(CLIENT + name + ".py" for name in ("auto_provision", "device_registry", "main", "state_sender")),
    RULES + "engine.py", RULES + "logic_templates.py",
)
BRIDGES = (
    "opt/sa02m-modbus-mqtt/bridge_mr02m.py",
    "opt/sa02m-modbus-mqtt/bridge_dtv_ce.py",
)
PIN = "usr/local/sbin/sa02m-mplc-identity.py"
DESTINATIONS = {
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
VERSION = "www/network_config/VERSION"


@contextlib.contextmanager
def changed_byte(path):
    data = path.read_bytes()
    path.write_bytes(data[:-1] + bytes([data[-1] ^ 1]))
    try:
        yield
    finally:
        path.write_bytes(data)


def make_full(root):
    for src, dst in DESTINATIONS.items():
        path = root / dst.lstrip("/")
        path.parent.mkdir(exist_ok=True, parents=True)
        shutil.copyfile(ROOT / src, path)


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
        self.files = sorted([*DESTINATIONS, VERSION])
        patterns = pack.load_allowlist_patterns()
        for src in self.files:
            self.assertTrue(any(pack.path_matches(src, p) for p in patterns), src)
        self.assertEqual(pack.overlay_workdir_files(self.files, self.overlay), len(self.files))

    def new_key(self):
        subprocess.run(["openssl", "genpkey", "-algorithm", "ED25519", "-out", self.private], check=True)
        subprocess.run(["openssl", "pkey", "-in", self.private, "-pubout",
                        "-out", self.keys / "fixture.pem"], check=True)

    def prepare(self, *, omit=None, version="1.0.8.14"):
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
            with self.subTest(src=src), changed_byte(self.overlay / src):
                self.prepare()
                self.seal()
                with self.assertRaises(ValueError) as failure:
                    self.verify()
                self.assertIn(src, str(failure.exception))

    def test_signed_manifest_cannot_stand_in_for_missing_bytes(self):
        for src in (*HOME, *BRIDGES, PIN):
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
        self.seal()
        self.assertCountEqual(self.verify(), DESTINATIONS.values())
        with changed_byte(self.overlay / PIN):
            self.prepare(version="1.0.8.15")
            self.seal()
            with self.assertRaisesRegex(ValueError, "sa02m-mplc-identity"):
                self.verify()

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
        for src in (HOME[0], *BRIDGES):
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
