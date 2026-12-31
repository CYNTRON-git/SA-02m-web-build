#!/usr/bin/env python3
"""ExecCondition for optional, memory-intensive services on an SA-02m."""
from pathlib import Path
import re
import sys

MIB = 1024**2
BUDGETS = {"matter": (280, 350), "zjs": (160, 220)}
RESERVE = 64


def check(kind, meminfo, membership, root):
    high, maximum = BUDGETS[kind]
    amount = re.search(r"^MemAvailable:\s+([0-9]+) kB$", meminfo, re.M)
    if not amount or int(amount[1]) < (maximum + RESERVE) * 1024:
        return False
    paths = [line[3:] for line in membership.splitlines() if line.startswith("0::/")]
    if len(paths) != 1 or ".." in Path(paths[0]).parts:
        return False
    cg = root / paths[0].lstrip("/")
    if cg == root or not cg.is_dir():
        return False
    # Refuse an ineffective MemoryMax, even if the config enabled MEMCG.
    return (int((cg / "memory.max").read_text()) == maximum * MIB and
            int((cg / "memory.high").read_text()) == high * MIB)


def single_owner(root, unit):
    # systemd creates RuntimeDirectory before ExecCondition and releases
    # it on stop. In a simultaneous start both conditions may safely fail.
    mine = "sa02m-budget-" + unit
    return (re.fullmatch(r"sa02m-(?:matter|zjs@[0-9a-f]{16})[.]service", unit)
            and (root / mine).is_dir()
            and [p.name for p in root.iterdir() if p.name.startswith("sa02m-budget-")] == [mine])


def main():
    try:
        ok = single_owner(Path("/run"), sys.argv[2]) and check(
                   sys.argv[1], Path("/proc/meminfo").read_text(),
                   Path("/proc/self/cgroup").read_text(), Path("/sys/fs/cgroup"))
    except (OSError, KeyError, IndexError, ValueError):
        ok = False
    if not ok:
        print("SA-02m: check MemAvailable and cgroup v2 memory.high/memory.max", file=sys.stderr)
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
