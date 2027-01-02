"""PMG24 maintenance invariants. No physical ports or network accesses."""
import errno
import hashlib
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import AsyncMock, Mock, patch

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "opt" / "sa02m-radio"))
import discovery
import pmg24
import pmg24_worker as worker

ROW = dict(variant="sonoff", protocol="zigbee", stack="ember", driver="cp210x",
           name="SONOFF Dongle Plus MG24", persistent=True, generation="23",
           resource="bb" * 8, id="ab" * 8, port="ttyUSB0", issue="")
BOOT = dict(role="bootloader", version="2.2.1", baud=115200)
FIRMWARE = dict(role="thread", version="2.4.4", baud=460800)
READBACK = dict(FIRMWARE, version="2.4.4.0")


class Catalog(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = Path(folder.name)

    def test_snapshot(self):
        images = pmg24.catalog()
        self.assertEqual(len(images), 17)
        self.assertEqual(len(set(row["sha256"] for row in images)), 17)
        self.assertEqual(sum(item["factory"] for item in images), 1)
        self.assertEqual(max(r["size"] for r in images), 337096)
        self.assertEqual({r["baud"] for r in images if r["role"] == "thread"}, {115200, 460800})
        self.assertEqual({r["role"] for r in images}, {"ember", "thread", "multipan", "router"})
        self.assertEqual({(r["role"], r["baud"]) for r in images} - set(worker.METHODS), set())
        for row in images:
            self.assertRegex(row["sha256"], "^[a-f0-9]{64}$")
            self.assertTrue(row["name"].endswith(f'_{row["version"]}_{row["baud"]}.gbl'))
        images[0]["size"] = 0
        self.assertGreater(pmg24.catalog()[0]["size"], 0)

    def test_catalog_not_trusted_on_mutation(self):
        (self.folder / "pmg24.lock").write_text("[]")
        with patch.object(pmg24, "BASE", self.folder):
            self.assertFalse(pmg24.available())
            with self.assertRaisesRegex(pmg24.Error, "unavailable"):
                pmg24.catalog()

    def test_regular_file_by_content_only(self):
        data = b"fixture"
        gbl = self.folder / "renamed.bin"
        gbl.write_bytes(data)
        item = dict(FIRMWARE, sha256=hashlib.sha256(data).hexdigest(), size=len(data))
        with patch.object(pmg24, "catalog", return_value=[item]):
            self.assertEqual(pmg24.identify(data), item)
            self.assertEqual(pmg24.identify(gbl), item)
            gbl.write_bytes(data[:-1] + b"!")
            with self.assertRaisesRegex(pmg24.Error, "image"):
                pmg24.identify(gbl)
            gbl.write_bytes(data)
            link = self.folder / "reference"
            link.symlink_to(gbl)
            with self.assertRaisesRegex(pmg24.Error, "image"):
                pmg24.identify(link)
            (self.folder / "hardlink").hardlink_to(gbl)
            with self.assertRaisesRegex(pmg24.Error, "image"):
                pmg24.identify(gbl)

    def test_refuse_before_uart(self):
        with patch.object(pmg24, "_binding") as ticket, patch.object(subprocess, "run") as spawn:
            for data in (b"", b"x" * (pmg24.MAX_IMAGE + 1), self.folder,
                         self.folder / "missing.gbl", pmg24.catalog()[0]["name"], b"\xeb\x17\xa6\x03"):
                with self.subTest(data=str(type(data))), self.assertRaisesRegex(pmg24.Error, "image"):
                    pmg24.flash("ttyUSB0", data, "a" * 64)
            with patch.object(pmg24, "identify", return_value=dict(FIRMWARE, sha256="b"*64)):
                with self.assertRaisesRegex(pmg24.Error, "image"):
                    pmg24.flash("ttyUSB0", b"ok", "a" * 64)
            ticket.assert_not_called()
            spawn.assert_not_called()

    def test_worker_ticket_image_attestation(self):
        with patch.object(pmg24, "_binding", return_value={"path": "/dev/ttyUSB1"}), \
                patch.object(pmg24, "available", return_value=True), \
                patch.object(subprocess, "run") as spawn:
            reply = dict(READBACK, ok=True)
            spawn.return_value = SimpleNamespace(returncode=0, stdout=json.dumps(reply).encode())
            self.assertEqual(pmg24.probe("ttyUSB1"), READBACK)
            self.assertEqual(spawn.call_args.args[0][1], "-IB")
            self.assertEqual(spawn.call_args.kwargs["timeout"], 90)
            self.assertNotIn("shell", spawn.call_args.kwargs)
            self.assertNotIn("PYTHONPATH", spawn.call_args.kwargs["env"])
            spawn.side_effect = subprocess.TimeoutExpired("ignored", 90)
            with self.assertRaisesRegex(pmg24.Error, "timeout"):
                pmg24.probe("ttyUSB1")
            self.assertEqual(spawn.call_count, 2)

    def test_worker_self_contained(self):
        with patch.object(pmg24, "_binding", return_value={"path": "/dev/ttyUSB1"}), \
                patch.object(pmg24, "available", return_value=True), patch.object(subprocess, "run") as spawn:
            for response in (b"{" , b"[]", b'{"ok":true}', b"1"*520,
                             b'{"ok":false,"error":"secret stack trace"}'):
                spawn.return_value = SimpleNamespace(returncode=0, stdout=response)
                with self.assertRaises(pmg24.Error) as err:
                    pmg24.probe("ttyUSB1")
                self.assertIn(err.exception.code, pmg24.ERRORS)
                self.assertNotIn("secret", str(err.exception))


class Identity(unittest.TestCase):
    def setUp(self):
        dev = SimpleNamespace(st_mode=stat.S_IFCHR, st_ino=22, st_rdev=25)
        for p in (patch.object(pmg24.os, "lstat", return_value=dev),
                  patch.object(discovery, "scan", return_value=[ROW])):
            self.addCleanup(p.stop)
            p.start()

    def test_usb_identity(self):
        self.assertEqual(pmg24._binding("ttyUSB0", ROW)["id"], ROW["id"])
        self.assertEqual(pmg24._binding("/dev/ttyUSB0", ROW)["generation"], "23")
        for key, value in (("generation", "24"), ("resource", "ff"*8), ("port", "ttyUSB4")):
            with self.assertRaisesRegex(pmg24.Error, "changed"):
                pmg24._binding("/dev/ttyUSB0", dict(ROW, **{key: value}))
        with self.assertRaisesRegex(pmg24.Error, "changed"):
            worker._check(dict(pmg24._binding("ttyUSB0"), inode=23))

    def test_never_probe_network_other_tty_or_ambiguous_device(self):
        for port in ("socket://example.com:8888", "/dev/ttyACM2", "/dev/ttyS0", "../../dev/ttyUSB0",
                     "/dev/ttyUSB1", "/dev/pts/0", "/proc/self/fd/0", "ttyUSB1;foo", "/dev/ttyUSB2"):
            with self.subTest(port=port), self.assertRaisesRegex(pmg24.Error, "identity"):
                pmg24.probe(port)
        for rows in ([], [ROW, ROW], [dict(ROW, issue="busy")], [dict(ROW, name="Generic CP210x")],
                     [dict(ROW, persistent=False)], [dict(ROW, generation="")]):
            with patch.object(discovery, "scan", return_value=rows):
                with self.assertRaisesRegex(pmg24.Error, "identity"):
                    pmg24.probe("ttyUSB0")

    def test_identity_after_subprocess(self):
        reply = SimpleNamespace(returncode=0, stdout=json.dumps(dict(READBACK, ok=True)).encode())
        with patch.object(pmg24, "available", return_value=True), \
                patch.object(subprocess, "run", return_value=reply), \
                patch.object(discovery, "scan", side_effect=[[ROW], [dict(ROW, generation="24")]]):
            with self.assertRaisesRegex(pmg24.Error, "changed"):
                pmg24.probe("ttyUSB0")


class Wire(unittest.IsolatedAsyncioTestCase):
    def test_application_versions(self):
        for raw, parsed in (("SL-OPENTHREAD/2.4.4.0_GitHub-abcdef; EFR32", "2.4.4.0"),
                            ("7.4.5.0 build 123", "7.4.5.0"), ("2.02.01", "2.2.1"),
                            ("4.6.0-20261201", "4.6.0")):
            self.assertEqual(worker._version(raw), parsed)
        for text in ("2.4.4e", "2", None, "abc", "1.2.3.4.5", "<svg/>"):
            with self.assertRaisesRegex(pmg24.Error, "unrecognized"):
                worker._version(text)
        for wrong in (dict(READBACK, role="router"), dict(READBACK, baud=115200),
                      dict(READBACK, version="2.4.41")):
            with self.assertRaisesRegex(pmg24.Error, "verify"):
                worker._verified(wrong, FIRMWARE)

    def setUp(self):
        self.app = Mock()
        self.app.inspect = AsyncMock(return_value=BOOT)
        self.app.enter_bootloader = AsyncMock()
        self.app.flash_firmware = AsyncMock()
        self.guard = Mock()
        self.backend = Mock(return_value=self.app)
        for p in (patch.object(worker, "_backend", return_value=self.backend),
                  patch.object(worker.asyncio, "sleep", new_callable=AsyncMock)):
            self.addCleanup(p.stop)
            p.start()

    async def test_probe_full_search_without_write(self):
        self.app.inspect.side_effect = [TimeoutError for _ in worker.METHODS]
        with self.assertRaisesRegex(pmg24.Error, "unrecognized"):
            await worker._job("fixture", self.guard, None)
        self.assertEqual(self.app.inspect.await_count, len(worker.METHODS))
        self.app.flash_firmware.assert_not_called()
        self.app.enter_bootloader.assert_not_called()

    async def test_probe_busy(self):
        self.app.inspect.side_effect = OSError(errno.EBUSY, "occupied")
        with self.assertRaisesRegex(pmg24.Error, "busy"):
            await worker._job("fixture", self.guard, None)
        self.app.enter_bootloader.assert_not_called()

    async def test_require_same_previous_firmware(self):
        with self.assertRaisesRegex(pmg24.Error, "changed"):
            await worker._job("fixture", self.guard, dict(BOOT, version="2.2.0"), FIRMWARE, object())
        self.app.enter_bootloader.assert_not_called()

    async def test_no_flash_after_unplug(self):
        self.guard.side_effect = [None, None, None, pmg24.Error("changed")]
        with self.assertRaisesRegex(pmg24.Error, "changed"):
            await worker._job("fixture", self.guard, BOOT, FIRMWARE, object())
        self.app.flash_firmware.assert_not_called()

    async def test_flash_once_then_require_fresh_read(self):
        self.app.inspect.side_effect = [BOOT, TimeoutError, READBACK]
        result = await worker._job("fixture", self.guard, BOOT, FIRMWARE, object())
        self.assertEqual(result, READBACK)
        self.app.flash_firmware.assert_awaited_once()
        self.assertEqual(self.app.inspect.call_args.args, ("thread", 460800))

    async def test_no_replay_after_write_failure(self):
        self.app.flash_firmware.side_effect = RuntimeError("upload refused")
        with self.assertRaisesRegex(pmg24.Error, "write"):
            await worker._job("fixture", self.guard, BOOT, FIRMWARE, object())
        self.app.flash_firmware.assert_awaited_once()
        self.app.inspect.assert_awaited_once()

    async def test_bad_readback_fails(self):
        for reading in (BOOT, dict(READBACK, version="2.4.5"), dict(READBACK, baud=921600)):
            self.app.inspect.side_effect = [BOOT, reading]
            with self.assertRaisesRegex(pmg24.Error, "verify"):
                await worker._job("fixture", self.guard, BOOT, FIRMWARE, object())


class TransferChecks(unittest.IsolatedAsyncioTestCase):
    def test_real_node_required_for_each_block(self):
        ticket = dict(path="/dev/ttyUSB4",inode=34,rdev=423)
        for changed in (dict(st_ino=35),dict(st_rdev=424),dict(st_mode=stat.S_IFLNK)):
            values = dict(st_ino=34,st_rdev=423,st_mode=stat.S_IFCHR)
            values.update(changed)
            with patch.object(worker.os, "lstat", return_value=SimpleNamespace(**values)):
                with self.assertRaisesRegex(pmg24.Error, "changed"):
                    worker._same_tty(ticket)
        with patch.object(worker.os, "lstat", side_effect=FileNotFoundError):
            with self.assertRaisesRegex(pmg24.Error, "changed"):
                worker._same_tty(ticket)

    async def test_upload_and_run_commands_recheck_the_radio(self):
        class Backend:
            upload_firmware = AsyncMock()
            send_data = Mock()

        class Guard(worker._BoundTransfer, Backend):
            verify_radio = Mock(side_effect=pmg24.Error("changed"))

        bound = Guard()
        with self.assertRaisesRegex(pmg24.Error, "changed"):
            await bound.upload_firmware(b"never-sent")
        for command in (b"1",b"2",b"3",b"\n"):
            with self.assertRaisesRegex(pmg24.Error, "changed"):
                bound.send_data(command)
        Backend.upload_firmware.assert_not_awaited()
        Backend.send_data.assert_not_called()

    def test_nak_or_timeout_cannot_resend_to_changed_port(self):
        class Backend:
            _xmodem_send_chunk_or_eot = Mock()
            _xmodem_abort = Mock()

        class Guard(worker._BoundTransfer, Backend):
            verify_frame = Mock(side_effect=[None, pmg24.Error("changed")])

        bound = Guard()
        bound._xmodem_send_chunk_or_eot()
        bound._xmodem_send_chunk_or_eot()
        Backend._xmodem_send_chunk_or_eot.assert_called_once()
        self.assertEqual(Backend._xmodem_abort.call_args.args[0].code, "changed")


class FlashBoundary(unittest.TestCase):
    def test_different_logical_radio_cannot_claim_a_known_uart(self):
        dev = SimpleNamespace(st_mode=stat.S_IFCHR, st_ino=22, st_rdev=25)
        with patch.object(pmg24.os, "lstat", return_value=dev), \
                patch.object(discovery, "scan", return_value=[ROW]), \
                self.assertRaisesRegex(pmg24.Error, "changed"):
            pmg24._binding(ROW["port"], dict(ROW,id="0"*16))

    def test_no_write_without_both_current_physical_and_firmware_identity(self):
        target = dict(FIRMWARE, sha256="a"*64)
        with patch.object(pmg24, "identify", return_value=target), \
                patch.object(pmg24, "_invoke") as invoke:
            for params in ({}, dict(before=BOOT), dict(identity=ROW)):
                with self.subTest(params=params), self.assertRaisesRegex(pmg24.Error,"identity"):
                    pmg24.flash(ROW["port"], b"fixture", target["sha256"], **params)
            invoke.assert_not_called()

    def test_worker_result_independently_verified(self):
        target = dict(FIRMWARE, sha256="a"*64)
        with patch.object(pmg24, "identify", return_value=target), \
                patch.object(pmg24, "_binding", return_value={}), \
                patch.object(pmg24, "_invoke") as invoke:
            for result in (None, {}, dict(READBACK,role="ember"), dict(READBACK,version="2.4.40"),
                           dict(READBACK,baud=115200), dict(READBACK,version="2.4")):
                invoke.return_value = result
                with self.subTest(result=result), self.assertRaisesRegex(pmg24.Error,"verify"):
                    pmg24.flash(ROW["port"], b"fixture", target["sha256"], before=BOOT,identity=ROW)
            invoke.return_value = dict(READBACK,other="not returned")
            self.assertEqual(pmg24.flash(ROW["port"], b"fixture", target["sha256"],
                                         before=BOOT,identity=ROW), READBACK)
