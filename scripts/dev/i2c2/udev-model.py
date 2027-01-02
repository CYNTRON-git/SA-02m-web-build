"""Model the I2C2 marker race with plain files in a temporary directory."""

from pathlib import Path
import re
import select
import subprocess
import tempfile


FLAG = "/run/sa02m-i2c2-recovered"
PDEV = "1c2b800.i2c"


def model_script():
    helper = Path("etc/sa02m-i2c2-unbind.sh").read_text(encoding="utf-8")
    pre = Path("etc/sa02m-pre-start.sh").read_text(encoding="utf-8")
    callers = re.findall(r"^sa02m_i2c2_recover_and_init\(\) \{.*?^\}", pre, re.M | re.S)
    assert len(callers) == 1
    caller = re.sub(r"^[ \t]*#.*$", "", callers[0], flags=re.M)
    assert (
        caller.index('/unbind"') < caller.index("sa02m_i2c2_gpio_recover || true")
        < caller.index("touch " + FLAG) < caller.index('/bind"')
    )
    print("PASS static pre-start order: unbind -> best-effort GPIO -> marker -> bind")

    # Pause the real helper just past its marker guard and redirect all paths.
    guard = f"[ -f {FLAG} ] && exit 0"
    assert helper.splitlines().count(guard) == 1
    body = helper.replace(guard, guard + '\nprintf "past-guard\\n"\nread -r resume || exit 99')
    body = body.replace("/sys/", '"$ROOT"/sys/').replace("/run/", '"$ROOT"/run/')
    assert not re.search(r'(?<!")/(sys|run)/', body)
    return "logger() { :; }\n" + body


def run(body, root, subsystem, kernel, path, scenario):
    driver = root / "sys/bus/platform/drivers/mv64xxx_i2c"
    driver.mkdir(parents=True)
    (root / "run").mkdir()
    marker = root / FLAG[1:]
    unbind = driver / "unbind"
    unbind.write_text("")
    if scenario == "after":
        marker.touch()
    env = dict(ROOT=str(root), PATH="/usr/bin:/bin", SUBSYSTEM=subsystem, KERNEL=kernel, DEVPATH=path)
    with subprocess.Popen(
        ["/bin/sh", "-c", body], env=env, stdin=subprocess.PIPE,
        stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
    ) as proc:
        try:
            if not select.select([proc.stdout], [], [], 2)[0]:
                raise TimeoutError("No response from simulated udev helper")
            checkpoint = proc.stdout.readline().strip()
            assert checkpoint == ("" if scenario == "after" else "past-guard")
            if scenario == "in-flight":
                marker.touch()
                (driver / "bind").write_text(PDEV)
            out, err = proc.communicate("go\n", timeout=2)
        finally:
            if proc.poll() is None:
                proc.kill()
        assert proc.returncode == 0 and not err, (out, err)
        assert unbind.read_text() == ("" if scenario == "after" else PDEV)
        status = "OBSERVED" if scenario == "in-flight" else "PASS"
        print(status, subsystem, scenario, "unbind write =", unbind.read_text() or "none")


def main():
    if not __debug__:
        raise SystemExit("Assertions required. Run Python without -O.")
    body = model_script()
    device = "/devices/platform/soc/" + PDEV
    for args in (("platform", PDEV, device), ("i2c", "i2c-2", device + "/i2c-2")):
        for scenario in ("before", "after", "in-flight"):
            with tempfile.TemporaryDirectory() as tmp:
                run(body, Path(tmp), *args, scenario)
    print("In-flight = helper passed guard before marker, resumed after mock bind. "
          "No kernel / udev timing measured.")


if __name__ == "__main__":
    main()
