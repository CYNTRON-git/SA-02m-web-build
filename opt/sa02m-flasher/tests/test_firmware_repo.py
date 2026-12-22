# -*- coding: utf-8 -*-
"""Unit tests for sa02m_flasher.firmware_repo (manifest + sha256)."""
from __future__ import annotations

import hashlib
import json
import struct
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from sa02m_flasher.firmware import FW_INFO_SIZE
from sa02m_flasher.firmware_repo import (
    FirmwareRepo,
    is_flasher_supported_file,
    version_tuple,
)


def _minimal_fw_bytes(sig: str = "MR-02m-DI16", payload_size: int = 100) -> bytes:
    """Валидный .fw для load_fw: 12 B сигнатура + 4 B size LE + pad до 32 + payload."""
    raw = sig.encode("ascii", errors="replace")[:12]
    raw = raw.ljust(12, b"\x00")
    hdr = raw + struct.pack("<I", payload_size) + b"\x00" * (FW_INFO_SIZE - 12 - 4)
    assert len(hdr) == FW_INFO_SIZE
    return hdr + (b"\x5A" * payload_size)


class TestFirmwareRepoManifestFromCache(unittest.TestCase):
    def test_loads_index_json_from_cache_dir_on_init(self) -> None:
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {
                        "file": "MR-02m_1.0.0.0.fw",
                        "version": "1.0.0.0",
                        "signatures": ["MR-02m-DI16"],
                        "device": "MR-02m DI16",
                        "size": 12345,
                        "sha256": "ab" * 32,
                        "released": "2026-01-01",
                        "notes": "test",
                    }
                ]
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / ".index.json").write_text(
                json.dumps(manifest, ensure_ascii=False), encoding="utf-8"
            )
            repo = FirmwareRepo(
                cache,
                manifest_url="http://invalid.invalid/index.json",
                firmware_base_url="http://invalid.invalid/fw/",
            )
            entries = repo.list_entries()
            files = {e.file for e in entries}
            self.assertIn("MR-02m_1.0.0.0.fw", files)
            e = repo.get("stable", "MR-02m_1.0.0.0.fw")
            assert e is not None
            self.assertEqual(e.version, "1.0.0.0")
            self.assertEqual(e.signatures, ["MR-02m-DI16"])
            self.assertEqual(e.channel, "stable")
            self.assertEqual(e.sha256, ("ab" * 32).lower())


class TestFirmwareRepoRefreshAndDownload(unittest.TestCase):
    def test_download_verifies_sha256(self) -> None:
        payload = _minimal_fw_bytes()
        sha_ok = hashlib.sha256(payload).hexdigest()
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {
                        "file": "app.fw",
                        "version": "1.2.3.4",
                        "signatures": ["MR-02m-DI16"],
                        "device": "MR-02m",
                        "size": len(payload),
                        "sha256": sha_ok,
                        "released": "",
                        "notes": "",
                    }
                ]
            },
        }

        def fake_http_get(url: str, *, timeout: float = 15.0, retries: int = 2) -> bytes:  # noqa: ARG001
            if url.endswith("index.json"):
                return json.dumps(manifest).encode("utf-8")
            if "app.fw" in url:
                return payload
            raise AssertionError(f"unexpected URL {url!r}")

        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            repo = FirmwareRepo(
                cache,
                manifest_url="https://example.com/index.json",
                firmware_base_url="https://example.com/fw/",
            )
            with patch("sa02m_flasher.firmware_repo._http_get", side_effect=fake_http_get):
                st = repo.refresh(download=False)
                self.assertTrue(st.get("ok"))
                entry = repo.get("stable", "app.fw")
                assert entry is not None
                out = repo.download(entry)
                self.assertTrue(out.is_file())
                self.assertEqual(out.read_bytes(), payload)

    def test_download_rejects_sha256_mismatch(self) -> None:
        payload = _minimal_fw_bytes()
        bad_sha = "0" * 64
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {
                        "file": "bad.fw",
                        "version": "1.0.0.0",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": len(payload),
                        "sha256": bad_sha,
                        "released": "",
                        "notes": "",
                    }
                ]
            },
        }

        def fake_http_get(url: str, *, timeout: float = 15.0, retries: int = 2) -> bytes:  # noqa: ARG001
            if url.endswith("index.json"):
                return json.dumps(manifest).encode("utf-8")
            return payload

        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            repo = FirmwareRepo(
                cache,
                manifest_url="https://example.com/index.json",
                firmware_base_url="https://example.com/fw/",
            )
            with patch("sa02m_flasher.firmware_repo._http_get", side_effect=fake_http_get):
                repo.refresh(download=False)
                entry = repo.get("stable", "bad.fw")
                assert entry is not None
                with self.assertRaises(RuntimeError) as ctx:
                    repo.download(entry)
                self.assertIn("Sha256", str(ctx.exception))


class TestFirmwareRepoFindForSignature(unittest.TestCase):
    def test_find_distinguishes_di16_and_do16(self) -> None:
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {
                        "file": "a.fw",
                        "version": "1.0.0.0",
                        "signatures": ["MR-02m-DI16"],
                        "device": "MR-02m",
                        "size": 10,
                        "sha256": "",
                        "released": "",
                        "notes": "",
                    },
                    {
                        "file": "b.fw",
                        "version": "2.0.0.0",
                        "signatures": ["MR-02m-DO16"],
                        "device": "MR-02m",
                        "size": 10,
                        "sha256": "",
                        "released": "",
                        "notes": "",
                    },
                ]
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / ".index.json").write_text(json.dumps(manifest), encoding="utf-8")
            repo = FirmwareRepo(cache, "http://x/index.json", "http://x/")
            found = repo.find_for_signature("MR-02m-DI16")
            self.assertEqual({e.file for e in found}, {"a.fw"})


    def test_cache_keeps_latest_scoped_and_universal_mr_apps(self) -> None:
        def app(suffix, signatures):
            version = f"1.0.13.{suffix}"
            return {"file": f"MR-02m_{version}.fw", "version": version, "kind": "app",
                    "device": "MR-02m", "signatures": signatures, "size": 148124}

        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            repo = FirmwareRepo(cache, "https://example.invalid", "https://example.invalid")
            stable = [app(5, []), app(6, []), app(7, ["AI6AO2"]), app(8, ["6AI2AO"]), app(9, ["14DI"])]
            repo._apply_manifest({"schema": 1, "channels": {"stable": stable, "testing": [app(10, [])]}})
            for entry in stable:
                (cache / entry["file"]).write_bytes(b"cache fixture")
            keep = repo._resolve_keep_versions(None)
            self.assertEqual(repo.latest_stable_version("12AI"), "1.0.13.6")
            self.assertEqual(keep["app"], {"1.0.13.6", "1.0.13.8", "1.0.13.9"})
            repo._purge_cache_except_versions(keep)
            self.assertEqual({p.name for p in cache.glob("*.fw")},
                             {f"MR-02m_{v}.fw" for v in keep["app"]})
            stable.append(app(10, []))
            repo._apply_manifest({"schema": 1, "channels": {"stable": stable}})
            self.assertEqual(repo._resolve_keep_versions(None)["app"], {"1.0.13.10"})

    def test_scoped_app_selection_and_final_route(self):
        from sa02m_flasher.runner import _resolve_flash_route_for_device
        variants = "6DO8DI 16DO 12AO 6DO 14DI 6AI6AO 12AI 4DO6DI 10DIcon 6DO5DI2AO 6AI2AO 4TO6DI".split()
        allowed = ["6AI2AO", "14DI"]
        with tempfile.TemporaryDirectory() as td:
            repo = FirmwareRepo(Path(td), "https://example.invalid", "https://example.invalid")
            def app(ver, sigs):
                return {"file": "MR-02m_" + ver + ".fw", "device": "MR-02m", "version": ver,
                        "kind": "app", "signatures": sigs, "size": 148124}
            repo._apply_manifest({"schema": 1, "channels": {
                "stable": [app("1.0.13.6", [])], "testing": [app("1.0.13.9", allowed)]}})
            scoped = repo.get("testing", "MR-02m_1.0.13.9.fw")
            universal = repo.get("stable", "MR-02m_1.0.13.6.fw")
            for sig in variants + ["LED", "UNKNOWN", "NONE", "WB-MR6", "PI-02m", "14DIX", "MR-02m-14DI_BL", "AI6AO2"]:
                with self.subTest(signature=sig):
                    found = repo.find_for_signature(sig)
                    expect = sig in allowed + ["MR-02m-14DI_BL", "AI6AO2"]
                    self.assertEqual(scoped in found, expect)
                    self.assertEqual(universal in found, sig in variants or expect)
                    _, err = _resolve_flash_route_for_device({"signature": sig}, scoped)
                    self.assertEqual(not err, expect)
            for model in variants:
                repo._apply_manifest({"schema": 1, "channels": {
                    "stable": [app("1.0.13.6", []), app("1.0.13.9", [model])]}})
                for sig in variants:
                    with self.subTest(model=model, signature=sig):
                        self.assertEqual(repo.latest_stable_version(sig),
                                         "1.0.13.9" if sig == model else "1.0.13.6")
                        self.assertEqual(len(repo.find_for_signature(sig)), 2 if sig == model else 1)
            for bad in ([None], [""], [False], "14DI", {}, [14]):
                with self.subTest(invalid=bad):
                    repo._apply_manifest({"schema": 1, "channels": {"testing": [app("1.0.13.9", bad)]}})
                    self.assertEqual(repo.find_for_signature("12AI"), [])
                    self.assertEqual(repo.find_for_signature("14DI"), [])


class TestFirmwareRepoValidation(unittest.TestCase):
    def test_manifest_rejects_path_traversal_file_names(self) -> None:
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {"file": "../evil.fw", "version": "9.9.9.9", "device": "MR-02m", "size": 1, "sha256": "", "released": "", "notes": ""},
                    {"file": "nested/app.fw", "version": "9.9.9.8", "device": "MR-02m", "size": 1, "sha256": "", "released": "", "notes": ""},
                    {"file": "MR-02m_1.0.0.0.fw", "version": "1.0.0.0", "device": "MR-02m", "size": 1, "sha256": "", "released": "", "notes": ""},
                ]
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            repo = FirmwareRepo(cache, "http://x/index.json", "http://x/")
            with patch("sa02m_flasher.firmware_repo._http_get", return_value=json.dumps(manifest).encode("utf-8")):
                status = repo.refresh()
            self.assertTrue(status["ok"])
            self.assertIsNone(repo.get("stable", "../evil.fw"))
            self.assertIsNone(repo.get("stable", "nested/app.fw"))
            self.assertIsNotNone(repo.get("stable", "MR-02m_1.0.0.0.fw"))

    def test_path_for_rejects_corrupt_cached_file(self) -> None:
        good = _minimal_fw_bytes()
        sha = hashlib.sha256(good).hexdigest()
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {
                        "file": "app.fw",
                        "version": "1.2.3.4",
                        "device": "MR-02m",
                        "size": len(good),
                        "sha256": sha,
                        "released": "",
                        "notes": "",
                    }
                ]
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / ".index.json").write_text(json.dumps(manifest), encoding="utf-8")
            (cache / "app.fw").write_bytes(b"broken")
            repo = FirmwareRepo(cache, "http://x/index.json", "http://x/")
            entry = repo.get("stable", "app.fw")
            assert entry is not None
            self.assertFalse(entry.downloaded)
            self.assertIsNone(repo.path_for(entry))


class TestVersionTuple(unittest.TestCase):
    def test_version_tuple(self) -> None:
        self.assertEqual(version_tuple("1.2.3.4"), (1, 2, 3, 4))
        self.assertEqual(version_tuple("1.2"), (1, 2, 0, 0))
        self.assertIsNone(version_tuple("x.y"))
        self.assertIsNone(version_tuple(""))


class TestLatestStableVersion(unittest.TestCase):
    def test_picks_max_stable(self) -> None:
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {"file": "a.fw", "version": "1.0.0.0", "signatures": [], "device": "MR-02m", "size": 1, "sha256": "", "released": "", "notes": ""},
                    {"file": "b.fw", "version": "2.0.0.0", "signatures": [], "device": "MR-02m", "size": 1, "sha256": "", "released": "", "notes": ""},
                ]
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / ".index.json").write_text(json.dumps(manifest), encoding="utf-8")
            repo = FirmwareRepo(cache, "http://x/index.json", "http://x/")
            self.assertEqual(repo.latest_stable_version(), "2.0.0.0")

    def test_bootloader_stable_does_not_raise_app_latest(self) -> None:
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {"file": "app.fw", "version": "1.0.0.0", "signatures": [], "device": "MR-02m", "size": 1, "sha256": "", "released": "", "notes": ""},
                    {
                        "file": "MR-02m_bootloader_9.9.9.9.fw",
                        "version": "9.9.9.9",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": 1,
                        "sha256": "",
                        "released": "",
                        "notes": "",
                    },
                ]
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / ".index.json").write_text(json.dumps(manifest), encoding="utf-8")
            repo = FirmwareRepo(cache, "http://x/index.json", "http://x/")
            self.assertEqual(repo.latest_stable_version(), "1.0.0.0")
            self.assertEqual(repo.latest_bootloader_version(), "9.9.9.9")

    def test_status_includes_latest_bootloader(self) -> None:
        manifest = {
            "schema": 1,
            "updated": "2026-04-21",
            "channels": {
                "stable": [
                    {
                        "file": "MR-02m_bootloader_1.0.0.2.fw",
                        "version": "1.0.0.2",
                        "kind": "bootloader",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": 1,
                        "sha256": "",
                        "released": "",
                        "notes": "",
                    },
                ]
            },
        }
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / ".index.json").write_text(json.dumps(manifest), encoding="utf-8")
            repo = FirmwareRepo(cache, "http://x/index.json", "http://x/")
            st = repo.status()
            self.assertEqual(st.get("latest_bootloader_version"), "1.0.0.2")


class TestFlasherSupportedFilter(unittest.TestCase):
    def test_rejects_full_bin_and_elf(self) -> None:
        self.assertFalse(is_flasher_supported_file("MR-02m_full_1.0.8.24.bin", kind="app", size=256000))
        self.assertFalse(is_flasher_supported_file("image.elf", kind="app", size=1000))
        self.assertTrue(is_flasher_supported_file("MR-02m_1.0.8.25.fw", kind="app", size=50000))

    def test_refresh_download_purges_cache_except_current_and_latest(self) -> None:
        old_payload = _minimal_fw_bytes()
        new_payload = _minimal_fw_bytes(payload_size=120)
        bl_payload = _minimal_fw_bytes(sig="MR-02m-BL", payload_size=80)
        manifest = {
            "schema": 1,
            "updated": "2026-06-18",
            "channels": {
                "stable": [
                    {
                        "file": "MR-02m_1.0.8.24.fw",
                        "version": "1.0.8.24",
                        "kind": "app",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": len(old_payload),
                        "sha256": hashlib.sha256(old_payload).hexdigest(),
                        "released": "",
                        "notes": "",
                    },
                    {
                        "file": "MR-02m_1.0.8.25.fw",
                        "version": "1.0.8.25",
                        "kind": "app",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": len(new_payload),
                        "sha256": hashlib.sha256(new_payload).hexdigest(),
                        "released": "",
                        "notes": "",
                    },
                    {
                        "file": "MR-02m_bootloader_0.0.0.8.fw",
                        "version": "0.0.0.8",
                        "kind": "bootloader",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": len(bl_payload),
                        "sha256": hashlib.sha256(bl_payload).hexdigest(),
                        "released": "",
                        "notes": "",
                    },
                    {
                        "file": "MR-02m_bootloader_0.0.0.9.fw",
                        "version": "0.0.0.9",
                        "kind": "bootloader",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": len(bl_payload),
                        "sha256": hashlib.sha256(bl_payload).hexdigest(),
                        "released": "",
                        "notes": "",
                    },
                    {
                        "file": "MR-02m_full_1.0.8.24.bin",
                        "version": "1.0.8.24",
                        "signatures": [],
                        "device": "MR-02m",
                        "size": 300000,
                        "sha256": "",
                        "released": "",
                        "notes": "",
                    },
                ]
            },
        }

        def fake_http_get(url: str, *, timeout: float = 15.0, retries: int = 2) -> bytes:  # noqa: ARG001
            if url.endswith("index.json"):
                return json.dumps(manifest).encode("utf-8")
            if "MR-02m_1.0.8.24.fw" in url:
                return old_payload
            if "MR-02m_1.0.8.25.fw" in url:
                return new_payload
            if "MR-02m_bootloader_0.0.0.8.fw" in url:
                return bl_payload
            if "MR-02m_bootloader_0.0.0.9.fw" in url:
                return bl_payload
            raise AssertionError(f"unexpected URL {url!r}")

        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            (cache / "MR-02m_1.0.8.24.fw").write_bytes(old_payload)
            (cache / "MR-02m_1.0.8.25.fw").write_bytes(new_payload)
            (cache / "MR-02m_bootloader_0.0.0.8.fw").write_bytes(bl_payload)
            (cache / "MR-02m_full_1.0.8.24.bin").write_bytes(b"\xff" * 300000)
            repo = FirmwareRepo(cache, "https://example.com/index.json", "https://example.com/fw/")
            with patch("sa02m_flasher.firmware_repo._http_get", side_effect=fake_http_get):
                st = repo.refresh(
                    download=True,
                    keep_current={"app": "1.0.8.24", "bootloader": "0.0.0.8"},
                )
            self.assertTrue(st.get("ok"))
            self.assertTrue((cache / "MR-02m_1.0.8.24.fw").exists())
            self.assertTrue((cache / "MR-02m_1.0.8.25.fw").exists())
            self.assertTrue((cache / "MR-02m_bootloader_0.0.0.8.fw").exists())
            self.assertTrue((cache / "MR-02m_bootloader_0.0.0.9.fw").exists())
            self.assertFalse((cache / "MR-02m_full_1.0.8.24.bin").exists())
            downloaded = {
                e.file for e in repo.list_entries() if e.downloaded
            }
            self.assertEqual(
                downloaded,
                {
                    "MR-02m_1.0.8.24.fw",
                    "MR-02m_1.0.8.25.fw",
                    "MR-02m_bootloader_0.0.0.8.fw",
                    "MR-02m_bootloader_0.0.0.9.fw",
                },
            )


class TestAddUploadOverwrite(unittest.TestCase):
    def test_overwrites_existing_file_instead_of_numbered_suffix(self) -> None:
        from tests.test_firmware_catalog_metadata import catalog_image
        payload_v1 = catalog_image("app")
        payload_v2 = catalog_image("app", "12AI")
        name = "MR-02m_1.0.0.0.fw"
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            repo = FirmwareRepo(cache, "http://x/index.json", "http://x/")
            e1 = repo.add_upload(payload_v1, name)
            self.assertEqual(e1.file, name)
            dup_path = cache / "MR-02m_1.0.0.0.2.fw"
            dup_path.write_bytes(payload_v2)
            repo.list_entries()

            e2 = repo.add_upload(payload_v2, name)
            self.assertEqual(e2.file, name)
            self.assertFalse(dup_path.exists())
            self.assertEqual((cache / name).read_bytes(), payload_v2)
            files = {p.name for p in cache.iterdir() if p.is_file()}
            self.assertEqual(files, {name})
            entries = [e for e in repo.list_entries() if e.channel == "local"]
            self.assertEqual(len(entries), 1)
            self.assertEqual(entries[0].file, name)
            self.assertEqual(entries[0].size, len(payload_v2))

    def test_upload_of_short_name_preserves_release_through_restart(self):
        from tests.test_firmware_catalog_metadata import catalog_image, make_repo
        good = catalog_image("app", "12AI")
        for channel in ("stable", "local"):
            for short_data in (b"x" * 40, good):
                with self.subTest(channel=channel, valid=short_data == good), tempfile.TemporaryDirectory() as td:
                    cache = Path(td)
                    name = "MR-02m_1.0.12.27.fw"
                    (cache / name).write_bytes(good)
                    if channel == "stable":
                        row = {"file": name, "device": "MR-02m", "version": "1.0.12.27",
                               "size": len(good), "sha256": hashlib.sha256(good).hexdigest()}
                        (cache / ".index.json").write_text(json.dumps({"channels": {"stable": [row]}}))
                    repo = make_repo(cache)
                    previous = repo.get(channel, name).to_dict()
                    self.assertFalse(previous["flash_error"])
                    short = repo.add_upload(short_data, "MR-02m_1.0.12.fw")
                    self.assertEqual(bool(short.flash_error), short_data != good)
                    for current in (repo, make_repo(cache)):
                        self.assertEqual(current.get(channel, name).to_dict(), previous)
                        self.assertEqual(current.path_for(current.get(channel, name)).read_bytes(), good)

    def test_cleanup_requires_proven_content_and_unclaimed_legacy_name(self):
        from tests.test_firmware_catalog_metadata import catalog_image, make_repo
        good = catalog_image("app", "12AI")
        different = catalog_image("app", "Sens.")
        base = "MR-02m_1.0.12.27"
        with tempfile.TemporaryDirectory() as td:
            cache = Path(td)
            protected = f"{base}.3.fw"
            row = {"file": protected, "device": "MR-02m", "version": "1.0.12.27",
                   "size": len(good), "sha256": hashlib.sha256(good).hexdigest()}
            (cache / ".index.json").write_text(json.dumps({"channels": {"beta": [row]}}))
            keep = {protected: good, f"{base}.4.fw": different, f"{base}.1.fw": good,
                    f"{base}.02.fw": good, "manual.2.fw": good}
            for name, data in keep.items():
                (cache / name).write_bytes(data)
            duplicate = cache / f"{base}.10.fw"
            duplicate.write_bytes(good)
            repo = make_repo(cache)
            self.assertTrue(repo.add_upload(b"x" * 40, f"{base}.fw").flash_error)
            self.assertTrue(duplicate.exists())
            with patch.object(Path, "replace", side_effect=OSError("rename failed")):
                with self.assertRaises(OSError):
                    repo.add_upload(good, f"{base}.fw")
            self.assertEqual(duplicate.read_bytes(), good)
            self.assertEqual((cache / f"{base}.fw").read_bytes(), b"x" * 40)
            self.assertFalse(repo.add_upload(good, f"{base}.fw").flash_error)
            self.assertFalse(duplicate.exists())
            repo.add_upload(good, "manual.fw")
            cold = make_repo(cache)
            for name, data in keep.items():
                self.assertEqual((cache / name).read_bytes(), data, name)
                entry = cold.get("beta" if name == protected else "local", name)
                self.assertTrue(entry.downloaded)


class TestFormatNetworkError(unittest.TestCase):
    def test_dns_error_is_no_internet_ru(self) -> None:
        from sa02m_flasher.firmware_repo import NO_INTERNET_USER_MSG, _format_network_error
        import urllib.error

        exc = urllib.error.URLError(OSError(-3, "Temporary failure in name resolution"))
        msg = _format_network_error(exc, url="https://cyntron.ru/fw/app.fw")
        self.assertEqual(msg, NO_INTERNET_USER_MSG)

    def test_http_502_is_no_internet_ru(self) -> None:
        from sa02m_flasher.firmware_repo import NO_INTERNET_USER_MSG, _format_network_error
        import urllib.error

        exc = urllib.error.HTTPError(
            "https://cyntron.ru/fw/index.json", 502, "Bad Gateway", {}, None
        )
        msg = _format_network_error(exc, url="https://cyntron.ru/fw/index.json")
        self.assertEqual(msg, NO_INTERNET_USER_MSG)

    def test_http_404_is_readable(self) -> None:
        from sa02m_flasher.firmware_repo import _format_network_error
        import urllib.error

        exc = urllib.error.HTTPError(
            "https://cyntron.ru/fw/missing.fw", 404, "Not Found", {}, None
        )
        msg = _format_network_error(exc, url="https://cyntron.ru/fw/missing.fw")
        self.assertIn("не найден", msg.lower())

    def test_clear_cache_removes_all_firmware_files(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            cache = Path(tmp)
            fw_path = cache / "MR-02m_1.0.0.1.fw"
            fw_path.write_bytes(b"fake-fw")
            (cache / ".index.json").write_text('{"schema":1,"updated":"2026-06-19","channels":{}}', encoding="utf-8")
            repo = FirmwareRepo(
                cache_dir=cache,
                manifest_url="http://invalid.invalid/index.json",
                firmware_base_url="http://invalid.invalid/fw/",
            )
            repo.add_upload(b"uploaded", "manual.fw")
            self.assertTrue((cache / "manual.fw").is_file())
            status = repo.clear_cache()
            self.assertTrue(status["ok"])
            self.assertIn("MR-02m_1.0.0.1.fw", status["cleared"])
            self.assertIn("manual.fw", status["cleared"])
            self.assertFalse(fw_path.is_file())
            self.assertFalse((cache / "manual.fw").is_file())
            self.assertTrue((cache / ".index.json").is_file())
            for entry in repo.list_entries():
                self.assertFalse(entry.downloaded)


if __name__ == "__main__":
    unittest.main()
