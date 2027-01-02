"""Inject one error at each GPIO call in two successful traces. No hardware."""

from pathlib import Path
import re
import subprocess
import tempfile


STUB = r'''
set -u
PATH=/no-tools
I2C2_SDA_LINE=257
I2C2_SCL_LINE=256
logp() { printf '%s\n' "$*" >> journal; }
step() {
  local n
  n=$(<index)
  printf '%s\n' "$((n+1))" > index
  printf '%s\n' "$1" >> trace
  if [[ "$n" = "$fail" ]]; then
    case "$kind" in
      rc) [[ "$1" = get* ]] && echo 1; return 5 ;;
      empty) return 0 ;;
      noise) echo active; return 0 ;;
      multi) printf '1\n0\n'; return 0 ;;
      low) echo 0; return 0 ;;
    esac
  fi
  if [[ "$1" = get* ]]; then
    if [[ "$1" = get257 && "$n" -lt "$first_high" ]]; then echo 0; else echo 1; fi
  fi
  return 0
}
gpioget() { step "get$2"; }
gpioset() { step "set$2"; }
'''


def run(directory, function, first_high, index=-1, kind="normal"):
    for name, value in (("trace", ""), ("journal", ""), ("index", "0")):
        (directory / name).write_text(value)
    result = subprocess.run(
        ["/bin/bash", "--noprofile", "--norc", "-c",
         STUB + "\n" + function + "\nsa02m_i2c2_gpio_recover"],
        cwd=directory, env=dict(fail=str(index), kind=kind, first_high=str(first_high)),
        timeout=3, capture_output=True, text=True,
    )
    trace = (directory / "trace").read_text().splitlines()
    journal = (directory / "journal").read_text()
    assert not result.stderr and result.returncode == int(index >= 0), (
        index, kind, result, trace, journal
    )
    assert all(op in ("set256=0", "set257=0") for op in trace if op.startswith("set"))
    if index >= 0:
        assert len(trace) > index and journal.strip(), (index, kind, journal)
        assert "released after" not in journal and "STOP" not in journal, (index, kind, journal)
        assert all(op.startswith("get") for op in trace[index + 1:]), (index, kind, trace)
    return trace


def main():
    if not __debug__:
        raise SystemExit("Assertions required. Run Python without -O.")
    source = Path("etc/sa02m-pre-start.sh").read_text(encoding="utf-8")
    functions = re.findall(r"^sa02m_i2c2_gpio_recover\(\) \{.*?^\}", source, re.S | re.M)
    assert len(functions) == 1
    with tempfile.TemporaryDirectory() as tmp:
        directory = Path(tmp)
        for clocks in (0, 9):
            # Each clock takes three GPIO operations after the initial SDA read.
            first_high = 3 * clocks
            trace = run(directory, functions[0], first_high)
            expected = ["get257"]
            if clocks:
                expected += ["set256=0", "get256", "get257"] * clocks
                expected += ["set256=0", "set257=0", "get256", "get257", "get256"]
            else:
                expected += ["get256"]
            assert trace == expected, trace
            count = 0
            for index, op in enumerate(trace):
                kinds = ["rc"]
                if op.startswith("get"):
                    kinds += ["empty", "noise", "multi"]
                if op == "get256" or (clocks and index == len(trace) - 2):
                    kinds += ["low"]
                for kind in kinds:
                    run(directory, functions[0], first_high, index, kind)
                    count += 1
            print(f"PASS clocks={clocks}, {len(trace)} GPIO operations, {count} single faults rejected")


if __name__ == "__main__":
    main()
