"""Журнал событий: скачки напряжения / пики тока СЭ и фронты тревог Carel."""

from __future__ import annotations

import os
import sqlite3
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from sa02m_devices import carel_history_profile as profile, event_journal_state as journal

from sa02m_devices.device_history_db import (
    CAREL_PLANT_STATE_CODE,
    carel_plant_code,
    db_path,
)
from sa02m_devices.stand_devices import CAREL_PLANT_RU, parse_device_id
from sa02m_devices.stand_storage_path import (
    emmc_staging_path,
    journaling_for_fstype,
    mount_fstype,
)

try:
    from zoneinfo import ZoneInfo

    _TZ = ZoneInfo(os.environ.get("STAND_TZ", "Europe/Moscow"))
except Exception:  # noqa: BLE001
    _TZ = timezone(timedelta(hours=3))

def _fenv(name: str, default: float) -> float:
    try:
        return float(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return float(default)


def _ienv(name: str, default: int) -> int:
    try:
        return int(os.environ.get(name, str(default)))
    except (TypeError, ValueError):
        return int(default)


def voltage_jump_v() -> float:
    return _fenv("STAND_DEVICES_VOLTAGE_JUMP_V", 15.0)


def current_spike_ratio() -> float:
    return _fenv("STAND_DEVICES_CURRENT_SPIKE_RATIO", 1.8)


def current_spike_min_a() -> float:
    return _fenv("STAND_DEVICES_CURRENT_SPIKE_MIN_A", 0.5)


def current_spike_abs_a() -> float:
    return _fenv("STAND_DEVICES_CURRENT_SPIKE_ABS_A", 0.3)


def event_cooldown_s() -> float:
    return _fenv("STAND_DEVICES_EVENT_COOLDOWN_S", 120.0)


def events_limit_default() -> int:
    return _ienv("STAND_DEVICES_EVENTS_LIMIT", 100)


def events_clear_busy_s() -> float:
    """How long a journal clear waits for the archive's write lock. Short on
    purpose: the logger's own writes are sub-second, so a lock held longer is
    a real conflict (a promote, a rotation) and the Operator gets `busy` to
    retry rather than a request that sits out the logger's 30 s timeout."""
    return _fenv("STAND_DEVICES_EVENTS_CLEAR_BUSY_S", 5.0)


_PHASES = ("a", "b", "c")
_PHASE_RU = {"a": "A", "b": "B", "c": "C"}

# Carel AHU edge events (E2): the fault moment lives here, at the logger's 1 Hz
# tick, not in the 10 s-averaged carel_samples series.
CAREL_EVENT_KINDS = ("carel_alarm_on", "carel_alarm_off", "carel_plant_state")
# Last seen (alarm, plant_state code) per (db path, device id). Keyed by the DB
# path so two archives (tests, a promote mid-run) never share a baseline; seeded
# from carel_samples on first sight so a restart compares against the last
# ARCHIVED state instead of silently re-baselining.
_CAREL_PREV: dict[tuple[str, str], dict[str, float | None]] = {}
_CAREL_PLANT_WORD = {code: word for word, code in CAREL_PLANT_STATE_CODE.items()}

# SQLite length/GLOB can ignore a NUL suffix; instr checks it in any DB encoding.
_GENERATION_VALID = (
    "(typeof(journal_generation) = 'text' AND instr(journal_generation, char(0)) = 0 AND "
    "(journal_generation = 'legacy' OR (length(journal_generation) = 32 "
    "AND journal_generation NOT GLOB '*[^0-9a-f]*')))"
)
_GENERATION_INVALID = "COALESCE(" + _GENERATION_VALID + ", 0) = 0"
_GENERATION_COLUMN = "journal_generation TEXT NOT NULL DEFAULT 'legacy' CHECK " + _GENERATION_VALID

_CREATE_EVENTS = """
CREATE TABLE IF NOT EXISTS device_events (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    ts REAL NOT NULL,
    device_id TEXT NOT NULL,
    kind TEXT NOT NULL,
    phase TEXT NOT NULL DEFAULT '',
    port_num INTEGER,
    addr INTEGER,
    value REAL,
    ref_value REAL,
    message TEXT NOT NULL,
    %s
);
""" % _GENERATION_COLUMN


def ensure_events_schema(path: Path | None = None) -> Path:
    """Prepare authority and event schema before a caller opens a transaction.

    The migrate roster merges this table like the sample tables, and the
    destination must carry the schema BEFORE the merge reads PRAGMA table_info."""
    p = db_path(path)
    with journal.event_operation(path):
        _connect(p).close()
    return p


def _connect(path: Path | None = None) -> sqlite3.Connection:
    p = db_path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(p), timeout=30.0)
    fst = mount_fstype(p.parent)
    journal, sync = journaling_for_fstype(fst)
    conn.execute(f"PRAGMA journal_mode={journal}")
    conn.execute(f"PRAGMA synchronous={sync}")
    ensure_events_schema_on(conn)
    return conn


def ensure_events_schema_on(conn: sqlite3.Connection) -> None:
    """device_events + its indexes on an already-open connection — the one
    home of the journal DDL (`_connect` and the logger's batch writer)."""
    indexes = (
        ("idx_device_events_ts", "ts DESC", ""),
        ("idx_project_events_ts", "device_id, ts DESC, id DESC", profile.PROJECT_PREDICATE),
        ("idx_device_events_dedup", "device_id, kind, phase, ts", ""),
        ("idx_device_events_generation_ts", "journal_generation, ts DESC, id DESC", ""),
        ("idx_device_events_generation_dedup", "journal_generation, device_id, kind, phase, ts", ""),
        ("idx_device_events_invalid_generation", "journal_generation", _GENERATION_INVALID),
    )
    columns = {r[1]: r for r in conn.execute("PRAGMA table_info(device_events)")}
    if "journal_generation" in columns:
        column = columns["journal_generation"]
        if column[2].upper() != "TEXT" or not column[3] or column[4] != "'legacy'":
            raise journal.JournalStateError("invalid event generation column")
        present = {r[1] for r in conn.execute("PRAGMA index_list(device_events)")}
        if all(name in present for name, _, _ in indexes):
            return
    own_transaction = not conn.in_transaction
    if own_transaction:
        conn.execute("BEGIN IMMEDIATE")
    try:
        conn.execute(_CREATE_EVENTS)
        columns = {r[1]: r for r in conn.execute("PRAGMA table_info(device_events)")}
        if "journal_generation" not in columns:
            conn.execute("ALTER TABLE device_events ADD COLUMN " + _GENERATION_COLUMN)
        elif columns["journal_generation"][2].upper() != "TEXT":
            raise journal.JournalStateError("invalid event generation column")
        for name, keys, predicate in indexes:
            where = " WHERE " + predicate if predicate else ""
            conn.execute(f"CREATE INDEX IF NOT EXISTS {name} ON device_events({keys}){where}")
        if own_transaction:
            conn.execute("COMMIT")
    except BaseException:
        if own_transaction and conn.in_transaction:
            conn.execute("ROLLBACK")
        raise


def _ensure_seed_table(
    conn: sqlite3.Connection,
    path: Path | None,
    table: str,
    column: str = "",
) -> None:
    """Prepare the detector's seed table on its existing connection.

    The steady state only probes the required shape. Missing or old long-form
    tables migrate inside the caller's transaction: a second connection could
    wait on the writer itself or commit independently of its sample batch.
    """
    row = conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = ?", (table,)
    ).fetchone()
    if row is not None and column:
        cols = {
            str(r[1])
            for r in conn.execute(f"PRAGMA table_info({table})").fetchall()
        }
        if column not in cols:
            row = None
    if row is None:
        from sa02m_devices import history_store

        history_store.ensure_event_seed_on(conn, table)


def _day_start_ts(now: float | None = None) -> float:
    t = float(now if now is not None else time.time())
    local = datetime.fromtimestamp(t, tz=_TZ)
    start = local.replace(hour=0, minute=0, second=0, microsecond=0)
    return start.timestamp()


def _recent_exists(
    conn: sqlite3.Connection,
    *,
    device_id: str,
    kind: str,
    phase: str,
    ts: float,
    cooldown_s: float,
    generation: str = "legacy",
) -> bool:
    predicate, params = generation_filter(generation)
    row = conn.execute(
        "SELECT 1 FROM device_events"
        " WHERE device_id = ? AND kind = ? AND phase = ?"
        f" AND ts >= ? AND {predicate} LIMIT 1",
        (device_id, kind, phase, float(ts) - float(cooldown_s), *params),
    ).fetchone()
    return bool(row)


def _insert_event(
    conn: sqlite3.Connection,
    *,
    ts: float,
    device_id: str,
    kind: str,
    phase: str,
    port_num: Any,
    addr: Any,
    value: float | None,
    ref_value: float | None,
    message: str,
    cooldown_s: float | None = None,
    generation: str = "legacy",
) -> bool:
    """`cooldown_s` None → the CE spike cooldown; 0 → every edge lands (Carel)."""
    if _recent_exists(
        conn,
        device_id=device_id,
        kind=kind,
        phase=phase,
        ts=ts,
        cooldown_s=event_cooldown_s() if cooldown_s is None else cooldown_s,
        generation=generation,
    ):
        return False
    if device_id in profile.PROJECT_IDS:
        from sa02m_devices.history_store import EVENT_RETENTION_S
        if not conn.in_transaction:
            conn.execute("BEGIN IMMEDIATE")
        if profile.trim_events(conn, device_id, ts - EVENT_RETENTION_S, profile.MAX_EVENTS - 1) is None:
            return False
    conn.execute(
        """
        INSERT INTO device_events(
            ts, device_id, kind, phase, port_num, addr, value, ref_value, message,
            journal_generation
        ) VALUES (?,?,?,?,?,?,?,?,?,?)
        """,
        (
            float(ts),
            device_id,
            kind,
            phase,
            port_num,
            addr,
            value,
            ref_value,
            message,
            generation,
        ),
    )
    return True


def generation_filter(generation: str) -> tuple[str, tuple]:
    if not journal.valid_generation(generation):
        raise journal.JournalStateError("invalid event generation")
    return ("1", ()) if generation == "legacy" else ("journal_generation = ?", (generation,))


def validate_event_tags(conn: sqlite3.Connection) -> None:
    # Without INDEXED BY SQLite can prefer the full generation/time index,
    # turning an empty invalid set into a scan of every archived event.
    if conn.execute("SELECT 1 FROM device_events INDEXED BY idx_device_events_invalid_generation WHERE "
                    + _GENERATION_INVALID + " LIMIT 1").fetchone():
        raise journal.JournalStateError("invalid stored event generation")


def _prev_ce_row(
    conn: sqlite3.Connection, device_id: str, ts: float
) -> dict[str, float | None] | None:
    row = conn.execute(
        """
        SELECT voltage_a, voltage_b, voltage_c,
               current_a, current_b, current_c
        FROM ce_samples
        WHERE device_id = ? AND ts < ?
        ORDER BY ts DESC LIMIT 1
        """,
        (device_id, float(ts)),
    ).fetchone()
    if not row:
        return None
    keys = (
        "voltage_a", "voltage_b", "voltage_c",
        "current_a", "current_b", "current_c",
    )
    out: dict[str, float | None] = {}
    for i, k in enumerate(keys):
        try:
            out[k] = None if row[i] is None else float(row[i])
        except (TypeError, ValueError):
            out[k] = None
    return out


def _day_avg_current(
    conn: sqlite3.Connection, device_id: str, ts: float
) -> dict[str, float | None]:
    t0 = _day_start_ts(ts)
    row = conn.execute(
        """
        SELECT avg(current_a), avg(current_b), avg(current_c)
        FROM ce_samples
        WHERE device_id = ? AND ts >= ? AND ts <= ?
          AND (current_a IS NOT NULL OR current_b IS NOT NULL OR current_c IS NOT NULL)
        """,
        (device_id, t0, float(ts)),
    ).fetchone()
    out: dict[str, float | None] = {"a": None, "b": None, "c": None}
    if not row:
        return out
    for i, ph in enumerate(_PHASES):
        try:
            out[ph] = None if row[i] is None else float(row[i])
        except (TypeError, ValueError):
            out[ph] = None
    return out


def detect_ce_events(
    snapshot: dict[str, Any],
    *,
    path: Path | None = None,
    conn: sqlite3.Connection | None = None,
    generation: str | None = None,
) -> list[dict[str, Any]]:
    """Сравнить текущий снимок СЭ с предыдущим/средним за день и записать события.

    `conn` given: run inside the caller's open transaction (the logger's batch
    writer) — no open, no commit, no close."""
    ts = float(snapshot.get("ts") or time.time())
    ce_list = [
        d
        for d in (snapshot.get("ce") or [])
        if isinstance(d, dict) and str(d.get("id") or "").strip()
    ]
    if not ce_list:
        return []

    if conn is not None:
        with journal.event_operation(path, external_connection=True) as state:
            ensure_events_schema_on(conn)
            _ensure_seed_table(conn, path, "ce_samples")
            return _detect_ce(conn, ts, ce_list, generation or state.generation)
    with journal.event_operation(path) as state:
        conn = _connect(path)
        try:
            _ensure_seed_table(conn, path, "ce_samples")
            with conn:
                return _detect_ce(conn, ts, ce_list, state.generation)
        finally:
            conn.close()


def _detect_ce(
    conn: sqlite3.Connection, ts: float, ce_list: list[dict[str, Any]], generation: str
) -> list[dict[str, Any]]:
    created: list[dict[str, Any]] = []
    for ce in ce_list:
        did = str(ce.get("id") or "").strip()
        meta = parse_device_id(did)
        port_num = meta.get("port_num")
        addr = meta.get("addr")
        volt = ce.get("voltage") if isinstance(ce.get("voltage"), dict) else {}
        curr = ce.get("current") if isinstance(ce.get("current"), dict) else {}
        prev = _prev_ce_row(conn, did, ts)
        day_avg = _day_avg_current(conn, did, ts)

        for ph in _PHASES:
            ph_ru = _PHASE_RU[ph]
            v_now = volt.get(ph)
            try:
                v_now_f = float(v_now) if v_now is not None else None
            except (TypeError, ValueError):
                v_now_f = None
            v_prev = prev.get(f"voltage_{ph}") if prev else None
            if (
                v_now_f is not None
                and v_prev is not None
                and abs(v_now_f - v_prev) >= voltage_jump_v()
            ):
                up = v_now_f > v_prev
                kind = "voltage_up" if up else "voltage_down"
                verb = "выросло" if up else "уменьшилось"
                msg = (
                    f"Напряжение фазы {ph_ru} резко {verb}: "
                    f"{v_prev:.1f} → {v_now_f:.1f} В"
                )
                if _insert_event(
                    conn,
                    ts=ts,
                    device_id=did,
                    kind=kind,
                    phase=ph_ru,
                    port_num=port_num,
                    addr=addr,
                    value=v_now_f,
                    ref_value=v_prev,
                    message=msg,
                    generation=generation,
                ):
                    created.append(
                        {
                            "ts": ts,
                            "device_id": did,
                            "kind": kind,
                            "phase": ph_ru,
                            "message": msg,
                        }
                    )

            i_now = curr.get(ph)
            try:
                i_now_f = float(i_now) if i_now is not None else None
            except (TypeError, ValueError):
                i_now_f = None
            i_avg = day_avg.get(ph)
            if (
                i_now_f is not None
                and i_avg is not None
                and i_avg >= current_spike_abs_a()
                and i_now_f >= current_spike_min_a()
                and i_now_f >= i_avg * current_spike_ratio()
            ):
                # доп. условие: рост относительно предыдущего семпла
                i_prev = prev.get(f"current_{ph}") if prev else None
                if i_prev is not None and i_now_f <= i_prev * 1.05:
                    continue
                kind = "current_spike"
                msg = (
                    f"Ток фазы {ph_ru} резко вырос выше среднего за день: "
                    f"{i_now_f:.3f} А (ср. {i_avg:.3f} А)"
                )
                if _insert_event(
                    conn,
                    ts=ts,
                    device_id=did,
                    kind=kind,
                    phase=ph_ru,
                    port_num=port_num,
                    addr=addr,
                    value=i_now_f,
                    ref_value=i_avg,
                    message=msg,
                    generation=generation,
                ):
                    created.append(
                        {
                            "ts": ts,
                            "device_id": did,
                            "kind": kind,
                            "phase": ph_ru,
                            "message": msg,
                        }
                    )
    return created


def _f(val: Any) -> float | None:
    if val is None or val == "":
        return None
    try:
        return float(val)
    except (TypeError, ValueError):
        return None


def reset_carel_event_state() -> None:
    """Forget every in-memory Carel baseline (tests; a process restart does
    this implicitly — the next tick re-seeds from carel_samples)."""
    _CAREL_PREV.clear()


def carel_state_save() -> dict[tuple[str, str], dict[str, float | None]]:
    """A copy of the in-memory Carel baselines, taken before a batch writes.

    The batch writer rolls the journal back on a failed commit; the baselines
    must roll back with it, or the retried batch compares against the edge it
    never stored and the `carel_alarm_*` row is lost for good."""
    return {k: dict(v) for k, v in _CAREL_PREV.items()}


def carel_state_restore(
    saved: dict[tuple[str, str], dict[str, float | None]],
) -> None:
    """Put back the baselines `carel_state_save()` copied."""
    _CAREL_PREV.clear()
    _CAREL_PREV.update({k: dict(v) for k, v in saved.items()})


def _carel_prev_from_archive(
    conn: sqlite3.Connection, device_id: str
) -> dict[str, float | None]:
    out: dict[str, float | None] = {"alarm": None, "plant_state": None}
    for metric in out:
        # `metric` is a key of the literal above (an archive COLUMN since the
        # wide table, 1.0.6.41), never request input. Last NON-NULL per column,
        # not the last row: a tick whose alarm probe was unread archives NULL
        # there and must not erase the baseline the restart compares against.
        try:
            row = conn.execute(
                f"SELECT {metric} FROM carel_samples"
                f" WHERE device_id = ? AND {metric} IS NOT NULL"
                " ORDER BY ts DESC LIMIT 1",
                (device_id,),
            ).fetchone()
        except sqlite3.Error:
            row = None
        out[metric] = float(row[0]) if row and row[0] is not None else None
    return out


def _plant_ru(code: float | int) -> str:
    word = _CAREL_PLANT_WORD.get(int(code), "")
    return CAREL_PLANT_RU.get(word, str(int(code)))


def detect_carel_events(
    snapshot: dict[str, Any],
    *,
    path: Path | None = None,
    cooldown_s: float = 0.0,
    conn: sqlite3.Connection | None = None,
    emit: bool = True,
    generation: str | None = None,
) -> list[dict[str, Any]]:
    """Carel AHU edges → device_events: `alarm` 0→1 / 1→0 and every
    `plant_state` change, at the tick's own ts.

    Runs on EVERY logger tick (1 Hz on USB/SD), not on the 10 s archive cadence,
    because the Operator reads the fault MOMENT from these rows. `cooldown_s`
    defaults to 0 so a flap inside the CE cooldown still lands — dedup is by
    edge, not by time. A device seen for the first time (no in-memory baseline
    and nothing in carel_samples) only baselines; it never fabricates an edge.
    `conn` given: run inside the caller's open transaction — no open, no
    commit, no close.
    """
    ts = float(snapshot.get("ts") or time.time())
    carel_list = [
        d
        for d in (snapshot.get("carel") or [])
        if isinstance(d, dict) and str(d.get("id") or "").strip()
    ]
    if not carel_list:
        return []

    key_path = str(db_path(path))
    if conn is not None:
        if not emit:
            _ensure_seed_table(conn, path, "carel_samples", column="alarm")
            return _detect_carel(conn, ts, key_path, carel_list, cooldown_s, emit=False)
        with journal.event_operation(path, external_connection=True) as state:
            ensure_events_schema_on(conn)
            _ensure_seed_table(conn, path, "carel_samples", column="alarm")
            return _detect_carel(conn, ts, key_path, carel_list, cooldown_s,
                                 generation=generation or state.generation)
    with journal.event_operation(path) as state:
        conn = _connect(path)
        try:
            _ensure_seed_table(conn, path, "carel_samples", column="alarm")
            with conn:
                return _detect_carel(conn, ts, key_path, carel_list, cooldown_s,
                                     emit=emit, generation=state.generation)
        finally:
            conn.close()


def _detect_carel(
    conn: sqlite3.Connection,
    ts: float,
    key_path: str,
    carel_list: list[dict[str, Any]],
    cooldown_s: float,
    *,
    emit: bool = True,
    generation: str = "legacy",
) -> list[dict[str, Any]]:
    created: list[dict[str, Any]] = []
    for dev in carel_list:
        did = str(dev.get("id") or "").strip()
        if did in profile.PROJECT_IDS and (
            dev.get("ok") is False or not profile.space_available(Path(key_path))
        ):
            continue
        meta = dev if dev.get("location_source") else parse_device_id(did)
        alarm_now = _f(dev.get("alarm"))
        if did in profile.PROJECT_IDS:
            alarm_now = profile.valid_value("alarm", alarm_now)
        plant_now = carel_plant_code(dev.get("plant_state"))
        key = (key_path, did)
        prev = _CAREL_PREV.get(key)
        if prev is None:
            prev = _carel_prev_from_archive(conn, did)
        alarm_prev = prev.get("alarm")
        plant_prev = prev.get("plant_state")

        if (
            emit and alarm_now is not None
            and alarm_prev is not None
            and alarm_now != alarm_prev
        ):
            rising = alarm_now > alarm_prev
            kind = "carel_alarm_on" if rising else "carel_alarm_off"
            codes = str(dev.get("alarm_text") or "").strip()
            if rising:
                msg = "Общая авария установки: появилась"
                if codes:
                    msg += f" ({codes})"
            else:
                msg = "Общая авария установки: снята"
            if _insert_event(
                conn,
                ts=ts,
                device_id=did,
                kind=kind,
                phase="",
                port_num=meta.get("port_num"),
                addr=meta.get("addr"),
                value=alarm_now,
                ref_value=alarm_prev,
                message=msg,
                cooldown_s=cooldown_s,
                generation=generation,
            ):
                created.append(
                    {"ts": ts, "device_id": did, "kind": kind,
                     "phase": "", "message": msg}
                )

        if (
            emit and plant_now is not None
            and plant_prev is not None
            and plant_now != int(plant_prev)
        ):
            kind = "carel_plant_state"
            msg = (
                f"Состояние установки: {_plant_ru(plant_prev)} → "
                f"{_plant_ru(plant_now)}"
            )
            if _insert_event(
                conn,
                ts=ts,
                device_id=did,
                kind=kind,
                phase="",
                port_num=meta.get("port_num"),
                addr=meta.get("addr"),
                value=float(plant_now),
                ref_value=float(plant_prev),
                message=msg,
                cooldown_s=cooldown_s,
                generation=generation,
            ):
                created.append(
                    {"ts": ts, "device_id": did, "kind": kind,
                     "phase": "", "message": msg}
                )

        # A None reading (probe unread this tick) keeps the old baseline
        # rather than erasing it — the next real value still compares.
        _CAREL_PREV[key] = {
            "alarm": alarm_now if alarm_now is not None else alarm_prev,
            "plant_state": (
                float(plant_now) if plant_now is not None else plant_prev
            ),
        }
    return created


def list_events(
    *,
    path: Path | None = None,
    limit: int | None = None,
    device_id: str | None = None,
    t0: float | None = None,
    t1: float | None = None,
    kinds: tuple[str, ...] | list[str] | None = None,
) -> dict[str, Any]:
    """Newest first. `t0`/`t1` (epoch s) window on ts; `kinds` restricts to a
    kind set (the chart asks for CAREL_EVENT_KINDS only)."""
    with journal.event_operation(path) as state:
        return _list_events(path=path, limit=limit, device_id=device_id, t0=t0,
                            t1=t1, kinds=kinds, generation=state.generation)


def _list_events(*, path, limit, device_id, t0, t1, kinds, generation):
    lim = max(1, min(int(limit if limit is not None else events_limit_default()), 500))
    conn = _connect(path)
    try:
        conn.execute("BEGIN")
        validate_event_tags(conn)
        predicate, arguments = generation_filter(generation)
        clauses: list[str] = [predicate]
        params: list[Any] = list(arguments)
        if device_id:
            clauses.append("device_id = ?")
            params.append(str(device_id).strip())
        if t0 is not None:
            clauses.append("ts >= ?")
            params.append(float(t0))
        if t1 is not None:
            clauses.append("ts <= ?")
            params.append(float(t1))
        kind_list = [str(k) for k in (kinds or []) if str(k)]
        if kind_list:
            clauses.append("kind IN (%s)" % ",".join("?" for _ in kind_list))
            params.extend(kind_list)
        where = (" WHERE " + " AND ".join(clauses)) if clauses else ""
        rows = conn.execute(
            "SELECT id, ts, device_id, kind, phase, port_num, addr,"
            " value, ref_value, message"
            f" FROM device_events{where}"
            " ORDER BY ts DESC, id DESC LIMIT ?",
            [*params, lim],
        ).fetchall()
    finally:
        conn.close()

    events: list[dict[str, Any]] = []
    for r in rows:
        did = str(r[2] or "")
        meta = parse_device_id(did)
        port = r[5] if r[5] is not None else meta.get("port_num")
        addr = r[6] if r[6] is not None else meta.get("addr")
        ts = float(r[1])
        local = datetime.fromtimestamp(ts, tz=_TZ)
        events.append(
            {
                "id": int(r[0]),
                "ts": ts,
                "ts_label": local.strftime("%Y-%m-%d %H:%M:%S"),
                "device_id": did,
                "kind": str(r[3] or ""),
                "phase": str(r[4] or ""),
                "port_num": port,
                "addr": addr,
                "value": r[7],
                "ref_value": r[8],
                "message": str(r[9] or ""),
            }
        )
    return {"ok": True, "events": events, "count": len(events)}


def purge_events(
    path: Path | None = None,
    *,
    cutoff: float | None = None,
    conn: sqlite3.Connection | None = None,
) -> int:
    """Delete journal rows older than `cutoff`. `conn` given: inside the
    caller's open transaction."""
    cut = float(cutoff if cutoff is not None else time.time() - 30 * 86400)
    def purge(database):
        count = database.execute(
            "DELETE FROM device_events WHERE ts<? AND device_id NOT IN (?,?)", (cut, *profile.PROJECT_IDS),
        ).rowcount
        for did in profile.PROJECT_IDS:
            count += profile.trim_events(database, did, cut, profile.MAX_EVENTS) or 0
        return count

    if conn is not None:
        return purge(conn)
    with journal.event_operation(path):
        conn = _connect(path)
        try:
            with conn:
                return purge(conn)
        finally:
            conn.close()


class EventsBusy(RuntimeError):
    """The archive's write lock was not granted within events_clear_busy_s()."""


def _is_busy(exc: sqlite3.Error) -> bool:
    name = str(getattr(exc, "sqlite_errorname", "") or "")
    if name.startswith(("SQLITE_BUSY", "SQLITE_LOCKED")):
        return True
    text = str(exc).lower()
    return "locked" in text or "busy" in text


def _clear_targets(path: Path | None) -> list[Path]:
    """Accessible files physically counted/deleted; authority excludes offline rows."""
    active = db_path(path)
    out = [active]
    if path is None:
        staging = emmc_staging_path()
        try:
            same = staging.resolve() == active.resolve()
        except OSError:
            same = False
        if not same:
            out.append(staging)
    return out


def clear_events(
    path: Path | None = None, *, busy_timeout_s: float | None = None
) -> int:
    """Clear within the authority scope in docs/contracts/sa02m-devices-python-api.md §7.

    Return the physical count. Samples and Carel baselines remain intact;
    generation publication excludes inaccessible older rows subject to that
    scope's standalone exclusions. All archive write locks are acquired before
    the first deletion, within one busy deadline.
    """
    timeout = events_clear_busy_s() if busy_timeout_s is None else float(busy_timeout_s)
    try:
        from sa02m_devices.event_journal_delivery import clear_preflight

        with clear_preflight():
            return journal.clear(journal.domain_for(path), lambda: _clear_targets(path), timeout=timeout)
    except journal.JournalBusy as exc:
        raise EventsBusy(str(exc)) from exc
    except sqlite3.OperationalError as exc:
        if _is_busy(exc):
            raise EventsBusy(str(exc)) from exc
        raise
