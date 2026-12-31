"""USB demand and bounded unit reconciliation. No I/O or policy in the scheduler."""
from dataclasses import dataclass
import json
import os
from pathlib import Path
import re
import stat

CORE = "sa02m-radio.service"
BLUE = "bluetooth.service"
THREAD = "sa02m-thread.service"
PROXY = "sa02m-matter-proxy.socket"
UID = re.compile(r"[0-9a-f]{16}")
INSTANCE = re.compile(r"sa02m-(?:zjs|mesh)@[0-9a-f]{16}[.]service")
POLICY = Path("/etc/sa02m-radio-policy.json")
PROTOCOLS = {"all", "zigbee", "zwave", "ble", "mesh", "thread", "matter", "usb"}


def allowed(unit):
    return unit in (CORE, BLUE, THREAD, PROXY) or bool(INSTANCE.fullmatch(unit))


def unique(pairs):
    data = dict(pairs)
    if len(data) != len(pairs):
        raise ValueError("duplicate field")
    return data


def read_doc(path, owner=0, limit=4096):
    with os.fdopen(os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        st = os.fstat(f.fileno())
        if (not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or st.st_uid != owner
                or st.st_mode & 0o022 or st.st_size > limit):
            raise ValueError("document permissions or size")
        doc = json.loads(f.read(limit+1).decode(), object_pairs_hook=unique)
        if type(doc) is not dict:
            raise ValueError("expected object")
        return doc


def policy():
    try:
        data = read_doc(POLICY)
        disabled = data.get("disabled", [])
        if (data.keys() - {"disabled", "matter"} or type(disabled) is not list
                or any(type(k) is not str or k not in PROTOCOLS for k in disabled)
                or data.get("matter", "") not in ("", "thread", "network")):
            raise ValueError("invalid radio policy")
        return data
    except FileNotFoundError:
        return {}
    except (OSError, ValueError, RecursionError):
        return {"disabled": ["all"]}


def visible(rows, cfg):
    blocked = cfg.get("disabled", [])
    return [r for r in rows if "all" not in blocked and r["protocol"] not in blocked]


def targets(rows, cfg):
    rows = visible(rows, cfg)
    wanted = {CORE} if rows else set()
    usable = [r for r in rows if r.get("port") and not r.get("issue")
              and UID.fullmatch(r["id"])]
    dedicated = {r["resource"] for r in usable
                 if r["protocol"] == "mesh" and r["id"] == cfg.get("mesh")}
    for row in usable:
        proto, uid = row["protocol"], row["id"]
        if proto == "zwave" and row["persistent"] and uid in cfg.get("zjs", ()):
            wanted.add(f"sa02m-zjs@{uid}.service")
        if proto == "ble" and row["resource"] not in dedicated:
            wanted.add(BLUE)
        if proto == "mesh" and uid == cfg.get("mesh"):
            wanted.add(f"sa02m-mesh@{uid}.service")
        if proto == "thread" and row["stack"] == "otrcp" and uid == cfg.get("thread"):
            wanted.add(THREAD)
    if ("matter" not in cfg.get("disabled", []) and "all" not in cfg.get("disabled", [])
            and (cfg.get("matter") == "network" or cfg.get("matter") == "thread" and THREAD in wanted)):
        wanted.update((CORE, PROXY))
    return wanted


@dataclass
class Entry:
    demand: bool
    since: float
    owned: bool = False
    ready: float | None = None
    retry: float = 0
    delay: int = 8
    stop_after: float = 0
    endpoint: str = ""
    observed: str = ""
    changed_at: float = 0.0
    replacing: bool = False


class Scheduler:
    """No unit is stopped unless this manager claimed its start. Never restart a group."""
    def __init__(self):
        self.units = {}

    def tick(self, now, wanted, active):
        actions = []
        for unit in sorted(self.units.keys() | wanted):
            if not allowed(unit):
                continue
            need = unit in wanted
            rec = self.units.setdefault(unit, Entry(need, now))
            if rec.demand != need:
                rec.demand, rec.since = need, now
            if unit not in active:
                rec.ready = None
            elif rec.ready is None:
                rec.ready = now
            elif now - rec.ready >= 60:
                rec.retry, rec.delay = 0, 8
            if need:
                if unit not in active and now - rec.since >= 2 and now >= rec.retry:
                    actions.append(("start", unit))
                    rec.owned = True
                    rec.retry = now + rec.delay
                    rec.delay = min(120, rec.delay * 2)
            elif not rec.owned:
                del self.units[unit]
            elif now - rec.since >= 12:
                if unit not in active:
                    del self.units[unit]
                elif now >= rec.stop_after:
                    actions.append(("stop", unit))
                    rec.stop_after = now + 15
        return sorted(actions, key=lambda a: (a[0] != "stop", (a[1] == CORE) == (a[0] == "stop")))
