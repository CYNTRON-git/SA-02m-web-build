"""Contrast two possible GPIO pin lifetimes in the trusted local harness."""

from pathlib import Path
import subprocess


def main():
    if not __debug__:
        raise SystemExit("Assertions required. Run Python without -O.")
    harness = Path("scripts/dev/test-i2c2-recovery.sh").read_text(encoding="utf-8")
    boundary = "# --- 1. the slave lets go"
    assert harness.count(boundary) == 1
    harness = harness.split(boundary)[0]
    needle = 'drive "$n" 1'
    assert harness.count(needle) == 1

    for mode in ("retain-low", "release-on-exit"):
        extra = '''if [[ "$n" = sda ]]; then level scl > "$S/scl_at_sda_fall"; fi
                    drive "$n" 1'''
        if mode == "release-on-exit":
            extra += '\n                    drive "$n" 0'
        sim = harness.replace(needle, extra) + r'''
run_scenario 3
printf 'rc=%s rises=%s scl_at_master_sda_fall=%s stop=%s\n' "$(final rc)" "$(final rises)" "$(final scl_at_sda_fall)" "$(final stop)"
'''
        result = subprocess.run(
            ["/bin/bash", "/dev/stdin", "etc/sa02m-pre-start.sh"],
            input=sim, text=True, capture_output=True, check=True,
            env={"PATH": "/usr/bin:/bin"}, timeout=10,
        )
        expected = int(mode == "release-on-exit")
        assert not result.stderr, result.stderr
        assert result.stdout.strip() == (
            f"rc=0 rises=4 scl_at_master_sda_fall={expected} stop=1"
        ), result.stdout
        print(mode, result.stdout.strip())
    print("In the second hypothetical model SDA falls with SCL high (extra START). "
          "No measurement of actual pin behavior.")


if __name__ == "__main__":
    main()
