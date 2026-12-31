#!/usr/bin/env python3
"""Exercise USB lifecycle against real disposable Linux units, never real radio hardware."""
import os
from pathlib import Path
import re
import subprocess
import sys
import tempfile
import time
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "opt/sa02m-radio"))
import manager
from demand import Scheduler, CORE, THREAD, BLUE, targets

ZW = "a"*16
OT = "b"*16
ZJS = "sa02m-zjs@" + ZW + ".service"
RUN = subprocess.run
TEMPLATE = """[Unit]
Description=SA-02m temporary hotplug test double
[Service]
ExecStart=/usr/bin/sleep 240
User=nobody
PrivateNetwork=yes
PrivateDevices=yes
NoNewPrivileges=yes
"""


def system(*args):
    return RUN([manager.SYSTEMCTL, *args], check=True, capture_output=True, text=True, timeout=15).stdout


def identity(unit):
    return system("show", "--value", "--property=InvocationID", unit).strip()


def wait(unit, active):
    for _ in range(40):
        state = system("show", "--value", "--property=ActiveState", unit).strip()
        if state == ("active" if active else "inactive"):
            return
        time.sleep(.15)
    raise RuntimeError("unexpected state " + unit + " " + state)


def exercise(names, directory):
    reverse = {v:k for k,v in names.items()}
    def redirected(argv, **kwargs):
        if argv[0] != manager.SYSTEMCTL:
            raise RuntimeError("unexpected executable")
        if argv[1] == "show":
            offset = 4
        elif argv[1:3] in (["--no-block", "start"], ["--no-block", "stop"]):
            offset = 3
        else:
            raise RuntimeError("unexpected command")
        # Every unit must have an exact temporary mapping. No passthrough.
        mapped = [names[arg] for arg in argv[offset:]]
        result = RUN(argv[:offset] + mapped, **kwargs)
        if result.stdout:
            for name, unit in reverse.items():
                result.stdout = result.stdout.replace("Id="+name+"\n", "Id="+unit+"\n")
        return result

    cfg = dict(zjs=[ZW], thread=OT)
    zw = dict(id=ZW, variant="station", protocol="zwave", stack="zwave", issue="",
              generation="1", port="ttyUSB0", resource="x", persistent=True)
    ot = dict(zw, id=OT, stack="otrcp", protocol="thread", resource="y", port="ttyUSB1")
    ble = dict(zw, id="c"*16, variant="bt500", protocol="ble", stack="bluez", resource="z", port="hci1")
    rows = [zw, ot, ble]
    actions = []
    clock = Scheduler()

    def tick(t, devices):
        wanted = targets(devices, cfg)
        active = manager.snapshot(wanted | clock.units.keys())
        if manager.reconcile(clock, t, wanted, active, manager.endpoints(devices, cfg)):
            actions.append(t)

    with patch.object(manager, "OWNERS", directory/"claims.json"), patch.object(
            manager.subprocess, "run", side_effect=redirected):
        tick(0, [])
        tick(1, rows)
        tick(2, rows)
        assert not actions
        tick(3, rows)
        for name in names.values():
            wait(name, True)
        initial = {unit:identity(name) for unit,name in names.items()}
        assert all(re.fullmatch("[a-f0-9]{32}", v) for v in initial.values())
        tick(4, rows)
        tick(5, [zw, ble])
        tick(14, rows)
        tick(17, rows)
        assert actions == [3]
        tick(18, [zw, ble])
        tick(30, [zw, ble])
        wait(names[THREAD], False)
        tick(31, [zw, ble])
        tick(33, rows)
        tick(35, rows)
        wait(names[THREAD], True)
        assert initial[THREAD] != identity(names[THREAD])
        for key in (CORE, ZJS, BLUE):
            assert identity(names[key]) == initial[key]
        tick(36, rows)
        rows[0] = dict(zw, generation="9", port="ttyUSB5")
        tick(37, rows)
        tick(39, rows)
        wait(names[ZJS], False)
        tick(40, rows)
        tick(42, rows)
        wait(names[ZJS], True)
        assert identity(names[ZJS]) != initial[ZJS]
        assert identity(names[BLUE]) == initial[BLUE]
        assert identity(names[CORE]) == initial[CORE]
        tick(43, rows)
        tick(45, [])
        tick(57, [])
        for name in names.values():
            wait(name, False)
        tick(58, [])
        assert not clock.units and actions == [3,30,35,39,42,57]
    print("PASS real systemd, simulated USB, virtual clock, 4 temporary units, 0 global restarts")


def main():
    if os.geteuid() or not __debug__ or sys.argv[1:] != ["--temporary-units"]:
        raise SystemExit("Linux QA stand only. Use --temporary-units as root.")
    prefix = "sa02m-radio-test-" + os.urandom(6).hex()
    names = {k:prefix+"-"+str(i)+".service" for i,k in enumerate((CORE, ZJS, BLUE, THREAD))}
    units = []
    try:
        for name in names.values():
            file = Path("/run/systemd/system") / name
            with file.open("x") as f:
                units.append(file)
                f.write(TEMPLATE)
        system("daemon-reload")
        with tempfile.TemporaryDirectory(prefix=prefix) as folder:
            exercise(names, Path(folder))
    finally:
        if units:
            system("stop", *(f.name for f in units))
            for file in units:
                file.unlink()
            system("daemon-reload")
            print("removed temporary units",prefix)


if __name__ == "__main__":
    main()
