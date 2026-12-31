"""Evaluate and run scenarios. No MQTT here — caller supplies state and pub.

Engine v2 (docs/contracts/cloud-scenarios.md): non-blocking scheduler (heap
of timers, cancel-by-key), edge trigger operators, button gestures (bridge
press counters + edge classifier fallback), presence on Vars.home_mode,
day/night condition presets, for_s conditions, ramp/transition/mode/scene
actions, and end events (off | restore) as scheduler entries — a run's 30 s
budget never counts scheduler waits.
"""
from __future__ import annotations

import heapq
import logging
import math
import time
from collections import deque
from typing import Any, Callable, Deque, Dict, List, Optional, Set, Tuple

from sa02m_rules import http_guard, capability_binding, wb
from sa02m_rules.device_index import cap_short, state_key
from sa02m_rules.store import (
    CAP_RE, EDGE_OPS, EVENT_OPS, GESTURES, HOME_MODES, ID_RE, LEVEL_OPS,
    MAX_WRITES, RUNS_FLUSH_S, Journal, charge_http, load, migrate_journal,
    read_logic_state, save, save_logic_state)

LOG = logging.getLogger("sa02m-rules")
Pub = Callable[[str, str, Any], None]
MAX_DEPTH = 3
# MAX_WRITES (direct writes per run) is the store's constant — validation
# refuses what this engine would abort.
MAX_ACTIONS = 20          # actions per run (continuations included)
RUN_S = 30                # execution budget per run, scheduler waits excluded;
                          # for type=code a hard deadline on the body itself
BUTTON_COUNTER_MAX = 65535    # bridge press counters are uint16 input regs
BUTTON_COUNTER_WRAP_SLACK = 8  # …→small after ≥ MAX-slack reads as one press
WRITE_WINDOW_S = 10.0     # global MQTT write rate window …
WRITE_WINDOW_MAX = 8      # … with at most this many writes inside it
BUTTON_LONG_S = 0.5       # MR-02m firmware parity: long press threshold
BUTTON_DOUBLE_S = 0.4     # … and double-press window
BUTTON_COUNTER_HOLD_S = 10.0  # counters seen this recently mute the classifier
HEAP_MAX = 4096
SNAPSHOT_MAX = 16

_COUNTER_SUFFIX = {"short": "single", "long": "long", "double": "double"}


def _raw_num(v: Any) -> Optional[float]:
    """`v` as a float that may be nan/±inf, or None when it is not numeric."""
    if isinstance(v, bool):
        return 1.0 if v else 0.0
    if isinstance(v, (int, float)):
        try:
            return float(v)
        except OverflowError:
            # A 309+ digit MQTT payload is valid JSON: an int float() refuses.
            return math.inf if v > 0 else -math.inf
    if isinstance(v, str):
        s = v.strip().lower()
        event = capability_binding.event_number(s)
        if event is not None:
            return event
        if s in ("1", "on", "true", "yes"):
            return 1.0
        if s in ("0", "off", "false", "no"):
            return 0.0
        try:
            return float(s.replace(",", "."))
        except ValueError:
            return None
    return None


def _as_num(v: Any) -> Optional[float]:
    """Finite float or None — total, so no reading can raise out of a
    comparison; a non-finite value is «not a number» and fires nothing."""
    n = _raw_num(v)
    return n if n is not None and math.isfinite(n) else None


def non_finite(v: Any) -> bool:
    """`v` reads as a number but not a finite one (nan, ±inf, an int past
    float range) — the MQTT intake treats such a reading as an unknown
    value (service.py, Engine.forget_state)."""
    n = _raw_num(v)
    return n is not None and not math.isfinite(n)


def _truthy(v: Any) -> bool:
    n = _as_num(v)
    return n is not None and n >= 0.5


def cmp_op(left: Any, op: str, right: Any) -> bool:
    if op == "changed":
        return True
    ln, rn = _as_num(left), _as_num(right)
    if ln is not None and rn is not None:
        if op == "==":
            return ln == rn
        if op == "!=":
            return ln != rn
        if op == ">":
            return ln > rn
        if op == "<":
            return ln < rn
        if op == ">=":
            return ln >= rn
        if op == "<=":
            return ln <= rn
    if op == "==":
        return left == right
    if op == "!=":
        return left != right
    return False


def state_get(state: Dict[str, Dict[str, Any]], device: Any, cap: Any) -> Any:
    if not isinstance(device, str) or not isinstance(cap, str):
        return None
    return (state.get(device) or {}).get(cap)


def _item_key(item: Dict[str, Any]) -> Any:
    """The state-mirror key a stored trigger / condition reads: its `cap`,
    narrowed by `instance` (device_index.state_key) when it names one."""
    cap = item.get("cap")
    if not isinstance(cap, str):
        return cap
    return state_key(cap, item.get("instance") or "")


def _key_parts(key: Tuple[Any, ...]) -> Tuple[Any, Any, str]:
    """(device, cap[, instance]) as stored in a run's snapshot / turned_on."""
    return key[0], key[1], (key[2] if len(key) > 2 else "")


def _hm(now: float) -> Tuple[int, int, int]:
    lt = time.localtime(now)
    return lt.tm_hour, lt.tm_min, (lt.tm_wday)  # Mon=0


def _in_window(now: float, fr: str, to: str) -> bool:
    h, m, _ = _hm(now)
    cur = h * 60 + m
    a = int(fr[:2]) * 60 + int(fr[3:5])
    b = int(to[:2]) * 60 + int(to[3:5])
    if a <= b:
        return a <= cur <= b
    return cur >= a or cur <= b


def sun_times(now: float, lat: float, lon: float) -> Tuple[float, float]:
    """Approximate local sunrise/sunset unix ts. NOAA-ish, no deps."""
    lt = time.localtime(now)
    n = lt.tm_yday
    decl = 23.44 * math.sin(math.radians(360.0 / 365.0 * (n - 81)))
    lat_r = math.radians(lat)
    decl_r = math.radians(decl)
    cos_w = -math.tan(lat_r) * math.tan(decl_r)
    cos_w = max(-1.0, min(1.0, cos_w))
    w = math.degrees(math.acos(cos_w))
    noon = 12.0 - lon / 15.0
    rise_h = noon - w / 15.0
    set_h = noon + w / 15.0
    midnight = time.mktime((lt.tm_year, lt.tm_mon, lt.tm_mday, 0, 0, 0, 0, 0, -1))
    return midnight + rise_h * 3600.0, midnight + set_h * 3600.0


def _edge_pred(op: str, value: Any, threshold: Any) -> bool:
    """Steady-state predicate behind an edge/event operator."""
    if op in ("motion_detected", "opened"):
        return _truthy(value)
    if op in ("motion_cleared", "closed"):
        return not _truthy(value) and value is not None
    n = _as_num(value)
    if n is None:
        return False
    if op == "rises_above":
        tn = _as_num(threshold)
        return tn is not None and n > tn
    if op == "drops_below":
        tn = _as_num(threshold)
        return tn is not None and n < tn
    if isinstance(threshold, dict):
        lo, hi = _as_num(threshold.get("min")), _as_num(threshold.get("max"))
        if lo is None or hi is None:
            return False
        if op == "enters_range":
            return lo <= n <= hi
        if op == "leaves_range":
            return n < lo or n > hi
    return False


def _http(act: Dict[str, Any], calls: List[int]) -> str:
    """`http` action under the shared target policy (http_guard) and the
    run's shared request budget (store.charge_http)."""
    try:
        charge_http(calls)
        status, _n = http_guard.fetch(act.get("method") or "GET", act["url"],
                                      act.get("body"))
        return "http %s" % status
    except http_guard.HttpRefused as exc:
        return "http err %s" % exc


class _Run:
    """One scenario execution; survives across scheduler continuations."""
    __slots__ = ("sid", "name", "chain", "writes", "http_calls", "actions",
                 "spent", "snapshot", "turned_on", "source", "error", "root")

    def __init__(self, sid: str, name: str, chain: Tuple[str, ...],
                 source: str) -> None:
        self.sid = sid
        self.name = name
        self.chain = chain
        self.writes = 0
        # Single-element so store.charge_http can spend it — the same shape
        # the sandbox passes to code_runner.Http (one home for the cap).
        self.http_calls: List[int] = [0]
        self.actions = 0
        self.spent = 0.0
        self.snapshot: Optional[Dict[Tuple[str, ...], Any]] = None
        self.turned_on: List[Tuple[str, ...]] = []
        self.source = source
        self.error = ""
        self.root: Optional[Dict[str, Any]] = None


class LogicRuntime:
    """The narrow facade a logic template instance sees (logic_templates.py)."""

    def __init__(self, engine: "Engine", sid: str) -> None:
        self._e = engine
        self.sid = sid

    def now(self) -> float:
        return self._e._now()

    def get(self, device: str, cap: str = "on_off") -> Any:
        return state_get(self._e.state, device, state_key(*self._e.cap_alias(device, cap)))

    def caps_of(self, device: str) -> Tuple[str, ...]:
        return self._e.caps_of(device)

    def set(self, device: str, cap: str, value: Any) -> bool:
        real_cap, instance = self._e.cap_alias(device, cap)
        return self._e._write(device, real_cap, value, None, instance=instance)

    def schedule(self, delay_s: float, key: str) -> None:
        self._e._schedule(delay_s, "logic", "%s:logic:%s" % (self.sid, key),
                          (self.sid, key))

    def cancel(self, key: str) -> None:
        self._e._cancel("%s:logic:%s" % (self.sid, key))

    def sun(self) -> Tuple[float, float]:
        return sun_times(self.now(), self._e.lat, self._e.lon)

    def is_night(self) -> bool:
        rise, sett = self.sun()
        now = self.now()
        return not (rise <= now <= sett)

    def in_window(self, fr: str, to: str) -> bool:
        return _in_window(self.now(), fr, to)

    def home_mode(self) -> str:
        return self._e.home_mode()

    def set_home_mode(self, mode: str, *, before_presence: Optional[Callable[[], None]] = None) -> None:
        self._e.set_home_mode(mode, logic_sid=self.sid, before_presence=before_presence)

    def notify(self, text: str) -> None:
        self._e._notify(text)

    def publish_status(self, control: str, value: Any) -> None:
        self._e._publish_tpl_state(self.sid, control, value)


class Engine:
    """Scenario runtime. One instance per rules service."""

    def __init__(self, pub: Pub, path: str, now: Callable[[], float] = time.time,
                 lat: float = 55.75, lon: float = 37.62,
                 pub_state: Optional[Pub] = None) -> None:
        self._pub = pub
        # State-topic publisher for the sa02m-rules-<id> virtual device
        # (template state for cloud debugging); defaults to the command pub.
        self._pub_state_fn = pub_state if pub_state is not None else pub
        self.path = path
        self._now = now
        self.lat, self.lon = lat, lon
        self.state: Dict[str, Dict[str, Any]] = {}
        # Run state is buffered here and flushed to runs.json (store.Journal);
        # a pre-1.0.6.41 document still carrying it is migrated once, before
        # the first load.
        migrate_journal(path)
        self.journal = Journal(path, now)
        self.doc = load(path)
        if not isinstance(self.doc.get("vars"), dict):
            self.doc["vars"] = {}
        self._heap: List[Tuple[float, int, str, str, int, Any]] = []
        self._gen: Dict[str, int] = {}
        self._seq = 0
        self._writes_win: Deque[float] = deque()
        self._trig_prev: Dict[Tuple[str, int], Any] = {}
        # (device, cap) keys that have reached on_state at least once — the
        # «changed» baseline. Only observed values count: `_write` also updates
        # self.state, and a boot scenario's write followed by the retained
        # snapshot used to read as a change (review 1.0.6.54 R4-2). Never
        # reset by _adopt, so a hot-reloaded scenario keeps the baseline.
        self._observed: Set[Tuple[str, str]] = set()
        self._btn: Dict[Tuple[str, str], Dict[str, Any]] = {}
        self._btn_counters: Dict[Tuple[str, str], float] = {}
        self.wb_buttons = {}
        self.wb_aliases = {}
        self.wb_keys = set()
        self.wb_targets = {}
        self.wb_ids = set()
        self._for_s: Dict[Tuple[str, int], float] = {}
        self._for_s_index: Dict[Tuple[str, str], List[Tuple[str, int, Dict[str, Any]]]] = {}
        self._last_tick: Dict[str, Any] = {}
        self._logic: Dict[str, Any] = {}
        self._logic_names: Dict[str, str] = {}
        # Logic-template runtime state as last saved (store.read_logic_state):
        # restored into an instance of the SAME template for the same id — a
        # restart, or an edit that re-creates it — and dropped with the
        # instance. A change is saved on the journal's cadence (RUNS_FLUSH_S
        # after the first unsaved change — a flapping motion rule must not
        # fsync per transition, audit A16), at every adopt and at shutdown
        # (RulesApp.stop); a change the template marks urgent (a threshold
        # rule switching an actor on) is saved at once — at most once per
        # RUNS_FLUSH_S, a later one inside that window rides the cadence (a
        # rule flapping on/off must not fsync per switch-on). A failed save
        # is retried and never stops the engine.
        self._logic_saved: Dict[str, Dict[str, Any]] = read_logic_state(path)
        self._logic_state_dirty = False
        self._logic_state_dirty_since = 0.0
        self._logic_urgent_at: Optional[float] = None
        self._logic_state_retry_at = 0.0
        self._logic_state_failing = False
        self._tpl_state: Dict[str, Dict[str, Any]] = {}
        self._caps_provider: Optional[Callable[[str], Tuple[str, ...]]] = None
        self._alias_provider: Optional[Callable[[str, str], Tuple[str, str]]] = None
        self._target_check: Optional[Callable[[str, str, str], str]] = None
        self._fingerprint = ""
        # Rows _adopt could not arm (per-row guard): treated as disabled.
        self._unarmed: Set[Any] = set()
        self._adopt(self.doc, force=True)

    # ── external wiring ────────────────────────────────────────────────
    def set_caps_provider(self, fn: Callable[[str], Tuple[str, ...]]) -> None:
        self._caps_provider = fn

    def caps_of(self, device: str) -> Tuple[str, ...]:
        if self._caps_provider is None:
            return ()
        try:
            return self._caps_provider(device)
        except Exception:
            return ()

    def set_alias_provider(self, fn: Callable[[str, str], Tuple[str, str]]) -> None:
        self._alias_provider = fn

    def cap_alias(self, device: str, name: str) -> Tuple[str, str]:
        """A logic template's capability name → (cap, instance)
        (device_index.DeviceIndex.alias); unchanged without a provider."""
        if self._alias_provider is not None:
            try:
                return self._alias_provider(device, name)
            except Exception:
                pass
        return name, ""

    def set_target_check(self, fn: Callable[[str, str, str], str]) -> None:
        """`fn(device, cap, instance)` → "" or the reason a write to that
        target would be refused. Lets a ramp (whose steps write later, with
        no run) refuse up front and journal it like a plain write."""
        self._target_check = fn

    def _logic_cap(self, device: str, cap: str) -> str:
        """The name a logic template knows a state key by: `range|brightness`
        is `brightness` when the alias maps that name back to it."""
        if "|" in cap:
            real_cap, instance = cap.split("|", 1)
            if self.cap_alias(device, instance) == (real_cap, instance):
                return instance
        return cap

    # ── scheduler ──────────────────────────────────────────────────────
    def _schedule(self, delay_s: float, kind: str, key: str, payload: Any = None) -> None:
        self._schedule_at(self._now() + max(0.0, delay_s), kind, key, payload)

    def _schedule_at(self, due: float, kind: str, key: str, payload: Any = None) -> None:
        if len(self._heap) > HEAP_MAX:  # drop stale-generation entries
            self._heap = [e for e in self._heap
                          if e[4] == self._gen.get(e[3], 0)]
            heapq.heapify(self._heap)
        self._seq += 1
        heapq.heappush(self._heap, (due, self._seq, kind, key,
                                    self._gen.get(key, 0), payload))

    def _cancel(self, key: str) -> None:
        self._gen[key] = self._gen.get(key, 0) + 1

    @staticmethod
    def _timer_owner(kind: str, payload: Any) -> Any:
        """The scenario a timer belongs to, read from its payload — never
        from its key: ids may contain `:` (store ID_RE), so `a:` also
        prefixes `a:b:every:0`. Device-scoped timers (ramp, button) own
        none. Keys stay unique per scenario while no logic template names a
        timer `cont`, `end`, `every:N` or `logic:…`."""
        try:
            if kind in ("every", "logic"):
                return payload[0]
            if kind == "cont":
                return payload[0].sid
            if kind == "end":
                return payload.get("sid")
        except (TypeError, AttributeError, IndexError, KeyError):
            pass
        return None

    def _cancel_scenario(self, sid: Any) -> None:
        # Every live heap entry of this scenario, including one whose key was
        # never cancelled before (no _gen entry) — skipping those left an
        # edited `every` row running from two chains.
        for _due, _seq, kind, key, _gen, payload in self._heap:
            if self._timer_owner(kind, payload) == sid:
                self._gen[key] = self._gen.get(key, 0) + 1

    # ── doc adoption (hot reload) ──────────────────────────────────────
    @staticmethod
    def _fingerprint_of(doc: Dict[str, Any]) -> str:
        import json
        # Content only: last_run/last_error are journal state, and a merged
        # view may carry an older copy than this engine's own buffer.
        rows = [{k: v for k, v in s.items() if k not in ("last_run", "last_error")}
                if isinstance(s, dict) else s for s in doc.get("scenarios") or []]
        return json.dumps([rows, doc.get("library") or "", doc.get("vars") or {}],
                          ensure_ascii=False, sort_keys=True, default=str)

    def adopt(self, doc: Dict[str, Any]) -> None:
        """Hot-reload entry: adopt `doc` when the scenario content changed."""
        if self._fingerprint_of(doc) == self._fingerprint:
            return  # only runs/notify moved (our own save) — keep state
        self._adopt(doc)

    def _adopt(self, doc: Dict[str, Any], force: bool = False) -> None:
        old = {s.get("id"): s for s in (self.doc.get("scenarios") or [])
               if isinstance(s, dict)} if not force else {}
        self.doc = doc
        if not isinstance(self.doc.get("vars"), dict):
            self.doc["vars"] = {}
        self.journal.overlay(self.doc)  # the loaded view predates our buffer
        self._fingerprint = self._fingerprint_of(doc)
        new_ids = set()
        for s in doc.get("scenarios") or []:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            sid = s["id"]
            new_ids.add(sid)
            prev = old.get(sid)
            if prev is not None and self._same_runtime(prev, s):
                continue  # keep timers/trackers/logic state
            self._cancel_scenario(sid)
            self._trig_prev = {k: v for k, v in self._trig_prev.items()
                               if k[0] != sid}
            # Per row: `load()` does not validate, so one row that cannot be
            # armed must not leave the rows after it unarmed — nor raise out
            # of Engine.__init__ and crash-loop the unit on the same document.
            # A row that fails is off WHOLE until the document changes: no
            # trigger, no manual run, its «not armed» error left standing.
            try:
                self._arm_scenario(s)
                self._publish_tpl_state(sid, "rule_enabled",
                                        1 if s.get("enabled") is not False else 0)
                self._unarmed.discard(sid)
            except Exception as exc:
                self._cancel_scenario(sid)
                self._logic.pop(sid, None)
                self._unarmed.add(sid)
                LOG.exception("scenario %r not armed", sid)
                self.journal.set_last(s, s.get("last_run"),
                                      "not armed: %s" % type(exc).__name__)
        for sid in set(old) - new_ids:
            self._cancel_scenario(sid)
            self._unarmed.discard(sid)
            self._logic.pop(sid, None)
            self._tpl_state.pop(sid, None)
            self._trig_prev = {k: v for k, v in self._trig_prev.items()
                               if k[0] != sid}
        self._rebuild_for_s_index()
        # Disabled, deleted, unarmed or no longer a known template: the rule
        # stops owning its actors, and a later re-creation starts fresh.
        for sid in [sid for sid in self._logic_saved if self._logic.get(sid) is None]:
            del self._logic_saved[sid]
            self._mark_logic_dirty()
        self._persist_all_logic()  # a restore may have narrowed an entry
        self.flush_logic_state()

    def _inactive(self, s: Dict[str, Any]) -> bool:
        """Disabled, or a row _adopt could not arm — never run either way.
        Any hashable id (a hand-edited file may carry an int) is looked up
        alike; an unhashable one was never keyed by _adopt to begin with."""
        if s.get("enabled") is False:
            return True
        try:
            return s.get("id") in self._unarmed
        except TypeError:
            return False

    @staticmethod
    def _same_runtime(a: Dict[str, Any], b: Dict[str, Any]) -> bool:
        import json
        keys = ("enabled", "type", "trigger", "condition", "action", "end",
                "template", "params", "code")
        return json.dumps([a.get(k) for k in keys], sort_keys=True, default=str) == \
            json.dumps([b.get(k) for k in keys], sort_keys=True, default=str)

    def _arm_scenario(self, s: Dict[str, Any]) -> None:
        sid = s["id"]
        if s.get("enabled") is False:
            self._logic.pop(sid, None)
            return
        for i, tr in enumerate(s.get("trigger") or []):
            if isinstance(tr, dict) and tr.get("kind") == "every":
                self._schedule(float(tr.get("minutes") or 1) * 60.0, "every",
                               "%s:every:%d" % (sid, i), (sid, i))
        if s.get("type") == "logic":
            self._logic[sid] = self._make_logic(s)

    def _make_logic(self, s: Dict[str, Any]) -> Any:
        from sa02m_rules.logic_templates import make_logic
        sid, name = s["id"], str(s.get("template") or "")
        inst = make_logic(name, LogicRuntime(self, sid),
                          s.get("params") if isinstance(s.get("params"), dict) else {})
        if inst is None:
            self.journal.set_last(s, s.get("last_run"), "unknown template")
        else:
            self._logic_names[sid] = name
            self._restore_logic(sid, name, inst)
            inst.on_boot()
        return inst

    # ── logic-template state across restarts (store.save_logic_state) ──
    def _restore_logic(self, sid: str, name: str, inst: Any) -> None:
        entry = self._logic_saved.get(sid)
        if entry is None:
            return
        ok = False
        if entry.get("template") == name:
            try:
                ok = inst.restore_state(entry.get("state")) is True
            except Exception:
                ok = False
            if not ok:
                LOG.warning("logic state of %r ignored: not a valid %s state", sid, name)
        # A different template under this id is a new identity: nothing carried.
        if not ok:
            del self._logic_saved[sid]
            self._mark_logic_dirty()

    def _persist_logic(self, sid: str) -> None:
        """Record `sid`'s exported state when it changed, and save."""
        inst = self._logic.get(sid)
        try:
            state = inst.export_state() if inst is not None else None
            urgent = inst.take_save_now() if inst is not None else False
        except Exception:
            LOG.exception("logic state of %r not exported", sid)
            return
        if state is None:
            if self._logic_saved.pop(sid, None) is None:
                return
        else:
            entry = {"template": self._logic_names.get(sid, ""), "state": state}
            if self._logic_saved.get(sid) == entry:
                return
            self._logic_saved[sid] = entry
        self._mark_logic_dirty()
        if urgent:
            now = self._now()
            if self._logic_urgent_at is None or now - self._logic_urgent_at >= RUNS_FLUSH_S:
                self._logic_urgent_at = now
                self.flush_logic_state()

    def _mark_logic_dirty(self) -> None:
        if not self._logic_state_dirty:
            self._logic_state_dirty_since = self._now()
        self._logic_state_dirty = True

    def _persist_all_logic(self) -> None:
        for sid in list(self._logic):
            self._persist_logic(sid)

    def flush_logic_state(self) -> bool:
        """Save the logic state when it changed; True when nothing is left."""
        if not self._logic_state_dirty:
            return True
        try:
            save_logic_state(self._logic_saved, self.path)
        except (OSError, ValueError) as exc:
            if not self._logic_state_failing:
                LOG.warning("logic state not saved (%s): kept in memory, retried",
                            type(exc).__name__)
            self._logic_state_failing = True
            self._logic_state_retry_at = self._now() + RUNS_FLUSH_S
            return False
        if self._logic_state_failing:
            LOG.info("logic state saved again")
        self._logic_state_failing = False
        self._logic_state_dirty = False
        return True

    # ── template state mirror (cloud debugging) ────────────────────────
    def _publish_tpl_state(self, sid: str, control: str, value: Any) -> None:
        last = self._tpl_state.setdefault(sid, {})
        if last.get(control) == value:
            return
        last[control] = value
        self._pub_state_fn("sa02m-rules-%s" % sid, control, value)

    # ── home mode / presence ───────────────────────────────────────────
    def home_mode(self) -> str:
        mode = str(self.doc.get("vars", {}).get("home_mode") or "home")
        return mode if mode in HOME_MODES else "home"

    def set_home_mode(self, mode: str, *, logic_sid: Optional[str] = None,
                      before_presence: Optional[Callable[[], None]] = None) -> None:
        if mode not in HOME_MODES:
            return
        old = self.home_mode()
        if mode == old:
            return
        had_mode = "home_mode" in self.doc["vars"]
        self.doc["vars"]["home_mode"] = mode
        # The one engine-side document save: scenarios.json stays strict JSON
        # whatever a sandbox run left in Vars (code_runner scrubs the same
        # way at run end; this covers every other caller of the save).
        from sa02m_rules.code_runner import scrub_vars
        reason = scrub_vars(self.doc["vars"])
        if reason:
            LOG.warning("vars scrubbed before save: %s", reason)
        try:
            save(self.doc, self.path)
        except (OSError, TypeError, ValueError):
            # A retry must still toggle from the last persisted direction.
            if had_mode:
                self.doc["vars"]["home_mode"] = old
            else:
                self.doc["vars"].pop("home_mode", None)
            raise
        # Button logic bypasses _finish. Record the committed mode before
        # dispatching presence rules, which can themselves change the mode.
        if logic_sid is not None and mode in ("away", "home"):
            rule = self._scenario(logic_sid)
            if (rule and not self._inactive(rule) and rule.get("type") == "logic"
                    and rule.get("template") == "away_home"):
                self._journal(rule, {"ts": self._now(), "id": logic_sid,
                                     "name": rule.get("name") or logic_sid,
                                     "ok": True, "error": "", "source": "home_mode",
                                     "template_id": "away_home", "home_mode": mode})
        if before_presence is not None:
            before_presence()
        # leave: home/night → away/holiday; arrive: away/holiday → home.
        # night is «home, asleep» — entering it is not an arrival event.
        event = ""
        if mode in ("away", "holiday") and old not in ("away", "holiday"):
            event = "leave"
        elif mode == "home" and old in ("away", "holiday"):
            event = "arrive"
        if event:
            self._dispatch({"kind": "presence", "event": event})

    # ── writes ─────────────────────────────────────────────────────────
    def _write(self, device: Any, cap: Any, value: Any,
               run: Optional[_Run], from_ramp: bool = False,
               force: bool = False, instance: str = "") -> bool:
        """Publish a control write. `force` skips the rate window (still
        counted in it) — the `end` safety auto-off must land whatever
        unrelated traffic filled the window (verdict A7). `instance` names
        one of several capabilities of the `cap` type (device_index); a
        target the publisher cannot resolve — an ambiguous type without an
        instance, an unknown instance — comes back as the publisher's reason
        string and is never guessed: nothing published, `run.error` set."""
        if not isinstance(device, str) or not isinstance(cap, str):
            return False
        if not ID_RE.match(device) or not CAP_RE.match(cap):
            return False  # every caller's names reach an MQTT topic (A2)
        if instance and (not isinstance(instance, str) or not CAP_RE.match(instance)):
            return False
        now = self._now()
        win = self._writes_win
        while win and now - win[0] > WRITE_WINDOW_S:
            win.popleft()
        if len(win) >= WRITE_WINDOW_MAX and not force:
            if run is not None:
                run.error = "write cap"
            return False
        skey = state_key(cap, instance)
        before = state_get(self.state, device, skey)
        if not from_ramp:
            self._cancel("ramp:%s:%s" % (device, skey))
        refused = (self._pub(device, cap, value, instance) if instance
                   else self._pub(device, cap, value))
        if isinstance(refused, str) and refused:
            if run is not None:
                run.error = refused
            return False
        if run is not None:
            key: Tuple[str, ...] = (device, cap, instance) if instance else (device, cap)
            if run.snapshot is not None and key not in run.snapshot \
                    and len(run.snapshot) < SNAPSHOT_MAX:
                run.snapshot[key] = before
            if cap == "on_off" and _truthy(value) and key not in run.turned_on:
                run.turned_on.append(key)
        win.append(now)
        # For WB, publishing /on only queues a request. The state topic
        # supplies the actual value and the transition for dependent rules.
        if device not in self.wb_ids and (device, skey) not in self.wb_keys:
            self.state.setdefault(device, {})[skey] = value
        return True

    # ── events in ──────────────────────────────────────────────────────
    def alias_state(self, device: str, cap: str, value: Any) -> None:
        """Raw-topic mirror (no triggers) for unmapped device/control names."""
        self.state.setdefault(device, {})[cap] = value

    def on_state(self, device: str, cap: str, value: Any) -> None:
        prev = state_get(self.state, device, cap)
        self.state.setdefault(device, {})[cap] = value
        # Marked before the repeat filter: a first value equal to what the
        # engine already wrote is still the first observation.
        observed = (device, cap) in self._observed
        self._observed.add((device, cap))
        logic_cap = self._logic_cap(device, cap)
        for inst in list(self._logic.values()):
            on_observation = getattr(inst, "on_observation", None)
            if on_observation is not None:
                on_observation(device, logic_cap, value)
        if prev == value:
            return
        if prev is None and (device in self.wb_ids or (device, cap) in self.wb_keys):
            # The engine seeds holds before the WB bindings are available.
            # An unknown value may have matched !=, but cannot count as time held.
            for sid, ci, _item in self._for_s_index.get((device, cap), ()):
                self._for_s.pop((sid, ci), None)
        self._for_s_touch(device, cap, value)
        self._button_state(device, cap, value, prev)
        for inst in list(self._logic.values()):
            inst.on_state(device, logic_cap, value, prev)
        self._persist_all_logic()
        self._dispatch({"kind": "state", "device": device, "cap": cap,
                        "value": value, "prev": prev, "observed": observed})

    def on_boot(self) -> None:
        self._dispatch({"kind": "boot"})

    def forget_state(self, device: str, cap: str) -> None:
        """The value is UNKNOWN (a non-finite reading — service intake): the
        mirror goes to None and nothing is dispatched, so no trigger fires on
        the transition. The next real reading is a first sight, as after an
        engine start: level operators judge it; `changed`, edge operators and
        `for_s` hold clocks take it as their baseline."""
        self.state.setdefault(device, {})[cap] = None
        self._observed.discard((device, cap))
        wb_button = self.wb_buttons.get((device, cap))
        if wb_button:
            key = device, wb_button[0]
            if self._btn.pop(key, {}).get("long"):
                # Stop a held dimmer without fabricating a release event.
                for sid, inst in list(self._logic.items()):
                    if self._logic_names.get(sid) == "switch_light":
                        for target in {device, *self.wb_aliases.get(key, ())}:
                            inst.on_button(target, key[1], "long_release")
            self._btn_counters.pop(key, None)
            self._cancel("btns:%s:%s" % key)
            self._cancel("btnl:%s:%s" % key)
        for sid, ci, _item in self._for_s_index.get((device, cap)) or []:
            self._for_s.pop((sid, ci), None)
        for s in self.doc.get("scenarios") or []:
            if not isinstance(s, dict):
                continue
            for i, tr in enumerate(s.get("trigger") or []):
                # The key _triggered matches on: `cap` narrowed by `instance`.
                if isinstance(tr, dict) and tr.get("kind") == "state" \
                        and tr.get("device") == device and _item_key(tr) == cap:
                    self._trig_prev.pop((str(s.get("id")), i), None)

    def run_now(self, sid: str) -> Optional[Dict[str, Any]]:
        s = self._scenario(sid)
        if s is None or self._inactive(s):
            return None
        rec = self._run(s, "run_now", source="external")
        # The cloud channel reads the store right after its .run flag is
        # consumed (store._wait_run_flag): the record must be on disk now.
        self.flush_runs()
        return rec

    def _live_scene(self, sid: Any) -> Optional[Dict[str, Any]]:
        """The stored row for `sid` when it is an enabled SCENE, else None.

        One home for the rule both voice verbs answer to: `run_now` is the
        cloud's type-agnostic «run this scenario» verb, but the MQTT command
        control is reachable from the LAN, so what it may start is narrowed
        here — a `block`/`logic`/`code` row is not a scene and is not run.
        """
        s = self._scenario(sid)
        if s is None or (s.get("type") or "block") != "scene" \
                or self._inactive(s):
            return None
        return s

    def run_scene(self, sid: Any) -> Optional[Dict[str, Any]]:
        """«Алиса, включи <сцена>» — `run_now` narrowed to an enabled scene."""
        if self._live_scene(sid) is None:
            return None
        return self.run_now(sid)

    def run_off(self, sid: Any) -> Optional[Dict[str, Any]]:
        """«Алиса, выключи <сцена>» — switch off what the scene switches on.

        Derived from the STORED DEFINITION, never from the last run's
        bookkeeping: idempotent, and still correct after a reboot that lost
        every in-memory run. Only `set` actions on `on_off` with a truthy
        value are reversed — a brightness level has no «off», and an action
        that already writes 0 needs none.

        A `restore`-mode scene is NOT rolled back to its pre-run snapshot:
        that snapshot lives in the end timer's payload, which this cancels,
        and «выключи» means off (contract cloud-scenarios.md §Scene devices).

        Writes go through `_write` under a `_Run`, so the same
        `MAX_WRITES` / rate window bounds a spoken «выключи» as any other
        run; a refusal is journaled (`last_error`), never silent. Journalled
        directly rather than through `_finish`, which would RE-ARM the very
        `end` timer this cancels.
        """
        s = self._live_scene(sid)
        if s is None:
            return None
        run = _Run(str(s.get("id")), str(s.get("name") or sid), (str(sid),),
                   "external")
        run.root = s
        self._cancel("%s:cont" % run.sid)
        self._cancel("%s:end" % run.sid)
        if isinstance(s.get("end"), dict):
            self._publish_tpl_state(run.sid, "end_after_s", 0)
        for act in s.get("action") or []:
            if not isinstance(act, dict) or act.get("kind") != "set":
                continue
            if str(act.get("cap") or "on_off") != "on_off":
                continue
            if not _truthy(act.get("value")):
                continue
            if run.writes >= MAX_WRITES:
                run.error = "write cap"
                break
            self._write(act.get("device"), "on_off", 0, run)
            run.writes += 1
        rec = {"ts": self._now(), "id": run.sid, "name": run.name,
               "error": run.error, "ok": not run.error, "source": run.source,
               "reason": "off"}
        self._journal(s, rec)
        return rec

    # ── journal flush ──────────────────────────────────────────────────
    def flush_runs(self) -> bool:
        return self.journal.flush(self.doc)

    def _flush_if_due(self) -> None:
        if self.journal.due():
            self.flush_runs()

    def _notify(self, text: str) -> None:
        self.journal.notify(self.doc, str(text)[:240])
        self._flush_if_due()

    # ── trigger dispatch ───────────────────────────────────────────────
    def _scenario(self, sid: Any) -> Optional[Dict[str, Any]]:
        for s in self.doc.get("scenarios") or []:
            if isinstance(s, dict) and s.get("id") == sid:
                return s
        return None

    def _dispatch(self, event: Dict[str, Any]) -> None:
        for s in list(self.doc.get("scenarios") or []):
            if not isinstance(s, dict) or self._inactive(s):
                continue
            if s.get("type") == "logic":
                continue  # logic instances react via on_state/on_button/timers
            if self._triggered(s, event) and self._conditions_ok(s):
                self._run(s, str(event.get("kind") or "?"), source="scenario")

    def _triggered(self, s: Dict[str, Any], event: Dict[str, Any]) -> bool:
        trigs = s.get("trigger") or []
        for i, tr in enumerate(trigs):
            if not isinstance(tr, dict):
                continue
            kind = tr.get("kind")
            if kind == "boot" and event.get("kind") == "boot":
                return True
            if kind == "state" and event.get("kind") == "state":
                if event.get("device") != tr.get("device") \
                        or event.get("cap") != _item_key(tr):
                    continue
                op = tr.get("op") or "=="
                if op == "changed":
                    # A CHANGE needs a previous value: the first value the
                    # engine sees after (re)start — the retained MQTT
                    # snapshot — is the baseline, never a fire (bench 1.135,
                    # 2026-09-24: a «changed» scenario switched the beeper on
                    # after every start/update/reboot). on_state already drops
                    # repeats, so any later event here is a real change. The
                    # baseline is an OBSERVED value (on_state), never the
                    # engine's own write, and it is the engine's, not a
                    # per-trigger one, so a scenario added by a hot reload
                    # still fires on the first real change.
                    if event.get("observed"):
                        return True
                    continue
                if op in LEVEL_OPS:
                    if cmp_op(event.get("value"), op, tr.get("value")):
                        return True
                else:  # edge / sensor-event: fire once on the crossing
                    key = (str(s.get("id")), i)
                    prev = self._trig_prev.get(key)
                    self._trig_prev[key] = event.get("value")
                    if prev is None:
                        continue  # first sight establishes the baseline
                    if _edge_pred(op, event.get("value"), tr.get("value")) \
                            and not _edge_pred(op, prev, tr.get("value")):
                        return True
            elif kind == "button" and event.get("kind") == "button":
                source = event.get("device"), event.get("input")
                if source[0] != tr.get("device") and tr.get("device") not in self.wb_aliases.get(source, ()):
                    continue
                if tr.get("input") and event.get("input") != tr.get("input"):
                    continue
                if event.get("gesture") == tr.get("gesture"):
                    return True
            elif kind == "presence" and event.get("kind") == "presence":
                if event.get("event") == tr.get("event"):
                    return True
        return False

    # ── button gestures ────────────────────────────────────────────────
    def _button_state(self, device: str, cap: str, value: Any, prev: Any) -> None:
        import re
        m = re.match(r"^(di_\d{1,2})_(short|long|double)$", cap)
        name, gesture = self.wb_buttons.get((device, cap), ("", ""))
        if m:
            name, gesture = m.group(1), _COUNTER_SUFFIX[m.group(2)]
        if gesture:
            # Counter path: fire only on an observed INCREMENT (never on the
            # first sight after boot — «never fire on service start»). A
            # decrease is a counter reset (module reboot / firmware upgrade,
            # verdict A8) and only re-baselines — except the uint16 wrap
            # 65535→small, which is one real press.
            if prev is None:
                return
            pn, vn = _as_num(prev), _as_num(value)
            if pn is None or vn is None:
                return
            wrapped = (pn >= BUTTON_COUNTER_MAX - BUTTON_COUNTER_WRAP_SLACK
                       and vn <= BUTTON_COUNTER_WRAP_SLACK)
            if vn > pn or wrapped:
                self._btn_counters[(device, name)] = self._now()
                if not m:
                    self._btn_emit(device, name, gesture, counter=True)
                    return
                self._dispatch({"kind": "button", "device": device,
                                "input": name, "gesture": gesture})
            return
        if not name and not re.match(r"^di_\d{1,2}$", cap):
            return
        # Fallback edge classifier on di_N fronts (firmware thresholds).
        key = (device, cap)
        now = self._now()
        st = self._btn.get(key)
        if st is None:
            if len(self._btn) >= 64:  # bounded: evict the idle-est
                oldest = min(self._btn, key=lambda k: self._btn[k].get("ts", 0))
                self._btn.pop(oldest, None)
            st = {"press_ts": None, "long": False, "pending_single": False,
                  "ts": now}
            self._btn[key] = st
        st["ts"] = now
        was, is_now = _truthy(prev) if prev is not None else None, _truthy(value)
        if prev is None:
            return  # baseline only — no edges at service start
        if is_now and not was:
            st["press_ts"] = now
            st["long"] = False
            self._schedule(BUTTON_LONG_S, "btn_long",
                           "btnl:%s:%s" % key, (device, cap))
        elif was and not is_now:
            press_ts = st.get("press_ts")
            st["press_ts"] = None
            self._cancel("btnl:%s:%s" % key)
            if press_ts is None:
                return
            if st.get("long"):
                st["long"] = False
                self._btn_emit(device, cap, "long_release")
            elif now - press_ts < BUTTON_LONG_S:
                if st.get("pending_single"):
                    st["pending_single"] = False
                    self._cancel("btns:%s:%s" % key)
                    self._btn_emit(device, cap, "double")
                else:
                    st["pending_single"] = True
                    self._schedule(BUTTON_DOUBLE_S, "btn_single",
                                   "btns:%s:%s" % key, (device, cap))

    def _btn_emit(self, device: str, input_name: str, gesture: str, *, counter=False) -> None:
        if not counter and gesture in GESTURES and gesture != "long_release":
            seen = self._btn_counters.get((device, input_name))
            if seen is not None and self._now() - seen < BUTTON_COUNTER_HOLD_S:
                return  # bridge counters are authoritative for these gestures
        self._dispatch({"kind": "button", "device": device,
                        "input": input_name, "gesture": gesture})
        aliases = self.wb_aliases.get((device, input_name))
        for sid, inst in list(self._logic.items()):
            for target in {device, *(aliases or ())}:
                if aliases is not None and self._logic_names.get(sid) == "switch_light":
                    # A press counter carries no release. A position switch
                    # already follows its typed on_off state on both edges.
                    if counter and gesture == "long":
                        continue
                    if (inst.p.get("switch_type") in ("latching", "auto")
                            and (target, "on_off") in self.wb_keys):
                        continue
                inst.on_button(target, input_name, gesture)
        self._persist_all_logic()

    # ── for_s condition tracking ───────────────────────────────────────
    def _rebuild_for_s_index(self) -> None:
        self._for_s_index = {}
        self._for_s = {}
        for s in self.doc.get("scenarios") or []:
            if not isinstance(s, dict) or not s.get("id"):
                continue
            cond = s.get("condition") or {}
            if not isinstance(cond, dict):
                continue  # unvalidated row shape: no hold clocks to index
            items = cond.get("any") if isinstance(cond.get("any"), list) \
                else cond.get("all")
            if not isinstance(items, list):
                continue
            for ci, item in enumerate(items):
                if not isinstance(item, dict) or item.get("kind") != "state":
                    continue
                if not item.get("for_s"):
                    continue
                key = (str(item.get("device")),
                       state_key(str(item.get("cap") or "on_off"),
                                 item.get("instance") or ""))
                self._for_s_index.setdefault(key, []).append((s["id"], ci, item))
                # Seed from the current mirror so a value that already holds
                # starts its hold clock now, not on the next MQTT update.
                if self._cond_state_level(item, state_get(self.state, *key)):
                    self._for_s[(s["id"], ci)] = self._now()

    def _for_s_touch(self, device: str, cap: str, value: Any) -> None:
        for sid, ci, item in self._for_s_index.get((device, cap)) or []:
            key = (sid, ci)
            if self._cond_state_level(item, value):
                if key not in self._for_s:
                    self._for_s[key] = self._now()
            else:
                self._for_s.pop(key, None)

    @staticmethod
    def _cond_state_level(item: Dict[str, Any], value: Any) -> bool:
        op = item.get("op") or "=="
        if op in EDGE_OPS or op in EVENT_OPS:
            return _edge_pred(op, value, item.get("value"))
        return cmp_op(value, op, item.get("value"))

    # ── conditions ─────────────────────────────────────────────────────
    def _conditions_ok(self, s: Dict[str, Any]) -> bool:
        cond = s.get("condition") or {}
        if not isinstance(cond, dict):
            return True
        items = cond.get("any") if isinstance(cond.get("any"), list) else cond.get("all")
        if not isinstance(items, list) or not items:
            return True
        any_mode = isinstance(cond.get("any"), list)
        now = self._now()
        hits = []
        for ci, item in enumerate(items):
            if not isinstance(item, dict):
                continue
            hits.append(self._cond_item_ok(s, ci, item, now))
        if not hits:
            return True
        return any(hits) if any_mode else all(hits)

    def _cond_item_ok(self, s: Dict[str, Any], ci: int, item: Dict[str, Any],
                      now: float) -> bool:
        kind = item.get("kind")
        if kind == "time_window":
            preset = item.get("preset")
            if preset == "any":
                return True
            if preset in ("day", "night"):
                rise, sett = sun_times(now, self.lat, self.lon)
                day = rise <= now <= sett
                return day if preset == "day" else not day
            return _in_window(now, str(item.get("from")), str(item.get("to")))
        if kind == "weekday":
            wday = _hm(now)[2]
            days = item.get("days")
            if isinstance(days, list) and days:
                return wday in days
            preset = item.get("preset")
            if preset == "workday":
                return wday < 5
            if preset == "weekend":
                return wday >= 5
            return True
        if kind == "mode":
            return self.home_mode() == str(item.get("value") or "home")
        if kind == "state":
            device, cap = item.get("device"), _item_key(item)
            value = state_get(self.state, device, cap)
            if value is None and isinstance(device, str) and isinstance(cap, str) and (
                    device in self.wb_ids or (device, cap) in self.wb_keys):
                return False  # Unknown is not evidence for a negative comparison.
            holds = self._cond_state_level(item, value)
            for_s = item.get("for_s")
            if not for_s:
                return holds
            if not holds:
                self._for_s.pop((str(s.get("id")), ci), None)
                return False
            since = self._for_s.get((str(s.get("id")), ci))
            return since is not None and now - since >= float(for_s)
        return True  # unknown kinds are ignored (v1 behavior)

    # ── tick: due timers + clock triggers ──────────────────────────────
    def tick(self) -> None:
        now = self._now()
        while self._heap and self._heap[0][0] <= now:
            due, _seq, kind, key, gen, payload = heapq.heappop(self._heap)
            if gen != self._gen.get(key, 0):
                continue  # cancelled
            self._fire_timer(due, kind, key, payload)
        self._scan_clock_triggers(now)
        self._flush_if_due()
        if self._logic_state_dirty and now >= self._logic_state_retry_at \
                and now - self._logic_state_dirty_since >= RUNS_FLUSH_S:
            self.flush_logic_state()

    def _fire_timer(self, due: float, kind: str, key: str, payload: Any) -> None:
        if kind == "every":
            sid, idx = payload
            s = self._scenario(sid)
            tr = None
            if s is not None:
                trigs = s.get("trigger") or []
                if idx < len(trigs):
                    tr = trigs[idx]
            if s is None or self._inactive(s) or not isinstance(tr, dict) \
                    or tr.get("kind") != "every":
                return  # not re-armed: scenario gone, off/unarmed, or trigger changed
            self._schedule(float(tr.get("minutes") or 1) * 60.0, "every", key,
                           payload)  # re-arm first: a run error must not kill it
            if self._conditions_ok(s):
                self._run(s, "every", source="scenario")
        elif kind == "cont":
            run, frames = payload
            self._exec(run, frames)
        elif kind == "ramp":
            self._ramp_step(key, payload, due)
        elif kind == "end":
            self._end_fire(payload)
        elif kind == "btn_long":
            device, cap = payload
            st = self._btn.get((device, cap))
            if st and st.get("press_ts") is not None:
                st["long"] = True
                self._btn_emit(device, cap, "long")
        elif kind == "btn_single":
            device, cap = payload
            st = self._btn.get((device, cap))
            if st and st.get("pending_single"):
                st["pending_single"] = False
                self._btn_emit(device, cap, "single")
        elif kind == "logic":
            sid, lkey = payload
            inst = self._logic.get(sid)
            if inst is not None:
                inst.on_timer(lkey)
                self._persist_logic(sid)

    def _scan_clock_triggers(self, now: float) -> None:
        for s in list(self.doc.get("scenarios") or []):
            if not isinstance(s, dict) or self._inactive(s):
                continue
            if s.get("type") == "logic":
                continue
            for tr in s.get("trigger") or []:
                if not isinstance(tr, dict):
                    continue
                kind = tr.get("kind")
                if kind == "time":
                    h, m, wday = _hm(now)
                    if ("%02d:%02d" % (h, m)) != str(tr.get("at") or ""):
                        continue
                    days = tr.get("days")
                    if isinstance(days, list) and days and wday not in days:
                        continue
                    tkey = "time:%s:%s:%d" % (s.get("id"), tr.get("at"), now // 60)
                    if self._last_tick.get(tkey):
                        continue
                    self._last_tick[tkey] = True
                    if self._conditions_ok(s):
                        self._run(s, "time", source="scenario")
                    break
                if kind == "sun":
                    days = tr.get("days")
                    if isinstance(days, list) and days and _hm(now)[2] not in days:
                        continue
                    # The trigger's own coordinates when it carries them
                    # (store-validated numbers), the board's otherwise.
                    lat = tr.get("lat") if isinstance(tr.get("lat"), (int, float)) else self.lat
                    lon = tr.get("lon") if isinstance(tr.get("lon"), (int, float)) else self.lon
                    rise, sett = sun_times(now, float(lat), float(lon))
                    target = sett if tr.get("event") == "sunset" else rise
                    target += float(tr.get("offset") or 0) * 60.0
                    if abs(now - target) > 30:
                        continue
                    tkey = "sun:%s:%s:%d" % (s.get("id"), tr.get("event"),
                                             int(target // 60))
                    if self._last_tick.get(tkey):
                        continue
                    self._last_tick[tkey] = True
                    if self._conditions_ok(s):
                        self._run(s, "sun", source="scenario")
                    break
        if len(self._last_tick) > 256:  # bounded: keys are per-minute anyway
            self._last_tick = dict(list(self._last_tick.items())[-128:])

    # ── runs ───────────────────────────────────────────────────────────
    def _run(self, s: Dict[str, Any], reason: str, source: str) -> Dict[str, Any]:
        sid = str(s.get("id"))
        run = _Run(sid, str(s.get("name") or sid), (sid,), source)
        run.root = s
        # A re-trigger supersedes: pending continuation and end timer reset.
        self._cancel("%s:cont" % sid)
        self._cancel("%s:end" % sid)
        end = s.get("end")
        if isinstance(end, dict):
            self._publish_tpl_state(sid, "end_after_s", 0)
            if end.get("mode") == "restore":
                run.snapshot = {}
        typ = s.get("type") or "block"
        if typ == "code":
            from sa02m_rules.code_runner import run_code
            started = self._now()
            rec = run_code(s, self.doc.get("library") or "", self.state,
                           self._pub, self._now(), self.lat, self.lon,
                           self.doc, self.path, self.doc["vars"],
                           on_home_mode=self.set_home_mode, budget_s=RUN_S,
                           notify_sink=self._notify)
            run.spent += self._now() - started
            rec["source"] = source
            self._finish(run, s, rec.get("error") or "")
            return rec
        if typ == "logic":
            rec = {"ts": self._now(), "id": sid, "name": run.name,
                   "error": "logic runs by itself", "ok": False,
                   "source": source}
            self._journal(s, rec)
            return rec
        self._exec(run, [[s, list(s.get("action") or []), 0]])
        return {"ts": self._now(), "id": sid, "name": run.name,
                "error": run.error, "ok": not run.error, "source": source}

    def _exec(self, run: _Run, frames: List[list]) -> None:
        """Run the frame stack; a `delay` suspends the WHOLE stack (child
        scenarios included) and the scheduler resumes it — no wall time
        spent waiting, so RUN_S never counts scheduler waits."""
        seg = self._now()
        while frames:
            frame = frames[-1]
            s, actions, idx = frame[0], frame[1], frame[2]
            dive = False
            while idx < len(actions):
                if run.spent + (self._now() - seg) > RUN_S:
                    run.error = "timeout"
                    frames.clear()
                    break
                if run.actions >= MAX_ACTIONS:
                    run.error = "action cap"
                    frames.clear()
                    break
                act = actions[idx]
                idx += 1
                frame[2] = idx
                if not isinstance(act, dict):
                    continue
                run.actions += 1
                if act.get("kind") == "delay":
                    run.spent += self._now() - seg
                    self._schedule(float(act.get("seconds") or 1), "cont",
                                   "%s:cont" % run.sid, (run, frames))
                    return  # resume from the scheduler
                step = self._do_action(run, s, act, frames)
                if step is None:  # error — abort the whole run
                    frames.clear()
                    break
                if step == "pushed":
                    dive = True
                    break
            if not dive and frames and frames[-1] is frame:
                frames.pop()
        run.spent += self._now() - seg
        self._finish(run, run.root or s, run.error)

    def _do_action(self, run: _Run, s: Dict[str, Any], act: Dict[str, Any],
                   frames: List[list]) -> Optional[str]:
        """True = keep going, "pushed" = child frame on the stack, None = abort."""
        kind = act.get("kind")
        inst = act.get("instance") if isinstance(act.get("instance"), str) else ""
        if kind == "set":
            if run.writes >= MAX_WRITES:
                run.error = "write cap"
                return None
            transition = float(act.get("transition_s") or 0)
            value = act.get("value")
            num = _as_num(value)
            if transition > 0 and num is not None:
                self._start_ramp(run, str(act.get("device")),
                                 str(act.get("cap") or "on_off"),
                                 num, transition, inst)
            else:
                self._write(act.get("device"), str(act.get("cap") or "on_off"),
                            value, run, instance=inst)
            run.writes += 1
        elif kind == "toggle":
            if run.writes >= MAX_WRITES:
                run.error = "write cap"
                return None
            cap = str(act.get("cap") or "on_off")
            cur = state_get(self.state, act.get("device"), state_key(cap, inst))
            # A `devices.capabilities.toggle` takes a strict boolean (the
            # Alice converter); every other target keeps the 0/1 it always got.
            value: Any = ((not _truthy(cur)) if cap_short(cap) == "toggle"
                          else (0 if _truthy(cur) else 1))
            self._write(act.get("device"), cap, value, run, instance=inst)
            run.writes += 1
        elif kind == "ramp":
            if run.writes >= MAX_WRITES:
                run.error = "write cap"
                return None
            self._start_ramp(run, str(act.get("device")),
                             str(act.get("cap") or "on_off"),
                             float(act.get("to")), float(act.get("seconds") or 1),
                             inst)
            run.writes += 1
        elif kind == "mode":
            self.set_home_mode(str(act.get("value") or ""))
        elif kind == "notify":
            self._notify(str(act.get("text") or ""))
        elif kind == "http":
            err = (_http(act, run.http_calls)
                   if str(act.get("url") or "").startswith("http") else "bad url")
            if err.startswith("http err"):
                run.error = err
                return None
        elif kind in ("scenario", "scene"):
            if len(frames) - 1 >= MAX_DEPTH:
                run.error = "depth"
                return None
            child = self._scenario(act.get("id"))
            if child is None:
                run.error = "child missing"
                return None
            if child.get("id") in run.chain:
                run.error = "loop"
                return None
            if kind == "scene" and (child.get("type") or "block") != "scene":
                run.error = "not a scene"
                return None
            if (child.get("type") or "block") in ("logic", "code"):
                run.error = "bad child"
                return None
            if self._inactive(child):
                return "ok"  # a disabled child is skipped, not an error
            run.chain = run.chain + (str(child.get("id")),)
            frames.append([child, list(child.get("action") or []), 0])
            return "pushed"
        return "ok"

    def _finish(self, run: _Run, s: Dict[str, Any], err: str) -> None:
        run.error = err
        rec = {"ts": self._now(), "id": run.sid, "name": run.name,
               "error": err, "ok": not err, "source": run.source}
        self._journal(s, rec)
        end = s.get("end")
        if isinstance(end, dict):
            payload = {"sid": run.sid, "mode": end.get("mode"),
                       "turned_on": list(run.turned_on),
                       "snapshot": dict(run.snapshot) if run.snapshot is not None else None}
            self._schedule(float(end.get("after_s") or 60), "end",
                           "%s:end" % run.sid, payload)
            # Published once when armed, 0 when fired/reset — it does not
            # count down, hence the name (verdict A19).
            self._publish_tpl_state(run.sid, "end_after_s",
                                    int(end.get("after_s") or 60))

    def _journal(self, s: Dict[str, Any], rec: Dict[str, Any]) -> None:
        self.journal.set_last(s, rec["ts"], rec.get("error") or "")
        self.journal.append_run(self.doc, rec)
        self._flush_if_due()

    # ── ramp ───────────────────────────────────────────────────────────
    def _start_ramp(self, run: Optional[_Run], device: str, cap: str,
                    to: float, seconds: float, instance: str = "") -> None:
        if self._target_check is not None:
            refused = self._target_check(device, cap, instance)
            if refused:
                if run is not None:
                    run.error = refused
                return  # never scheduled: the steps would be refused one by one
        seconds = max(1.0, min(300.0, seconds))
        skey = state_key(cap, instance)
        cur = _as_num(state_get(self.state, device, skey))
        target = self.wb_targets.get((device, skey))
        if target is not None and (not wb.valid_level(target, to) or not wb.valid_level(target, cur)):
            if run is not None:
                run.error = "missing or incompatible WB level"
            return
        start = cur if cur is not None else 0.0
        steps = max(1, min(30, int(seconds / 2)))
        if run is not None and run.snapshot is not None:
            snap_key: Tuple[str, ...] = (device, cap, instance) if instance else (device, cap)
            if snap_key not in run.snapshot and len(run.snapshot) < SNAPSHOT_MAX:
                run.snapshot[snap_key] = state_get(self.state, device, skey)
        key = "ramp:%s:%s" % (device, skey)
        self._cancel(key)
        self._schedule(seconds / steps, "ramp", key,
                       {"device": device, "cap": cap, "instance": instance,
                        "from": start, "to": to, "i": 0, "n": steps, "wb_target": target,
                        "dt": seconds / steps,
                        "sid": run.sid if run is not None else None})

    def _ramp_step(self, key: str, payload: Dict[str, Any], due: float) -> None:
        payload["i"] += 1
        i, n = payload["i"], payload["n"]
        frac = i / float(n)
        value = payload["from"] + (payload["to"] - payload["from"]) * frac
        target = payload.get("wb_target")
        if target is not None:
            skey = state_key(payload["cap"], payload.get("instance"))
            if self.wb_targets.get((payload["device"], skey)) != target:
                self._ramp_refused(payload.get("sid"), "WB binding changed")
                return
            if i < n:
                precision = target["parameters"]["range"].get("precision", 1)
                value = round(value, 1 if precision == 0.1 else 0)
        if i >= n:
            value = payload["to"]
        if abs(value - round(value)) < 1e-9:
            value = int(round(value))
        else:
            value = round(value, 2)
        # A probe run catches the refusal reason; a step has no run of its own.
        probe = _Run(str(payload.get("sid") or ""), "", (), "ramp")
        written = self._write(payload["device"], payload["cap"], value, probe,
                              from_ramp=True, instance=payload.get("instance") or "")
        if not written and probe.error and probe.error != "write cap":
            # The target refused the value (out of its window, read-only, …):
            # journaled, never silent, and the rest of the ramp is not sent —
            # the steps after it would be refused one by one. A full write
            # window keeps the old behaviour: that step is skipped, the ramp goes on.
            self._ramp_refused(payload.get("sid"), probe.error)
            return
        if i < n:
            # Due-relative, not fire-relative: a late tick must not stretch
            # the ramp (a 1 Hz service tick can lag under load).
            self._schedule_at(due + payload["dt"], "ramp", key, payload)

    def _ramp_refused(self, sid: Any, reason: str) -> None:
        s = self._scenario(sid) if sid else None
        rec = {"ts": self._now(), "id": str(sid or ""),
               "name": str((s or {}).get("name") or sid or ""),
               "error": "ramp refused: %s" % reason, "ok": False, "source": "ramp"}
        if s is not None:
            self._journal(s, rec)
        else:
            self.journal.append_run(self.doc, rec)
            self._flush_if_due()

    # ── end event ──────────────────────────────────────────────────────
    def _end_fire(self, payload: Dict[str, Any]) -> None:
        sid = str(payload.get("sid"))
        self._publish_tpl_state(sid, "end_after_s", 0)
        refused = False
        if payload.get("mode") == "off":
            for key in payload.get("turned_on") or []:
                device, cap, inst = _key_parts(key)
                refused |= not self._write(device, cap, 0, None, force=True,
                                           instance=inst)
        elif payload.get("mode") == "restore":
            snap = payload.get("snapshot") or {}
            for key, value in snap.items():
                device, cap, inst = _key_parts(key)
                if value is not None:
                    refused |= not self._write(device, cap, value, None,
                                               force=True, instance=inst)
        if refused:
            # Never silent: the load stays on and the cloud must see why.
            s = self._scenario(sid)
            rec = {"ts": self._now(), "id": sid,
                   "name": str((s or {}).get("name") or sid),
                   "error": "end write refused", "ok": False, "source": "end"}
            if s is not None:
                self._journal(s, rec)
            else:
                self.journal.append_run(self.doc, rec)
                self._flush_if_due()

    # ── logic template status relay ────────────────────────────────────
    def logic_status_poll(self) -> None:
        """Republish changed logic status controls (blocked_by_switch …)."""
        for sid, inst in list(self._logic.items()):
            try:
                status = inst.status()
            except Exception:
                status = {}
            for control, value in (status or {}).items():
                self._publish_tpl_state(sid, str(control)[:32], value)
