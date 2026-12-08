#!/usr/bin/env python3
"""Exercise the actual RTC shell entrypoint with stub writes and GNU timeout.

Run: python3 scripts/dev/test-rtc-sync.py -v
RED: SA02M_RTC_SYNC_SRC=path/to/old.sh python3 scripts/dev/test-rtc-sync.py -v
No real RTC, clock setter, chrony daemon, event socket or backup is used.
"""
from pathlib import Path
import os
import shutil
import subprocess
import tempfile
import time
import unittest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = Path(os.environ.get("SA02M_RTC_SYNC_SRC", ROOT / "etc/sa02m-rtc-sync.sh")).resolve()
BASH = shutil.which("bash")
TOOLS = {name: shutil.which(name) for name in ("awk", "sleep", "timeout")}
VALID = """Reference ID    : C0A87B01 (192.168.123.1)
Stratum         : 3
Ref time (UTC)  : Fri Jan 27 09:49:17 2017
Leap status     : Normal
"""


class RtcSyncTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if not SCRIPT.is_file():
            raise AssertionError(f"missing entrypoint: {SCRIPT}")
        if BASH is None or any(tool is None for tool in TOOLS.values()):
            raise AssertionError("Bash, awk, sleep and GNU timeout are required")

    def execute(
        self, *, tracking=VALID, chrony_rc=0, ntp_delay=0, rtc_rc=0, fake_rc=0,
        rtc_lib="primary", logger_rc=0, omit_chrony=False, omit_timeout=False,
    ):
        with tempfile.TemporaryDirectory(prefix="sa02m-test-rtc-") as raw_dir:
            tmp = Path(raw_dir)
            bin_dir = tmp / "bin"
            bin_dir.mkdir()
            for name, tool in TOOLS.items():
                if name != "timeout" or not omit_timeout:
                    (bin_dir / name).symlink_to(tool)
            calls = tmp / "calls"
            logs = tmp / "logs"
            calls.touch()
            logs.touch()
            # Test-only virtual absolute library names, never touching installed
            # files or changing the shipped source. Every other test uses Bash.
            preload = tmp / "preload.bash"
            preload.write_text(
                r'''function [ {
    if [[ $# == 3 && $1 == -f && $3 == ']' ]]; then
        case "$2" in
            /usr/local/lib/sa02m-lib-rtc.sh) [[ -f "$RTC_TEST_PRIMARY" ]]; return ;;
            /var/www/network_config/cgi-bin/lib_rtc.sh) [[ -f "$RTC_TEST_WEB" ]]; return ;;
        esac
    fi
    builtin [ "$@"
}
function . {
    case "$1" in
        /usr/local/lib/sa02m-lib-rtc.sh) builtin . "$RTC_TEST_PRIMARY" ;;
        /var/www/network_config/cgi-bin/lib_rtc.sh) builtin . "$RTC_TEST_WEB" ;;
        *) return 96 ;;
    esac
}
''',
                encoding="utf-8",
            )
            if rtc_lib in {"primary", "web"}:
                (tmp / rtc_lib).write_text(
                    ("sync_rtc_from_system() {\n"
                     f"    printf '%s\\n' 'rtc {rtc_lib}' >> \"$RTC_TEST_CALLS\"\n"
                     '    return "$RTC_TEST_RTC_RC"\n'
                     "}\n"),
                    encoding="utf-8",
                )
            elif rtc_lib == "broken":
                (tmp / "primary").write_text("return 2\n", encoding="utf-8")
            shims = {
                "logger": (
                    'printf "%s\\n" "$*" >> "$RTC_TEST_LOGS"\n'
                    'exit "$RTC_TEST_LOGGER_RC"\n'
                ),
                "fake-hwclock": (
                    'printf "fake-hwclock %s\\n" "$*" >> "$RTC_TEST_CALLS"\n'
                    '[[ "$*" == save ]] || exit 99\n'
                    'exit "$RTC_TEST_FAKE_RC"\n'
                ),
                "date": 'printf "%s\\n" "2026-12-08 12:00:00 UTC"\n',
            }
            if not omit_chrony:
                shims["chronyc"] = (
                    'printf "chronyc %s\\n" "$*" >> "$RTC_TEST_CALLS"\n'
                    'printf "%s" "$RTC_TEST_TRACKING"\n'
                    'if [[ "$RTC_TEST_NTP_DELAY" != 0 ]]; then exec sleep "$RTC_TEST_NTP_DELAY"; fi\n'
                    'exit "$RTC_TEST_CHRONY_RC"\n'
                )
            for name, body in shims.items():
                file = bin_dir / name
                file.write_text(f"#!{BASH}\n{body}", encoding="utf-8")
                file.chmod(0o700)

            env = {
                "PATH": str(bin_dir), "LC_ALL": "C", "BASH_ENV": str(preload),
                "RTC_TEST_PRIMARY": str(tmp / "primary"), "RTC_TEST_WEB": str(tmp / "web"),
                "RTC_TEST_CALLS": str(calls), "RTC_TEST_LOGS": str(logs),
                "RTC_TEST_TRACKING": tracking, "RTC_TEST_CHRONY_RC": str(chrony_rc),
                "RTC_TEST_NTP_DELAY": str(ntp_delay), "RTC_TEST_RTC_RC": str(rtc_rc),
                "RTC_TEST_FAKE_RC": str(fake_rc), "RTC_TEST_LOGGER_RC": str(logger_rc),
            }
            start = time.monotonic()
            result = subprocess.run(
                [BASH, str(SCRIPT)], cwd=tmp, env=env, check=False,
                text=True, capture_output=True, timeout=9,
            )
            duration = time.monotonic() - start
            return result, calls.read_text().splitlines(), logs.read_text(), duration

    def assert_skip(self, expected, **kwargs):
        result, calls, logs, duration = self.execute(**kwargs)
        self.assertEqual(result.returncode, 0, (logs, result.stderr))
        self.assertFalse(any(call.startswith(("rtc ", "fake-hwclock ")) for call in calls), calls)
        self.assertIn(f"status=skipped reason={expected}", logs)
        self.assertIn("no_clock_write=1", logs)
        return logs, duration

    def test_stratum_zero_leaves_both_copies_untouched(self):
        self.assert_skip(
            "chrony-not-synchronised-or-unrecognised",
            tracking=VALID.replace(": 3\n", ": 0\n").replace(": Normal", ": Not synchronised"),
        )

    def test_not_synchronised_with_stratum_also_skips(self):
        self.assert_skip(
            "chrony-not-synchronised-or-unrecognised",
            tracking=VALID.replace(": Normal", ": Not synchronised"),
        )

    def test_failed_probe_does_not_authorize_even_with_plausible_stdout(self):
        logs, _ = self.assert_skip("chrony-tracking-failed", chrony_rc=1)
        self.assertIn("rc=1 ", logs)

    def test_real_probe_expiration_never_writes(self):
        # A partial GOOD-looking reply before stalling doesn't authorize.
        logs, duration = self.assert_skip("chrony-tracking-failed", ntp_delay=6)
        self.assertIn("rc=124 ", logs)
        self.assertGreaterEqual(duration, 2.8)
        self.assertLess(duration, 5.5)

    def test_missing_tools_are_not_an_implicit_clock_authority(self):
        for missing in ("omit_chrony", "omit_timeout"):
            with self.subTest(missing=missing):
                logs, _ = self.assert_skip("chrony-tracking-failed", **{missing: True})
                self.assertIn("rc=127 ", logs)

    def test_malformed_incomplete_duplicate_or_local_reference_denied(self):
        for label, candidate in {
            "empty": "",
            "truncated": VALID.split("Leap status")[0],
            "stratum only": "Stratum: 3\n",
            "junk stratum": VALID.replace(": 3\n", ": 3 extra\n"),
            "out-of-range stratum": VALID.replace(": 3\n", ": 16\n"),
            "negative stratum": VALID.replace(": 3\n", ": -3\n"),
            "forged leap": VALID.replace(": Normal", ": Normal now"),
            "duplicate stratum": VALID + "Stratum: 3\n",
            "duplicate leap": VALID + "Leap status: Not synchronised\n",
            "duplicate reference": VALID + "Reference ID: ABCD1234\n",
            "bad reference": VALID.replace("C0A87B01 (192.168.123.1)", "C0A87B0W"),
            "zero reference": VALID.replace("C0A87B01 (192.168.123.1)", "00000000 ()"),
            "chrony local mode": VALID.replace("C0A87B01 (192.168.123.1)", "7F7F0101 ()"),
        }.items():
            with self.subTest(fixture=label):
                self.assert_skip("chrony-not-synchronised-or-unrecognised", tracking=candidate)

    def test_synchronised_path_saves_both_once(self):
        result, calls, logs, _ = self.execute()
        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls, ["chronyc -n tracking", "rtc primary", "fake-hwclock save"])
        self.assertIn("status=saved stratum=3 rtc_rc=0 fake_hwclock_rc=0", logs)

    def test_valid_leap_and_ntp_stratum_boundaries(self):
        for value, leap in ((1, "Insert second"), (15, "Delete second"), (9, "Normal")):
            with self.subTest(stratum=value, leap=leap):
                result, calls, logs, _ = self.execute(
                    tracking=VALID.replace(": 3\n", f": {value}\n").replace(": Normal", f": {leap}")
                )
                self.assertEqual(result.returncode, 0)
                self.assertEqual(calls[-2:], ["rtc primary", "fake-hwclock save"])
                self.assertIn(f"status=saved stratum={value} ", logs)

    def test_web_library_used_when_primary_is_absent(self):
        result, calls, logs, _ = self.execute(rtc_lib="web")
        self.assertEqual(result.returncode, 0)
        self.assertEqual(calls[-2:], ["rtc web", "fake-hwclock save"])
        self.assertIn("status=saved ", logs)

    def test_both_fail_with_nonzero_and_distinct_failure_codes(self):
        result, calls, logs, _ = self.execute(rtc_rc=5, fake_rc=8)
        self.assertNotEqual(result.returncode, 0, logs)
        self.assertEqual(calls[-2:], ["rtc primary", "fake-hwclock save"])
        self.assertIn("status=failed stratum=3 rtc_rc=5 fake_hwclock_rc=8", logs)

    def test_one_good_copy_is_degraded_and_other_still_attempted(self):
        for rtc_rc, fake_rc in ((4, 0), (0, 7)):
            with self.subTest(rtc=rtc_rc, fake_hwclock=fake_rc):
                result, calls, logs, _ = self.execute(rtc_rc=rtc_rc, fake_rc=fake_rc)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(calls[-2:], ["rtc primary", "fake-hwclock save"])
                self.assertIn(f"status=degraded stratum=3 rtc_rc={rtc_rc} fake_hwclock_rc={fake_rc}", logs)

    def test_missing_or_broken_optional_library_keeps_fake_backup_path(self):
        for rtc_lib in ("missing", "broken"):
            with self.subTest(library=rtc_lib):
                result, calls, logs, _ = self.execute(rtc_lib=rtc_lib)
                self.assertEqual(result.returncode, 0)
                self.assertEqual(calls, ["chronyc -n tracking", "fake-hwclock save"])
                self.assertIn("status=degraded stratum=3 rtc_rc=127 fake_hwclock_rc=0", logs)

    def test_logger_failure_does_not_hide_outcome(self):
        result, calls, _, _ = self.execute(rtc_rc=5, fake_rc=8, logger_rc=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(calls[-2:], ["rtc primary", "fake-hwclock save"])
        self.assertIn("status=failed stratum=3 rtc_rc=5 fake_hwclock_rc=8", result.stderr)


if __name__ == "__main__":
    unittest.main()
