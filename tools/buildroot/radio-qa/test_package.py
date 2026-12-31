"""Offline validation checks of the artifacts used in the guest."""
import hashlib
import io
from pathlib import Path
import sys
import tarfile
import tempfile
import unittest
from graphlib import CycleError

sys.path.insert(0, str(Path(__file__).resolve().parent))
import run


class Package(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.out = self.root / "staged"
        self.out.mkdir()
        self.release = run.MACHINES["rt"]
        self.prefix = f"lib/modules/{self.release}/"
        self.paths = {"kernel/drivers/usb/test/" + name: [] for name in run.MODULES}
        self.paths["kernel/drivers/usb/test/option.ko"] = ["kernel/drivers/usb/test/usbserial.ko"]
        self.paths["kernel/sound/usb/sample.ko"] = ["kernel/sound/core/dependency.ko"]
        self.paths["kernel/sound/core/dependency.ko"] = []

    def archive(self, filename, files):
        path = self.root / filename
        with tarfile.open(path, "w:gz" if filename.endswith(".gz") else "w:") as archive:
            for key, value in files:
                info = tarfile.TarInfo(key)
                info.size = len(value)
                archive.addfile(info, io.BytesIO(value))
        return path

    def modules(self, all_usb=False, extra=()):
        deps = "".join(k + ": " + " ".join(v) + "\n" for k, v in self.paths.items())
        data = [(self.prefix + k, b"not an ELF") for k in self.paths]
        data.append((self.prefix + "modules.dep", deps.encode()))
        path = self.archive("modules.tar.gz", [*data, *extra])
        return run.modules_for_guest(path, self.release, self.out, all_usb)

    def test_minimal_usb(self):
        names = self.modules()
        self.assertEqual(len(names), 7)
        self.assertLess(names.index("usbserial"), names.index("option"))
        self.assertNotIn("sample", names)

    def test_usb_closure(self):
        names = self.modules(True)
        self.assertEqual(len(names), 9)
        self.assertLess(names.index("dependency"), names.index("sample"))

    def test_bad_path(self):
        self.paths["kernel/drivers/usb/../../other.ko"] = []
        with self.assertRaises(ValueError):
            self.modules(True)

    def test_wrong_profile(self):
        self.prefix = "lib/modules/wrong/"
        with self.assertRaises(ValueError):
            self.modules()

    def test_duplicate(self):
        duplicate = self.prefix + "kernel/drivers/usb/test/option.ko"
        with self.assertRaises(ValueError):
            self.modules(extra=[(duplicate, b"another file")])

    def test_cycle(self):
        self.paths["kernel/drivers/usb/test/usbserial.ko"] = ["kernel/drivers/usb/test/option.ko"]
        with self.assertRaises(CycleError):
            self.modules()

    def test_missing_driver(self):
        del self.paths["kernel/drivers/usb/test/cp210x.ko"]
        with self.assertRaises(ValueError):
            self.modules()

    def runtime(self, entry, extras=()):
        path = self.archive("runtime.tar", [(entry, b"payload"), *extras])
        path.with_suffix(".sha256").write_text(f"{hashlib.sha256(b'payload').hexdigest()}  {entry}\n")
        run.checked_runtime(self.root, self.out, "runtime")

    def test_unexpected_file(self):
        with self.assertRaises(ValueError):
            self.runtime("usr/bin/dbus-send", [("var/tmp/unrelated", b"extra")])

    def test_unsafe_runtime_path(self):
        with self.assertRaises(ValueError):
            self.runtime("lib/../usr/write")

    def test_runtime_digest(self):
        self.runtime("usr/bin/dbus-send")
        self.assertTrue((self.out / "runtime.tar").exists())


class Results(unittest.TestCase):
    def setUp(self):
        self.args = (run.MACHINES["rt"], "a"*40, ["cdc-acm"])
        self.lines = run.required_lines(*self.args, extended=True)
        self.text = "\n".join(sorted(self.lines))

    def test_accepted(self):
        self.assertFalse(run.missing_results(self.text, *self.args, extended=True))

    def test_false_zero_exit(self):
        failed = self.text.replace("result_exit=1 total=5 passed=5 failed=0", "result_exit=0 total=5 passed=0 failed=5")
        self.assertTrue(run.missing_results(failed, *self.args, extended=True))

    def test_both_directions(self):
        for item in ("THREAD_ICMPV6_OK wpan0", "THREAD_ICMPV6_OK wpan1", "HCI_UART_ROUNDTRIP_OK", "UNLOAD_OK cdc_acm"):
            with self.subTest(item=item):
                partial = self.text.replace(item, "absent")
                self.assertTrue(run.missing_results(partial, *self.args, extended=True))

    def test_cgroup_control(self):
        control = run.required_lines(run.CONTROL["rt"], *self.args[1:])
        self.assertIn("CGROUP2_NO_LIMITS_CONTROL", control)
        self.assertNotIn("CGROUP2_LIMITS_OK", control)
        self.assertTrue(run.missing_results("\n".join(control), *self.args))

    def test_no_usb_bus(self):
        low = run.required_lines(*self.args, no_usb_bus=True)
        self.assertNotIn("PASS usb-serial", low)
        self.assertIn("PASS usb-drivers", low)
        self.assertIn("HCI_UART_ROUNDTRIP_OK read-local-version", low)
        self.assertIn("SKIP usb-serial reason=no-emulated-usb-bus", low)
        self.assertTrue(run.missing_results("\n".join(low), *self.args))

    def test_conflicting_results(self):
        for marker in ("FAIL mesh", "RADIO_QEMU_FAILED", "Mesh Crypto functions unavailable"):
            with self.subTest(marker=marker):
                self.assertTrue(run.missing_results(self.text+"\n"+marker, *self.args, extended=True))


class Transcript(unittest.TestCase):
    def setUp(self):
        self.rows = []
        for device in ("wpan0", "wpan1"):
            self.add(device, "version", b"OPENTHREAD/48b630210ceb; POSIX; test\r\n")
            self.add(device, "dataset active -ns", b"Network Key: [Redacted]\r\nPSKc: [Redacted]\r\n")
        self.add("wpan1", "discover", b"| example |\r\n")

    def add(self, device, command, result):
        body = (result + b"Done\r\n").hex()
        self.rows.append(f"THREAD_TRACE {device} {command} hex={body}")

    def test_preserve_crlf(self):
        self.assertIn(b"| example |\r\nDone\r\n", run.cli_transcript("\n".join(self.rows)))

    def test_refuse_unlisted(self):
        self.add("wpan0", "dataset active -x", b"forbidden\r\n")
        with self.assertRaisesRegex(ValueError, "unrecognized"):
            run.cli_transcript("\n".join(self.rows))

    def test_require_redaction(self):
        self.add("wpan0", "dataset active -ns", b"Network Key: [Redacted]\r\nPSKc: invalid\r\n")
        with self.assertRaisesRegex(ValueError, "redaction"):
            run.cli_transcript("\n".join(self.rows))


if __name__ == "__main__":
    unittest.main()
