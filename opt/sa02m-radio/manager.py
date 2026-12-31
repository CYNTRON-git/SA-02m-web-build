#!/usr/bin/python3.12 -IB
"""Reconcile only the installed, authorized services for live USB endpoints."""
import json
import os
from pathlib import Path
import pwd
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from demand import BLUE, CORE, PROXY, THREAD, UID, Entry, Scheduler, allowed, policy, read_doc, targets
from discovery import scan

RUN = Path("/run/sa02m-radio-manager")
REQUEST = Path("/run/sa02m-radio/requested.json")
OWNERS = RUN / "owners.json"
SYSTEMCTL = "/usr/bin/systemctl"
PREFIX = "/etc/systemd/system/"
ZCONF = Path("/etc/sa02m-zwave-js")
ZKEY = Path("/etc/sa02m-zjs-secrets")
MATTER = Path("/etc/sa02m-matter.json")
RETRY = (OSError, ValueError, KeyError, RecursionError, TypeError)


def selected():
    try:
        # Only requests from the unprivileged panel. No unit names, paths,
        # serial options or environment variables come from this file.
        return read_doc(REQUEST, pwd.getpwnam("sa02m-radio").pw_uid)
    except RETRY:
        return {}


def configuration(rows):
    cfg = policy()
    request = selected()
    if "all" in cfg.get("disabled", []):
        return cfg
    cfg["zjs"] = [r["id"] for r in rows if r["protocol"] == "zwave" and UID.fullmatch(r["id"])
                  and (ZCONF / (r["id"] + ".json")).is_file()
                  and (ZKEY / (r["id"] + ".json")).is_file()]
    # The launchers revalidate the adapter, config, rights and live owner.
    try:
        thread = read_doc(Path("/etc/sa02m-thread.json"))["id"]
        if thread == request.get("thread") and Path("/dev/net/tun").exists():
            cfg["thread"] = thread
    except RETRY:
        pass
    # An external mesh daemon is never assigned on the original rc6 kernel.
    if not os.uname().release.startswith("6.1.0-rc6"):
        cfg["mesh"] = request.get("mesh", "")
    if not MATTER.is_file():
        cfg.pop("matter", None)
    return cfg


def endpoints(rows, cfg):
    bound = {}
    for row in rows:
        uid = row["id"]
        if row["issue"] or not UID.fullmatch(uid):
            continue
        if row["protocol"] == "zwave":
            unit = f"sa02m-zjs@{uid}.service"
        elif row["protocol"] == "mesh":
            unit = f"sa02m-mesh@{uid}.service"
        elif row["protocol"] == "thread" and cfg.get("thread") == uid:
            unit = THREAD
        else:
            continue
        bound[unit] = uid + "/" + row["generation"] + "/" + row["port"]
    return bound


def desired():
    rows = scan()
    cfg = configuration(rows)
    result = targets(rows, cfg)
    # An explicitly configured external Matter controller is independent
    # of USB. Never try to start a local server in that configuration.
    if MATTER.is_file() and not cfg.get("matter") and not (
            {"matter", "all"} & set(cfg.get("disabled", []))):
        result.add(CORE)
    if BLUE in result and not Path("/lib/systemd/system/bluetooth.service").is_file():
        result.remove(BLUE)
    for name in result.copy():
        if name in (CORE, BLUE):
            continue
        template = name.split("@")[0] + "@.service" if "@" in name else name
        if not Path(PREFIX + template).is_file():
            result.discard(name)
    return result, endpoints(rows, cfg)


def snapshot(units):
    if not units:
        return set()
    if not all(allowed(name) for name in units):
        raise ValueError("unexpected unit")
    run = subprocess.run([SYSTEMCTL, "show", "-p", "Id,ActiveState", *sorted(units)],
                         stdout=subprocess.PIPE, check=True, text=True, timeout=6)
    active = set()
    seen = set()
    for group in run.stdout.strip().split("\n\n"):
        values = dict(line.split("=", 1) for line in group.splitlines() if "=" in line)
        name = values["Id"]
        seen.add(name)
        if values["ActiveState"] not in ("inactive", "failed"):
            active.add(name)
    if seen != set(units):
        raise ValueError("incomplete unit status")
    return active


def control(op, unit):
    if op not in ("start", "stop") or not allowed(unit):
        raise ValueError("unexpected action")
    try:
        # Recheck immediately before claiming. Do not adopt a pre-existing
        # Bluetooth daemon or a manually started service.
        if op == "start" and snapshot({unit}):
            return False
        subprocess.run([SYSTEMCTL, "--no-block", op, unit], timeout=6, check=True)
        print(f"{op} {unit}", flush=True)
        return True
    except (OSError, ValueError, subprocess.SubprocessError, KeyError):
        print(f"could not queue {op} {unit}", file=sys.stderr, flush=True)
        return False


def restore():
    scheduler = Scheduler()
    try:
        for key, endpoint in read_doc(OWNERS, limit=65536).items():
            if allowed(key) and isinstance(endpoint, str):
                scheduler.units[key] = Entry(False, time.monotonic(), True, endpoint=endpoint)
    except RETRY:
        pass
    return scheduler


def owners(clock):
    return {u: state.endpoint for u, state in clock.units.items() if state.owned}


def rebinding(clock, now, wanted, active, endpoints):
    # BlueZ handles hci additions itself. Only a daemon pinned to an old
    # USB generation needs replacing. First wait for stable new identity,
    # then wait for full release before attaching it again.
    for unit, state in clock.units.items():
        if not state.owned or not state.endpoint:
            continue
        if state.replacing:
            if unit in active:
                wanted.discard(unit)
                continue
            state.owned = state.replacing = False
            state.endpoint = state.observed = ""
            state.ready = None
            state.retry = state.stop_after = 0
            state.delay = 8
        observed = endpoints.get(unit, "")
        if unit not in wanted or unit not in active or not observed or observed == state.endpoint:
            state.observed = ""
        elif observed != state.observed:
            state.observed, state.changed_at = observed, now
        elif now - state.changed_at >= 2:
            state.replacing = True
            state.demand = False
            state.since = now - 12
            wanted.discard(unit)


def reconcile(clock, now, wanted, active, bindings=None):
    old = owners(clock)
    wanted = set(wanted)
    bindings = bindings or {}
    rebinding(clock, now, wanted, active, bindings)
    # Give a dedicated daemon time to release the shared controller before
    # switching between LE and Mesh. Other HCI radios retain their owner.
    mesh = {k for k in active if k.startswith("sa02m-mesh@")}
    if BLUE in active and BLUE not in wanted:
        wanted = {k for k in wanted if not k.startswith("sa02m-mesh@")}
    if mesh - wanted and not any(k.startswith("sa02m-mesh@") for k in wanted):
        wanted = wanted - {BLUE} if BLUE not in active else wanted
    actions = clock.tick(now, wanted, active)
    for op, unit in actions:
        queued = control(op, unit)
        if op == "start":
            clock.units[unit].owned = queued
            clock.units[unit].endpoint = bindings.get(unit, "") if queued else ""
    new = owners(clock)
    if new != old:
        tmp = OWNERS.with_suffix(".tmp")
        tmp.write_text(json.dumps(new, sort_keys=True))
        tmp.replace(OWNERS)
    return bool(actions)


def run():
    clock = restore()
    last, check_at, active = None, 0, set()
    while True:
        try:
            now = time.monotonic()
            wanted, bindings = desired()
            if not wanted and not clock.units:
                return
            if last != wanted or now >= check_at:
                active = snapshot(clock.units.keys() | wanted)
                check_at = now + 10
                last = wanted
            if reconcile(clock, now, wanted, active, bindings):
                check_at = 0
            if not wanted and not clock.units:
                return
        except (OSError, ValueError, KeyError, subprocess.SubprocessError) as err:
            # A failed enumeration or systemd query is not an unplug event.
            print("radio status unavailable", type(err).__name__, file=sys.stderr, flush=True)
            time.sleep(5)
        time.sleep(1)


if __name__ == "__main__":
    run()
