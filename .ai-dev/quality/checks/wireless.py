#!/usr/bin/env python3
# comment-mutation-proof-exempt: runs real unittest suites, daemon APIs on private D-Bus and isolated ZBOSS startup, not source matching.
"""Run a wireless QA group without allowing an empty suite or suppressed subtest."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[3]
GROUPS = {
    "radio": "tests/radio",
    "wifi5": "tests/wifi5",
    "wifi5-kernel": "tools/buildroot/wifi5",
    "lts-kernel": "tools/buildroot/radio-lts",
    "thread-host": "tools/buildroot/radio-lts/thread",
    "kernel-qa": "tools/buildroot/radio-qa",
}


def check_radio():
    if sys.platform != "linux" or not shutil.which("dbus-daemon") or not os.getenv("SA02M_ZBOSS_TEST_PATH"):
        print("Radio integration requires Linux, dbus-daemon and the separate CI ZBOSS wheels.", file=sys.stderr)
        return 77
    with tempfile.TemporaryDirectory(prefix="sa-zboss-") as dirname:
        work = Path(dirname)
        for source in (ROOT / "opt/sa02m-radio").glob("*.py"):
            shutil.copyfile(source, work / source.name)
        (work / "vendor").mkdir()
        path = Path(os.environ["SA02M_ZBOSS_TEST_PATH"]).resolve(strict=True)
        (work / "vendor/zboss").symlink_to(path, target_is_directory=True)
        result = subprocess.run([sys.executable, "-IB", str(work / "zboss_worker.py"), "--verify"],
                                cwd=work, capture_output=True, text=True, timeout=30, check=True)
        if json.loads(result.stdout).get("ok") is not True:
            return 1
    # test_mesh_bus.py has a separate disposable root-container contract.
    subprocess.run([sys.executable, "-IB", str(ROOT / "tests/radio/ble_dbus_smoke.py")],
                   timeout=40, check=True)
    return 0


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("group", choices=GROUPS)
    group = parser.parse_args().group
    if not __debug__:
        return 1
    if group == "radio":
        status = check_radio()
        if status:
            return status
    suite = unittest.defaultTestLoader.discover(str(ROOT / GROUPS[group]))
    result = unittest.TextTestRunner(verbosity=1).run(suite)
    return int(not result.wasSuccessful() or not result.testsRun or bool(result.skipped))


if __name__ == "__main__":
    status = main()
    if status == 77:
        sys.exit(77)
    if status != 0:
        sys.exit(1)
