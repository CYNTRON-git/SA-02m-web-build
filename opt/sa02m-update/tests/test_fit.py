"""Application FIT round trips, rejection paths and independent FDT readback."""
from __future__ import annotations

import base64
import contextlib
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

ROOT = Path(__file__).resolve().parents[3]
sys.path[:0] = [str(ROOT), str(ROOT / "opt/sa02m-update"), str(Path(__file__).resolve().parent)]
from lib import PackageError, fit, upload_receive  # noqa: E402
from lib.validate_package import signature_message  # noqa: E402
from test_validate_package import _build_payload_gz, _build_sa02m, _sample_manifest  # noqa: E402
from tools.update import fit_package  # noqa: E402


class TestApplicationFit(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.base = Path(tmp.name)
        self.trust = self.base / "trust"
        self.trust.mkdir()
        self.key = Ed25519PrivateKey.generate()
        (self.trust / "fixture.pem").write_bytes(self.key.public_key().public_bytes(
            serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo))
        self.package = self.base / "app.sa02m"
        self.image = self.base / "app.fit"
        self.output = self.base / "checked.sa02m"
        self.make()

    def make(self, *, inner="1.0.8.8", key_id="fixture", **changes):
        data = _build_payload_gz(inner)
        manifest = _sample_manifest(
            version="1.0.8.8", min_updater="1.0.8.3", signing_key_id=key_id,
            payload_size=len(data), payload_sha256=hashlib.sha256(data).hexdigest())
        manifest.update(changes)
        sig = base64.b64encode(self.key.sign(signature_message(manifest))).decode()
        self.package.write_bytes(_build_sa02m(manifest, data, sig))
        return manifest

    def build(self):
        return fit.build_fit(self.package, self.image, trusted_keys_dir=self.trust)

    def verify(self, **kwargs):
        return fit.validate_fit(self.image, package_out=self.output, trusted_keys_dir=self.trust, **kwargs)

    def test_reproducible_and_byte_exact_roundtrip(self):
        first = self.build()
        second = fit.build_fit(self.package, self.base / "second.fit", trusted_keys_dir=self.trust)
        self.assertEqual(self.image.read_bytes(), (self.base / "second.fit").read_bytes())
        self.assertEqual(first, second)
        self.assertTrue(fit.is_fit(self.image))
        self.assertFalse(fit.is_fit(self.package))
        self.image = self.image.rename(self.base / "incoming.partial")
        self.assertTrue(fit.is_fit(self.image))
        checked = self.verify(check_compat=True, installed_version="1.0.8.7", runner_version="1.0.8.3")
        self.assertEqual(checked, first)
        self.assertTrue(checked["signature_ok"])
        self.assertEqual(self.output.read_bytes(), self.package.read_bytes())
        for source, prefix in ((self.package, "package"), (self.image, "fit")):
            self.assertEqual(checked[prefix + "_sha256"], hashlib.sha256(source.read_bytes()).hexdigest())
            self.assertEqual(checked[prefix + "_size"], source.stat().st_size)

    @unittest.skipUnless(shutil.which("fdtget"), "independent FIT readback needs fdtget")
    def test_fdtget_reads_one_explicit_image_configuration_and_hash(self):
        self.build()

        def get(node, prop, kind="s"):
            return subprocess.check_output(["fdtget", "-t", kind, self.image, node, prop],
                                           text=True, timeout=5).strip()

        for parent, expected in (("/", ["images", "configurations"]),
                                 ("/images", ["update"]), ("/configurations", ["conf-1"]),
                                 ("/images/update", ["hash-1"])):
            actual = subprocess.check_output(["fdtget", "-l", self.image, parent], text=True, timeout=5)
            self.assertEqual(actual.split(), expected)
        self.assertEqual(get("/", "compatible"), "cyntron,sa02m-update-v1")
        self.assertEqual(get("/", "firmware-version"), "1.0.8.8")
        self.assertEqual(get("/", "sa02m,model"), "A40i")
        self.assertEqual(get("/", "sa02m,commit"), "a" * 40)
        self.assertEqual(get("/", "sa02m,min-updater"), "1.0.8.3")
        self.assertEqual(get("/configurations", "default"), "conf-1")
        self.assertEqual(get("/configurations/conf-1", "firmware"), "update")
        self.assertEqual(get("/images/update", "type"), "firmware")
        self.assertEqual(get("/images/update", "arch"), "arm")
        self.assertEqual(get("/images/update", "compression"), "none")
        offset = int(get("/images/update", "data-position", "u"))
        size = int(get("/images/update", "data-size", "u"))
        self.assertEqual((offset, size), (4096, self.package.stat().st_size))
        body = self.image.read_bytes()[offset:offset + size]
        self.assertEqual(body, self.package.read_bytes())
        self.assertEqual(get("/images/update/hash-1", "algo"), "sha256")
        words = get("/images/update/hash-1", "value", "bx").split()
        self.assertEqual(bytes(int(v, 16) for v in words), hashlib.sha256(body).digest())

    def test_every_part_of_header_is_bound(self):
        self.build()
        image = self.image.read_bytes()
        for pos in (0, 7, 55, image.index(b"A40i"), image.index(b"conf-1"), image.index(b"firmware\0"),
                    image.index(hashlib.sha256(self.package.read_bytes()).digest()), 4095):
            with self.subTest(offset=pos):
                self.image.write_bytes(image[:pos] + bytes([image[pos] ^ 1]) + image[pos + 1:])
                with self.assertRaises(PackageError):
                    self.verify()
                self.assertFalse(self.output.exists())

    def test_bad_body_or_wrong_file_rejected_without_partial_output(self):
        self.build()
        raw = self.image.read_bytes()
        for candidate in (raw[:256], raw[:-1], raw + b"x", self.package.read_bytes(),
                          raw[:4096] + b"not a package", raw[:4096] + raw):
            self.image.write_bytes(candidate)
            with self.assertRaises(PackageError):
                self.verify()
            self.assertFalse(self.output.exists())
            self.assertFalse(list(self.base.glob(".sa02m-fit-*")))

    def test_injected_other_signed_version_and_invalid_signature(self):
        self.build()
        header = self.image.read_bytes()[:4096]
        self.make(version="1.0.8.9", inner="1.0.8.9")
        self.image.write_bytes(header + self.package.read_bytes())
        with self.assertRaisesRegex(PackageError, "E_HASH"):
            self.verify()
        self.key = Ed25519PrivateKey.generate()
        manifest = self.make()
        data = self.package.read_bytes()
        # Recomputing even a valid outer FDT must not substitute for Ed25519.
        self.image.write_bytes(fit._header(manifest, len(data), hashlib.sha256(data).digest()) + data)
        with self.assertRaisesRegex(PackageError, "E_SIG"):
            self.verify()
        self.assertFalse(self.output.exists())

    def test_signed_but_inconsistent_input_refused_by_builder(self):
        for changes in (dict(inner="1.0.8.6"), dict(key_id="other"), dict(model="WB7"),
                        dict(built_at="2026-25-46T00:00:00Z"), dict(built_at="2250-01-01T00:00:00Z")):
            with self.subTest(changes=changes):
                self.make(**changes)
                with self.assertRaises(PackageError):
                    self.build()
                self.assertFalse(self.image.exists())

    def test_no_partial_radio_deployment_in_application_fit(self):
        # Even a previously signed input built by an older packer must not be
        # wrapped as an application release if it edits a radio installation.
        services = _sample_manifest()["services"]
        for path in ("/opt/sa02m-export/control.py", "/opt/sa02m-matter-bridge/bridge.mjs",
                     "/etc/systemd/system/sa02m-export.service", "/etc/systemd/system/sa02m-matter-lan.service",
                     "/opt/sa02m-usb/sa02m_usb.py", "/etc/systemd/system/sa02m-usb-ssh.service",
                     "/etc/udev/rules.d/80-sa02m-usb-ssh.rules", "/usr/local/sbin/sa02m-recovery",
                     "/opt/sa02m-wifi5/lease.py", "/etc/systemd/system/sa02m-wifi5.path",
                     "/etc/udev/rules.d/79-sa02m-wifi5.rules", "/etc/udev/rules.d/78-sa02m-radio.rules",
                     "/opt/sa02m-radio/service.py", "/opt/sa02m-radio/vendor/zigpy/__init__.py",
                     "/etc/systemd/system/sa02m-radio.service", "/etc/systemd/system/sa02m-radio-manager.path",
                     "/etc/systemd/system/sa02m-radio.socket.d/override.conf"):
            with self.subTest(path=path):
                self.image = self.base / (Path(path).name + ".fit")
                self.make(deploy=[dict(src="www/network_config/index.html", dst=path,
                                       owner="root:root", mode="0644")])
                # udev files are refused earlier by manifest validation.
                # Exercise the independent FIT scope guard for those paths too.
                if path.startswith("/etc/udev/"):
                    with self.assertRaisesRegex(PackageError, "^E_COMPAT: radio installation"):
                        fit._check_application_scope(dict(deploy=[{"dst": path}], delete=[]))
                    with self.assertRaises(PackageError) as result:
                        self.build()
                    self.assertEqual(str(result.exception), f"E_MANIFEST: deploy[0].dst not in allowlist: {path}")
                else:
                    with self.assertRaisesRegex(PackageError, "^E_COMPAT: radio installation"):
                        self.build()
                self.assertFalse(self.image.exists())
        mutations = (
            dict(delete=["/opt/sa02m-radio/service.py"]),
            dict(services=dict(services, enable=["sa02m-usb-ssh.service"])),
            dict(services=dict(services, enable=["sa02m-export.socket"])),
            dict(services=dict(services, restart=["sa02m-matter-lan.service"])),
            dict(services=dict(services, restart=["sa02m-radio"])),
            dict(services=dict(services, enable=["sa02m-radio.socket"])),
            dict(services=dict(services, restart_if_active=["sa02m-radio-manager"])),
            dict(services=dict(services, health=dict(services["health"], units_active=["sa02m-radio"]))),
            dict(services=dict(services, restart_if_changed={"sa02m-radio.service": "/opt/"})),
        )
        for n, changes in enumerate(mutations):
            self.image = self.base / f"management-{n}.fit"
            with self.subTest(changes=changes):
                self.make(**changes)
                with self.assertRaisesRegex(PackageError, "radio"):
                    self.build()
                self.assertFalse(self.image.exists())

    def test_historical_fit_keeps_its_existing_readback_contract(self):
        manifest = self.make(services=dict(_sample_manifest()["services"], restart=["sa02m-radio"]))
        body = self.package.read_bytes()
        self.image.write_bytes(fit._header(manifest, len(body), hashlib.sha256(body).digest()) + body)
        self.assertTrue(self.verify()["signature_ok"])
        self.assertEqual(self.output.read_bytes(), body)

    def test_compatibility_and_max_file_include_header(self):
        self.build()
        for runner, installed in (("1.0.8.2", "1.0.8.2"), ("1.0.8.7", "1.0.8.8")):
            with self.assertRaisesRegex(PackageError, "E_COMPAT"):
                self.verify(check_compat=True, installed_version=installed, runner_version=runner)
        with patch.object(upload_receive, "DEFAULT_MAX_FILE", self.image.stat().st_size - 1):
            with self.assertRaisesRegex(PackageError, "E_UPLOAD"):
                self.verify()
            self.image.unlink()
            with self.assertRaisesRegex(PackageError, "E_UPLOAD"):
                self.build()
        self.assertFalse(self.output.exists())

    def test_does_not_replace_existing_output_or_follow_symlinks(self):
        self.build()
        self.output.write_bytes(b"keep")
        with self.assertRaises(FileExistsError):
            self.verify()
        with self.assertRaises(FileExistsError):
            self.build()
        self.assertEqual(self.output.read_bytes(), b"keep")
        self.output.unlink()
        self.output.symlink_to(self.base / "missing")
        with self.assertRaises(FileExistsError):
            self.verify()
        source = self.base / "source.link"
        source.symlink_to(self.image)
        with self.assertRaises(OSError):
            fit.validate_fit(source, trusted_keys_dir=self.trust)

    def test_multipart_fit_passes_only_the_verified_package_to_the_runner(self):
        self.build()
        incoming = self.base / "incoming"
        final = incoming / "package.sa02m"
        original = self.image.read_bytes()
        verify = fit.validate_fit

        def receive(data):
            body = (b'--test-boundary\r\nContent-Disposition: form-data; name="file"; filename="app.fit"\r\n'
                    b'Content-Type: application/octet-stream\r\n\r\n' + data + b'\r\n--test-boundary--\r\n')
            return upload_receive.receive_multipart_file(
                {"REQUEST_METHOD": "POST", "CONTENT_TYPE": "multipart/form-data; boundary=test-boundary",
                 "CONTENT_LENGTH": str(len(body)), "wsgi.input": io.BytesIO(body)},
                incoming_dir=incoming)

        with self.assertRaisesRegex(PackageError, "E_SIG"):
            receive(original)
        self.assertEqual(list(incoming.iterdir()), [])

        def check(path, **kwargs):
            self.assertEqual(path.name, "package.partial")
            return verify(path, trusted_keys_dir=self.trust, **kwargs)

        with patch.object(fit, "validate_fit", side_effect=check):
            result = receive(original)
            self.assertEqual(result["path"], str(final))
            self.assertEqual(final.read_bytes(), self.package.read_bytes())
            # Keep the same FDT magic, size and genuine signed package. A
            # different compatible string must still stop the transfer.
            foreign = original.replace(b"cyntron,sa02m-update-v1", b"another,sa02m-update-v1", 1)
            self.assertNotEqual(foreign, original)
            self.assertEqual(len(foreign), len(original))
            with self.assertRaisesRegex(PackageError, "E_HASH"):
                receive(foreign)
            self.assertEqual(list(incoming.iterdir()), [final])
            self.assertEqual(final.read_bytes(), self.package.read_bytes())

    def test_command_line_and_default_trust(self):
        for command in (["build", str(self.package), str(self.image)],
                        ["verify", str(self.image), "--package-out", str(self.output)]):
            with patch.object(fit_package, "TRUSTED_KEYS", self.trust), \
                 patch.object(sys, "argv", ["fit_package.py", *command]), \
                 contextlib.redirect_stdout(io.StringIO()) as out:
                self.assertEqual(fit_package.main(), 0)
                self.assertTrue(json.loads(out.getvalue())["signature_ok"])
        self.assertEqual(self.output.read_bytes(), self.package.read_bytes())
        cmd = [sys.executable, "-B", fit_package.__file__, "verify", str(self.image)]
        result = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("E_SIG", result.stderr)


if __name__ == "__main__":
    unittest.main()
