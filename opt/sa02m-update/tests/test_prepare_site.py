"""Exercise the release-machine exporter and its actual device consumer."""
from __future__ import annotations

import base64
import hashlib
import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
from tools.update import prepare_site as export  # noqa: E402
from lib import PackageError, site, transaction  # noqa: E402
from lib.fit import build_fit  # noqa: E402
from lib.validate_package import signature_message  # noqa: E402

spec = importlib.util.spec_from_file_location("packer", ROOT / "scripts/pack-offline-update.py")
packer = importlib.util.module_from_spec(spec)
spec.loader.exec_module(packer)


class TestSiteBundle(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.package = self.root / "input.sa02m"
        self.public = self.root / "public"
        self.keys = self.root / "keys"
        self.keys.mkdir()
        self.key = Ed25519PrivateKey.generate()
        (self.keys / "fixture.pem").write_bytes(self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))

    def build(self, version="1.0.8.8", *, inner="1.0.8.8", key_id="fixture"):
        src = "www/network_config/VERSION"
        path = self.root / src
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(inner + "\n", encoding="utf-8")
        payload, size = packer.make_payload_tar_gz(self.root, [src])
        manifest = packer.build_manifest(
            version=version, commit="a" * 40, key_id=key_id, min_updater="1.0.8.3",
            payload_gz=payload, uncompressed_size=size,
            deploy=[dict(src=src, dst="/var/" + src, mode="0644", owner="www-data:www-data")])
        signature = base64.b64encode(self.key.sign(signature_message(manifest)))
        packer.write_outer_package(self.package, manifest=manifest, sig_b64=signature, payload_gz=payload)

    def prepare(self):
        with patch.object(export, "TRUSTED_KEYS", self.keys):
            return export.prepare_site(self.package, self.public)

    def test_release_and_download(self):
        self.build()
        data = self.package.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        name = "SA-02m-update-1.0.8.8.sa02m"
        release = self.prepare()
        self.assertEqual(release, {
            "schema": 1, "channel": "stable", "product": "SA-02m", "model": "A40i",
            "arch": "armv7l", "version": "1.0.8.8", "min_version": packer.MIN_VERSION,
            "min_updater": "1.0.8.3", "repo_commit": "a" * 40, "file": name,
            "sha256": digest, "size": len(data),
        })
        self.assertEqual({p.name for p in self.public.iterdir()},
                         {name, name + ".sha256", "index.json", "index.html"})
        self.assertEqual((self.public / name).read_bytes(), data)
        self.assertEqual((self.public / (name + ".sha256")).read_bytes(),
                         f"{digest}  {name}\n".encode("ascii"))
        self.assertEqual(json.loads((self.public / "index.json").read_bytes()), release)
        page = (self.public / "index.html").read_text(encoding="utf-8")
        for text in [digest, f'href="{name}"', f'href="{name}.sha256"', "1.0.8.3", 'id="can"']:
            self.assertIn(text, page)

        def fetch(url, dest, limit, seconds):
            self.assertTrue(url.startswith(site.SITE))
            blob = (self.public / url[len(site.SITE):]).read_bytes()
            self.assertLessEqual(len(blob), limit)
            dest.write_bytes(blob)

        installed = self.root / "VERSION"
        installed.write_bytes(b"1.0.8.7\n")
        with patch.object(site, "_fetch", side_effect=fetch), patch.object(
                site, "_github", side_effect=AssertionError("unexpected GitHub call")):
            site.write_check(self.root, self.root, "1.0.8.7", "main", "")
            txn = site.reserve(self.root / "check.json", "1.0.8.7")
            transaction.save_transaction(txn, self.root)
            site.download(self.root, installed, trusted_keys_dir=self.keys)
            self.assertEqual((self.root / "incoming/package.sa02m").read_bytes(), data)

    def test_fit_delivery_uses_the_outer_file_and_preserves_the_inner_package(self):
        self.build()
        signed = self.package.read_bytes()
        image = self.root / "input.fit"
        build_fit(self.package, image, trusted_keys_dir=self.keys)
        self.package = image
        data = image.read_bytes()
        digest = hashlib.sha256(data).hexdigest()
        name = "SA-02m-update-1.0.8.8.fit"
        release = self.prepare()
        self.assertEqual(release["file"], name)
        self.assertEqual(release["size"], len(data))
        self.assertEqual(release["sha256"], digest)
        self.assertEqual(release["repo_commit"], "a" * 40)
        self.assertEqual(release["min_updater"], "1.0.8.3")
        self.assertEqual({p.name for p in self.public.iterdir()},
                         {name, name + ".sha256", "index.json", "index.html"})
        self.assertEqual((self.public / name).read_bytes(), data)
        self.assertEqual((self.public / (name + ".sha256")).read_bytes(),
                         f"{digest}  {name}\n".encode("ascii"))
        self.assertEqual(json.loads((self.public / "index.json").read_bytes()), release)
        page = (self.public / "index.html").read_text(encoding="utf-8")
        for text in [digest, f'href="{name}"', f'href="{name}.sha256"', "Скачать пакет .fit",
                     "поддержкой FIT", "Wiren Board", "Linux"]:
            self.assertIn(text, page)
        self.assertNotIn("Скачать пакет .sa02m", page)

        installed = self.root / "VERSION"
        installed.write_text("1.0.8.7\n")
        with patch.object(site, "_fetch", side_effect=lambda url, dest, *_:
                          dest.write_bytes((self.public / url[len(site.SITE):]).read_bytes())), \
             patch.object(site, "_github", side_effect=AssertionError("unexpected GitHub call")):
            site.write_check(self.root, self.root, "1.0.8.7", "main", "")
            transaction.save_transaction(site.reserve(self.root / "check.json", "1.0.8.7"), self.root)
            site.download(self.root, installed, trusted_keys_dir=self.keys)
        self.assertEqual((self.root / "incoming/package.sa02m").read_bytes(), signed)

    def test_fit_export_refuses_changed_header_and_renamed_package(self):
        self.build()
        image = self.root / "input.fit"
        build_fit(self.package, image, trusted_keys_dir=self.keys)
        corrupt = bytearray(image.read_bytes())
        corrupt[100] ^= 1
        original = self.package.read_bytes()
        self.package = image
        for content in (corrupt, original):
            with self.subTest(size=len(content)):
                image.write_bytes(content)
                with self.assertRaises(PackageError):
                    self.prepare()
                self.assertFalse(self.public.exists())

    def test_fit_export_verifies_the_embedded_signature(self):
        self.build()
        image = self.root / "input.fit"
        build_fit(self.package, image, trusted_keys_dir=self.keys)
        with self.assertRaisesRegex(PackageError, "E_SIG"):
            export.prepare_site(image, self.public)
        self.assertFalse(self.public.exists())

    def test_site_digest_matches_but_signer_is_not_trusted(self):
        self.build()
        self.prepare()
        installed = self.root / "VERSION"
        installed.write_text("1.0.8.7\n")
        with patch.object(site, "_fetch", side_effect=lambda url, dest, *_:
                          dest.write_bytes((self.public / url[len(site.SITE):]).read_bytes())), \
             patch.object(site, "_github", side_effect=AssertionError("unexpected GitHub call")):
            site.write_check(self.root, self.root, "1.0.8.7", "main", "")
            transaction.save_transaction(site.reserve(self.root / "check.json", "1.0.8.7"), self.root)
            with self.assertRaisesRegex(PackageError, "E_SIG"):
                site.download(self.root, installed, trusted_keys_dir=export.TRUSTED_KEYS)
        self.assertFalse((self.root / "incoming/package.sa02m").exists())

    def test_cli_rejects_fixture_signature(self):
        self.build()
        result = subprocess.run([sys.executable, "-B", export.__file__, str(self.package),
                                 "--out-dir", str(self.public)], capture_output=True, text=True)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("E_SIG", result.stderr)
        self.assertFalse(self.public.exists())

    def test_reject_unmatched_signature_id(self):
        self.build(key_id="another")
        with self.assertRaisesRegex(ValueError, "key ID"):
            self.prepare()
        self.assertFalse(self.public.exists())

    def test_reject_version_mismatch(self):
        self.build(inner="1.0.8.6")
        with self.assertRaisesRegex(PackageError, "E_COMPAT"):
            self.prepare()
        self.assertFalse(self.public.exists())

    def test_reject_unusable_release(self):
        self.build(version="1.0.8.1", inner="1.0.8.1")
        with self.assertRaises(ValueError):
            self.prepare()
        self.assertFalse(self.public.exists())

    def test_reject_oversize_before_validation(self):
        with self.package.open("wb") as file:
            file.truncate((128 << 20) + 1)
        with self.assertRaisesRegex(ValueError, "128 MiB"):
            self.prepare()
        self.assertFalse(self.public.exists())

    def test_existing_output_is_untouched(self):
        self.build()
        self.public.mkdir()
        index = self.public / "index.json"
        index.write_bytes(b"previous version")
        with self.assertRaises(FileExistsError):
            self.prepare()
        self.assertEqual(index.read_bytes(), b"previous version")


if __name__ == "__main__":
    unittest.main()
