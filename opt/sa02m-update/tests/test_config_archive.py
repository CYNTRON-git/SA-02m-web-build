"""Local configuration archives against an isolated synthetic board."""
from __future__ import annotations

import errno
import fcntl
import io
import json
import os
from pathlib import Path
import stat
import sys
import tempfile
import tracemalloc
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from lib import config_archive as archive  # noqa: E402
from lib.config_archive import ArchiveError, ConfigArchive  # noqa: E402


class PowerLoss(BaseException):
    pass


class ConfigArchiveTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name)
        self.root = self.base / "board"
        self.root.mkdir()
        self.machine = self.put("/etc/machine-id", "a" * 32 + "\n")
        self.mqtt = self.put("/etc/sa02m-modbus-mqtt.yaml", "name: synthetic-archive-test")
        self.path = self.base / "safe.sa02backup"
        self.c = ConfigArchive(self.root)

    def put(self, path, data):
        file = self.root / path.lstrip("/")
        file.parent.mkdir(mode=0o755, parents=True, exist_ok=True)
        file.write_text(data)
        file.chmod(0o644)
        return file

    def error(self, code, fn, *args):
        with self.assertRaises(ArchiveError) as caught:
            fn(*args)
        self.assertEqual(code, caught.exception.code)
        self.assertEqual(str(caught.exception), code)

    def test_roundtrip_changes_only_approved_files(self):
        included = [
            "/etc/sa02m-device-templates/user/Конвектор-1.json",
            "/etc/network/interfaces.d/end0.conf",
            "/etc/sa02m-rules/scenarios.json",
            "/etc/sa02m/port-coordinator.json",
            "/etc/sa02m_status_blocks.conf",
            "/etc/sa02m-homekit/sa02m-homekit.conf",
            "/var/lib/sa02m-stand/devices_widgets.json",
        ]
        ignored = [
            "/var/lib/sa02m-stand/stand.db", "/var/lib/sa02m-stand/keys.json",
            "/etc/sa02m-agent-api/tokens.json", "/etc/sa02m-cloud/device_secret",
            "/etc/sa02m_web.env", "/etc/sa02m_mqtt.env", "/etc/sa02m_storage.conf",
            "/etc/sa02m-rules/runs.json", "/etc/sa02m-rules/logic_state.json",
            "/etc/sa02m-device-templates/dtv-sensor.json", "/etc/sa02m_hw.conf",
            "/var/lib/sa02m-homekit/identity.json", "/etc/sa02m-audio/voice-allow.json",
            "/var/lib/sa02m-homeconnect/tokens.json", "/opt/codesys/run.sh",
            "/etc/sa02m-update/trusted-keys/board.pem", "/etc/ssh/ssh_host_rsa_key",
        ]
        files = [self.put(p, "{}") for p in included]
        protected = [self.put(p, "before") for p in ignored]
        saved = self.c.export(self.path)
        self.assertEqual(saved["files"], len(files) + 1)
        self.assertEqual(saved["changed"], 0)
        self.assertEqual(saved["groups"], sorted(
            ["network", "mqtt", "templates", "profiles", "rules", "services", "home", "widgets"]))
        raw = self.path.read_bytes()
        self.assertNotIn(b"synthetic-archive-test", raw)
        self.assertNotIn(b"/etc/", raw)
        for item, mode in ((self.path, 0o600), (self.c.state, 0o700), (self.c.state / "key", 0o600)):
            self.assertEqual(stat.S_IMODE(item.stat().st_mode), mode)
        self.assertEqual(self.c.preview(self.path), saved)
        inode = self.mqtt.stat().st_ino
        for file in files:
            file.unlink()
        files[0].parent.rmdir()
        for file in protected:
            file.write_text("live")
        extra = self.put("/etc/network/interfaces.d/new.conf", "later")
        preview = self.c.preview(self.path)
        self.assertTrue(preview["reboot_required"])
        self.assertEqual(preview["changes"], sorted(included))
        self.assertNotIn("synthetic-archive-test", json.dumps(preview))
        self.assertTrue(all(not p.exists() for p in files))
        self.assertEqual(self.c.restore(self.path, preview["preview_id"]), preview)
        self.assertTrue(all(p.read_text() == "{}" for p in files))
        self.assertTrue(all(p.read_text() == "live" for p in protected))
        self.assertEqual(extra.read_text(), "later")
        self.assertEqual(inode, self.mqtt.stat().st_ino)
        no_op = self.c.preview(self.path)
        self.assertEqual(no_op["changed"], 0)
        self.assertFalse(self.c.restore(self.path, no_op["preview_id"])["reboot_required"])
        self.assertFalse(self.c.recover())

    def test_legacy_scenario_queues_are_not_replayed(self):
        rules = self.put("/etc/sa02m-rules/scenarios.json", '{"notify_queue":[{"id":1}]}')
        self.error("E_FORMAT", self.c.export, self.path)
        rules.write_text('{"runs":[],"notify_queue":[],"scenarios":[]}')
        self.c.export(self.path)
        rules.write_text('{"runs":[{}]}')
        self.error("E_FORMAT", self.c.preview, self.path)
        self.assertEqual(rules.read_text(), '{"runs":[{}]}')

    def test_busy_scenario_writer_blocks_apply_and_recovery(self):
        rules = self.put("/etc/sa02m-rules/scenarios.json", '{"scenarios":[]}')
        self.c.export(self.path)
        rules.write_text("{}")
        token = self.c.preview(self.path)["preview_id"]
        fd = os.open(rules.parent, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.error("E_LOCK", self.c.restore, self.path, token)
            self.assertEqual(rules.read_text(), "{}")
            self.error("E_LOCK", self.c.recover)
        finally:
            os.close(fd)
        self.c.restore(self.path, token)
        self.assertEqual(rules.read_text(), '{"scenarios":[]}')

    def test_damaged_live_scenario_bytes_can_be_repaired_or_rolled_back(self):
        rules = self.put("/etc/sa02m-rules/scenarios.json", '{"scenarios":[]}')
        later = self.put("/etc/sa02m_status_blocks.conf", "archived")
        self.c.export(self.path)
        damaged = b"\xff{incomplete"
        rules.write_bytes(damaged)
        later.write_text("live")
        token = self.c.preview(self.path)["preview_id"]
        original = self.c._replace
        def fail_second(parent, leaf, staged, expected):
            if staged.name == "new-1":
                self.assertEqual(rules.read_text(), '{"scenarios":[]}')
                raise OSError(errno.EIO, "synthetic")
            original(parent, leaf, staged, expected)
        with patch.object(self.c, "_replace", side_effect=fail_second):
            self.error("E_IO", self.c.restore, self.path, token)
        self.assertEqual(rules.read_bytes(), damaged)
        self.assertEqual(later.read_text(), "live")
        self.c.restore(self.path, token)
        self.assertEqual(rules.read_text(), '{"scenarios":[]}')

    def test_restore_preflight_rejects_writable_system_profiles(self):
        system = self.put("/etc/sa02m_network.conf", "value=1")
        self.c.export(self.path)
        system.chmod(0o666)
        self.error("E_PATH", self.c.preview, self.path)
        system.chmod(0o755)
        self.error("E_PATH", self.c.preview, self.path)

    def test_system_parent_is_never_followed_through_a_link(self):
        profile = self.put("/etc/network/interfaces.d/eth0.conf", "auto eth0")
        self.c.export(self.path)
        profile.parent.rename(self.base / "real")
        profile.parent.symlink_to(self.base / "real")
        self.error("E_PATH", self.c.preview, self.path)

    def test_mqtt_template_policy_matches_shipped_tree_and_both_aliases(self):
        from lib import config_archive_policy as policy
        template_dir = Path(__file__).resolve().parents[3] / policy.MQTT_TEMPLATES.lstrip("/")
        shipped = {p.name for p in template_dir.glob("*.json")}
        self.assertTrue(shipped)
        self.assertEqual(shipped, policy.FACTORY_TEMPLATES)
        for name in shipped:
            alias = name.removeprefix("config-")
            for basename in (alias, "config-" + alias, "config-config-" + alias):
                self.error("E_PATH", policy.group, policy.MQTT_TEMPLATES + "/" + basename)

    def test_only_local_owner_regular_json_in_existing_template_dir(self):
        templates = "/opt/sa02m-modbus-mqtt/templates/"
        allowed = self.put(templates + "config-my-sensor.json", '{"device":{}}')
        direct = self.put(templates + "my-sensor-2.json", '{"device":{}}')
        ignored = [self.put(templates + filename, "{}") for filename in
                   ("config-wb-led.json", "wb-led.json", "config-config-wb-led.json",
                    "test.py", "test.sh", "a..b.json", ".cache.json", "nested/user.json")]
        self.assertEqual(self.c.export(self.path)["files"], 3)
        allowed.chmod(0o660)
        self.error("E_PATH", self.c.preview, self.path)
        self.error("E_PATH", self.c.export, self.base / "bad")
        if os.geteuid() == 0:
            allowed.chmod(0o644)
            os.chown(allowed, 65534, 65534)
            self.error("E_PATH", self.c.preview, self.path)
        allowed.unlink()
        direct.write_text("damaged")
        for item in ignored:
            item.write_text("untouched")
        expected = self.c.preview(self.path)["preview_id"]
        self.c.restore(self.path, expected)
        self.assertEqual(allowed.read_text(), '{"device":{}}')
        self.assertEqual(stat.S_IMODE(allowed.stat().st_mode), 0o644)
        self.assertEqual(direct.read_text(), '{"device":{}}')
        self.assertTrue(all(item.read_text() == "untouched" for item in ignored))
        allowed.parent.rename(self.base / "other")
        self.error("E_PATH", self.c.preview, self.path)
        self.assertFalse(allowed.parent.exists())

    def test_missing_flasher_config_uses_installer_identity(self):
        from lib import config_archive_policy as policy
        with patch.object(policy, "ownership") as lookup:
            policy.new_file(self.root, "/etc/sa02m_flasher.conf")
            lookup.assert_called_once_with(self.root, 0o640, "root", "sa02m-flasher")

    def test_stale_content_or_metadata_or_archive(self):
        profile = self.put("/etc/sa02m_serial_profile.conf", "same")
        self.c.export(self.path)
        other = self.base / "other"
        self.c.export(other)
        self.mqtt.write_text("live")
        expected = self.c.preview(self.path)["preview_id"]
        self.error("E_STALE", self.c.restore, other, expected)
        self.error("E_STALE", self.c.restore, self.path, "")
        profile.chmod(0o600)
        self.error("E_STALE", self.c.restore, self.path, expected)
        fresh = self.c.preview(self.path)["preview_id"]
        self.mqtt.write_text("newer")
        self.error("E_STALE", self.c.restore, self.path, fresh)
        self.assertEqual(self.mqtt.read_text(), "newer")

    def test_tamper_wrong_board_and_missing_or_changed_key(self):
        self.c.export(self.path)
        original = self.path.read_bytes()
        key = self.c.state / "key"
        self.mqtt.write_text("keep")
        for index in (len(archive.MAGIC), len(original) // 2, len(original) - 1):
            broken = bytearray(original)
            broken[index] ^= 1
            self.path.write_bytes(broken)
            with patch.object(archive, "_parse", side_effect=AssertionError):
                self.error("E_AUTH", self.c.preview, self.path)
        self.path.write_bytes(b"old archive")
        self.error("E_FORMAT", self.c.preview, self.path)
        self.path.write_bytes(original)
        self.machine.write_text("b" * 32)
        self.error("E_AUTH", self.c.preview, self.path)
        self.machine.write_text("a" * 32)
        key.write_bytes(os.urandom(32))
        self.error("E_AUTH", self.c.preview, self.path)
        key.unlink()
        self.error("E_AUTH", self.c.preview, self.path)
        self.assertFalse(key.exists())
        self.assertEqual(self.mqtt.read_text(), "keep")

    def test_links_nonregular_and_untrusted_state_rejected(self):
        self.c.export(self.path)
        key = self.c.state / "key"
        key.chmod(0o644)
        self.error("E_PATH", self.c.preview, self.path)
        key.chmod(0o600)
        self.c.state.chmod(0o755)
        self.error("E_PATH", self.c.preview, self.path)
        self.c.state.chmod(0o700)
        self.mqtt.unlink()
        self.mqtt.symlink_to(self.machine)
        self.error("E_PATH", self.c.preview, self.path)
        self.mqtt.unlink()
        os.link(self.machine, self.mqtt)
        self.error("E_PATH", self.c.export, self.base / "new")
        self.mqtt.unlink()
        os.mkfifo(self.mqtt)
        self.error("E_PATH", self.c.preview, self.path)
        self.mqtt.unlink()
        (self.root / "etc/sa02m-alice").symlink_to(self.base)
        self.error("E_PATH", self.c.export, self.base / "new")
        self.assertFalse((self.base / "new").exists())

    def test_untrusted_manifest_rejects_paths_duplicates_modes_trailing_bytes(self):
        doc, _ = self.c._inventory()
        data = self.mqtt.read_bytes()
        def parse(doc, payload):
            raw = archive._json(doc)
            return archive._parse(io.BytesIO(len(raw).to_bytes(4, "big") + raw + payload))
        item = doc["files"][0]
        def altered(**changes):
            return {**doc, "files": [{**item, **changes}]}
        for path in ("/etc/../etc/sa02m_network.conf", "/var/lib/sa02m-stand/keys.json",
                     "/etc/sa02m-device-templates/user/../foo.json", "/etc/ssh/sshd_config"):
            self.error("E_PATH", parse, altered(path=path), data)
        for bad in (altered(mode=0o777), altered(size=-1), altered(size=True),
                    altered(sha256="0" * 64), {**doc, "files": [item, item]}):
            self.error("E_FORMAT", parse, bad, data * 2)
        self.error("E_FORMAT", parse, doc, data + b"extra")
        self.error("E_FORMAT", parse, doc, data[:-1])

    def test_space_archive_size_and_busy_limits(self):
        self.path.touch(0o600)
        self.c.export(self.path)
        self.mqtt.write_text("current")
        expected = self.c.preview(self.path)["preview_id"]
        self.error("E_PATH", self.c.export, self.path)
        fd = os.open(self.c.state, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.error("E_LOCK", self.c.preview, self.path)
        finally:
            os.close(fd)
        with patch.object(archive.shutil, "disk_usage") as usage:
            usage.return_value.free = archive.RESERVE + self.path.stat().st_size
            self.error("E_SPACE", self.c.restore, self.path, expected)
            self.assertFalse(self.c.pending.exists())
        self.assertEqual(self.mqtt.read_text(), "current")
        with self.path.open("wb") as source:
            source.truncate(archive.MAX_ARCHIVE_BYTES + 1)
        self.error("E_LIMIT", self.c.preview, self.path)
        with self.mqtt.open("wb") as source:
            source.truncate(archive.MAX_ARCHIVE_BYTES + 1)
        self.error("E_LIMIT", self.c.export, self.base / "new")

    def test_streaming_large_body_no_full_read(self):
        with self.mqtt.open("wb") as out:
            for i in range(100):
                out.write(bytes([i]) * archive.CHUNK)
        self.c.export(self.path)
        self.mqtt.write_text("live")
        tracemalloc.start()
        try:
            expected = self.c.preview(self.path)["preview_id"]
            self.c.restore(self.path, expected)
            _, peak = tracemalloc.get_traced_memory()
        finally:
            tracemalloc.stop()
        self.assertLess(peak, 2 * 1024 * 1024)
        self.assertEqual(self.mqtt.stat().st_size, 100 * archive.CHUNK)

    def _transaction(self):
        first = self.put("/etc/sa02m-gateway.yaml", "old")
        second = self.put("/etc/sa02m_status_blocks.conf", "old")
        self.c.export(self.path)
        first.unlink()
        self.mqtt.chmod(0o600)
        self.mqtt.write_text("live")
        second.write_text("live")
        return first, second, self.c.preview(self.path)["preview_id"]

    def _fault(self, error):
        replace = self.c._replace
        def replace_once(parent, leaf, staged, expected):
            self.assertTrue((self.c.pending / "journal").is_file())
            if staged.name == "new-2":
                raise error
            replace(parent, leaf, staged, expected)
        return patch.object(self.c, "_replace", side_effect=replace_once)

    def _rolled_back(self, first, second):
        self.assertFalse(first.exists())
        self.assertEqual(self.mqtt.read_text(), "live")
        self.assertEqual(stat.S_IMODE(self.mqtt.stat().st_mode), 0o600)
        self.assertEqual(second.read_text(), "live")
        self.assertEqual(list(self.c.state.iterdir()), [self.c.state / "key"])
        self.assertFalse(self.c.recover())

    def test_io_failure_rolls_back_new_and_existing_files(self):
        first, second, expected = self._transaction()
        with self._fault(OSError(errno.ENOSPC, "synthetic")):
            self.error("E_SPACE", self.c.restore, self.path, expected)
        self._rolled_back(first, second)

    def test_reboot_recovery_after_interruption_is_idempotent(self):
        first, second, expected = self._transaction()
        with self._fault(PowerLoss()), self.assertRaises(PowerLoss):
            self.c.restore(self.path, expected)
        self.assertTrue(first.exists())
        self.assertNotEqual(self.mqtt.read_text(), "live")
        self.c = ConfigArchive(self.root)
        self.error("E_RECOVERY", self.c.preview, self.path)
        with patch.object(archive.os, "unlink", side_effect=PowerLoss), self.assertRaises(PowerLoss):
            self.c.recover()
        self.assertTrue(self.c.recover())
        self._rolled_back(first, second)

    def test_concurrent_update_does_not_get_overwritten_by_recovery(self):
        first, second, expected = self._transaction()
        with self._fault(PowerLoss()), self.assertRaises(PowerLoss):
            self.c.restore(self.path, expected)
        self.mqtt.write_text("newer-change")
        self.error("E_RECOVERY", self.c.recover)
        self.assertTrue(self.c.pending.exists())
        self.assertEqual(self.mqtt.read_text(), "newer-change")
        self.assertEqual(second.read_text(), "live")
        self.assertTrue(first.exists())


if __name__ == "__main__":
    unittest.main()
