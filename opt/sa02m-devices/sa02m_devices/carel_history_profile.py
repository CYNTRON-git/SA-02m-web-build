"""Change-driven samples for the two commissioned Skolkovo AHUs."""
from __future__ import annotations

import math
from contextlib import closing, nullcontext
import sqlite3
from pathlib import Path

from sa02m_devices.history_metrics import CAREL_COLUMNS, CAREL_METRIC_META
from sa02m_devices import stand_storage_path as storage

PROJECT_IDS = ("carel-p1", "carel-p2")
PROJECT_PREDICATE = "device_id IN ('carel-p1','carel-p2')"
MAX_EVENTS = 16384  # per AHU in the native event journal
MAX_ROWS = 65536  # per AHU, across the active file and its rotation
HEARTBEAT_S = 60
GAP_S = 75
ANALOG_INTERVAL_S = 10
DEADBANDS = {"°C": 0.15, "%": 1.0}

_COLUMNS = ", ".join(CAREL_COLUMNS)
_MARKERS = ", ".join("?" for _ in CAREL_COLUMNS)


BINARY = {"system_on", "pump", "supply_fan_cmd", "unit_on", "alarm"}
PROBE_ALARM_BITS = {"outdoor_temp": 2, "room_temp": 3, "supply_temp": 4, "return_water_temp": 5}


def valid_value(field, value, alarm_word=None):
    if value is None:
        return None
    if field in BINARY and value not in (0, 1):
        return None
    if field == "alarm_count" and (value < 0 or not float(value).is_integer()):
        return None
    if field in PROBE_ALARM_BITS and alarm_word is not None and int(alarm_word) & (1 << PROBE_ALARM_BITS[field]):
        return None
    if field in {"room_temp", "outdoor_temp"} and value == 0:
        return None  # the bridge withholds an unfitted optional probe on this firmware
    unit = CAREL_METRIC_META[field][1]
    if unit == "°C":
        lo, hi = (0, 99) if field == "setpoint" else (-3276.8, 3276.7)
        if not lo <= value <= hi:
            return None
    if unit == "%":
        lo = 20 if field in {"fan_supply", "fan_exhaust"} else 0
        if not lo <= value <= 100:
            return None
    return value


def space_available(path: Path) -> bool:
    # Leave room above the normal media-selector reserve for a write and its
    # btree/index/WAL pages even if the active path was forced (or is eMMC).
    return storage.free_bytes(path.parent) >= storage.MIN_FREE_BYTES + 256 * 1024


def connection_path(conn: sqlite3.Connection) -> Path | None:
    name = conn.execute("PRAGMA database_list").fetchone()[2]
    return Path(name) if name else None


def change_fits(conn, rows):
    path = connection_path(conn)
    if path is None:
        return True
    # A long reader can pin all dirty pages in WAL. Allow the pending SQLite
    # cache plus a conservative bound for touched table, PK and device index
    # pages (including btree splits and both checkpoint and journal copies).
    page = conn.execute("PRAGMA page_size").fetchone()[0]
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    cache = conn.execute("PRAGMA cache_size").fetchone()[0]
    cache_bytes = -cache * 1024 if cache < 0 else cache * page
    touched = min(pages + rows * 3, rows * 18 + 16)
    required = storage.MIN_FREE_BYTES + 2 * cache_bytes + 3 * (page + 32) * touched
    return storage.free_bytes(path.parent) >= required


def delete_budgeted(conn, table, count, predicate, params):
    """First check the whole trim. Under pressure retire only a small chunk
    and postpone insertion. Another tick can continue making progress."""
    if change_fits(conn, count + 1):
        return conn.execute("DELETE" + predicate, params).rowcount
    chunk = min(32, count)
    if chunk and change_fits(conn, chunk):
        conn.execute(f"DELETE FROM {table} WHERE rowid IN (SELECT rowid" + predicate + " LIMIT ?)",
                     (*params, chunk))
    return None


def trim(conn, device_id, cutoff, capacity):
    """Remove only this unit's expired/oldest samples inside the caller's txn."""
    excess = conn.execute(
        "SELECT ts FROM carel_samples WHERE device_id=? ORDER BY ts DESC LIMIT 1 OFFSET ?",
        (device_id, capacity),
    ).fetchone()
    op, bound = ("<=", excess[0]) if excess and excess[0] >= cutoff else ("<", cutoff)
    predicate = f" FROM carel_samples WHERE device_id=? AND ts{op}?"
    params = (device_id, bound)
    count = conn.execute("SELECT count(*)" + predicate, params).fetchone()[0]
    return delete_budgeted(conn, "carel_samples", count, predicate, params)


def trim_events(conn, did, cutoff, capacity):
    # Same tick can produce both alarm and plant edges. The journal ID breaks
    # ties, matching its existing reverse chronological query.
    params = (did, cutoff)
    boundary = conn.execute(
        f"SELECT ts, id FROM device_events WHERE {PROJECT_PREDICATE} AND device_id=? AND ts>=? "
        "ORDER BY ts DESC, id DESC LIMIT 1 OFFSET ?", (*params, capacity),
    ).fetchone()
    if boundary:
        predicate = f" FROM device_events WHERE {PROJECT_PREDICATE} AND device_id=? AND (ts,id) <= (?,?)"
        params = (did, *boundary)
    else:
        predicate = f" FROM device_events WHERE {PROJECT_PREDICATE} AND device_id=? AND ts<?"
    count = conn.execute("SELECT count(*)" + predicate, params).fetchone()[0]
    return delete_budgeted(conn, "device_events", count, predicate, params)


def record(conn, ts, device_id, values, retention_s):
    if not conn.in_transaction:
        conn.execute("BEGIN IMMEDIATE")
    last = conn.execute(
        f"SELECT ts, ahu_analog_ts, ahu_checkpoint_ts, {_COLUMNS} FROM carel_samples "
        "WHERE device_id=? ORDER BY ts DESC LIMIT 1", (device_id,),
    ).fetchone()
    analog_ts = checkpoint_ts = ts
    if last:
        last_ts = last[0]
        if ts <= last_ts:  # duplicate replay or backward clock: preserve committed history
            return
        analog_ts = last[1] if last[1] is not None else last_ts
        checkpoint_ts = last[2] if last[2] is not None else last_ts
        heartbeat = ts - checkpoint_ts >= HEARTBEAT_S
        if heartbeat:
            checkpoint_ts = ts
        changed = heartbeat
        accept_analog = ts - analog_ts >= ANALOG_INTERVAL_S
        new_analog = heartbeat and accept_analog
        for index, (col, old, new) in enumerate(zip(CAREL_COLUMNS, last[3:], values)):
            deadband = DEADBANDS.get(CAREL_METRIC_META[col][1])
            if old is None or new is None or deadband is None:
                changed |= old != new  # quality and discrete transitions are immediate
            elif heartbeat and accept_analog:
                continue
            elif accept_analog and abs(new - old) >= deadband - 1e-9:
                changed = new_analog = True
            else:
                values[index] = old
        if not changed:
            return
        if new_analog:
            analog_ts = ts
    if trim(conn, device_id, ts - retention_s, MAX_ROWS - 1) is None:
        return
    conn.execute(
        f"INSERT INTO carel_samples(ts, device_id, ahu_analog_ts, ahu_checkpoint_ts, {_COLUMNS}) "
        f"VALUES(?, ?, ?, ?, {_MARKERS})", (ts, device_id, analog_ts, checkpoint_ts, *values),
    )


def trend_points(rows, t0, t1, bucket, *, discrete):
    """Return observed samples, retaining each break and discrete edge even
    within one chart bucket. Continuous buckets retain first/min/max/last."""
    points = []
    window = []
    slot = None
    last_ts = None
    last_value = None

    def flush():
        if window:
            representatives = [window[0], min(window, key=lambda p: p[1]),
                               max(window, key=lambda p: p[1]), window[-1]]
            points.extend(sorted(dict(representatives).items()))
            window.clear()

    def put(ts, value):
        nonlocal slot
        if ts < t0 or ts > t1:
            return
        ms = int(ts * 1000)
        if value is None or discrete or bucket <= 1:
            flush()
            points.append((ms, value))
        else:
            current = math.floor(ts / bucket)
            if current != slot:
                flush()
            slot = current
            window.append((ms, value))

    # Reader includes a preceding observation no further than GAP_S behind
    # the left edge, so a live value held across that edge has the proper start.
    for ts, value in rows:
        if last_ts is not None:
            if last_ts < t0 < ts and last_ts + GAP_S >= t0:
                put(t0, last_value)
            if discrete and last_value is not None and (value is None or ts - last_ts > GAP_S):
                put(last_ts, last_value)
            if ts - last_ts > GAP_S and last_value is not None:
                put(last_ts + GAP_S, None)
        if (last_ts is None or value != last_value or last_ts < t0 <= ts
                or (value is not None and (not discrete or ts - last_ts > GAP_S))):
            put(ts, value)
        last_ts, last_value = ts, value
    if last_ts is not None:
        if last_ts < t0 <= last_ts + GAP_S:
            put(t0, last_value)
        # End a known interval at its observed / still-valid edge. Trailing
        # silence longer than the heartbeat allowance has an explicit break.
        if last_value is not None:
            if discrete:
                put(min(t1, last_ts + GAP_S) if last_ts + GAP_S >= t1 else last_ts, last_value)
            if t1 - last_ts > GAP_S:
                put(last_ts + GAP_S, None)
    flush()
    return [[ms, value] for ms, value in dict(points).items()]


def has_project_rows(conn, table="carel_samples"):
    assert table in ("carel_samples", "device_events")
    if conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name=?", (table,)).fetchone():
        return bool(conn.execute(
            f"SELECT 1 FROM {table} WHERE device_id IN (?, ?) LIMIT 1", PROJECT_IDS,
        ).fetchone())
    return False


def merge_samples(dst, src, cutoff):
    """Merge the newest distinct timestamps *across* both files. Caller owns
    transactions. Trim destination first so a full ring reuses its pages."""
    path = connection_path(dst)
    common = {r[1] for r in src.execute("PRAGMA table_info(carel_samples)")}
    long_format = "metric" in common
    cols = (["ts", "device_id", *CAREL_COLUMNS] if long_format else
            [c for c in ("ts", "device_id", *CAREL_COLUMNS, "ahu_analog_ts", "ahu_checkpoint_ts") if c in common])
    names = ", ".join(cols)
    projection = names
    if long_format:
        pivot = ", ".join(f"MAX(CASE WHEN metric='{col}' THEN value END)" for col in CAREL_COLUMNS)
        projection = "ts, device_id, " + pivot
    insert = f"INSERT OR IGNORE INTO carel_samples ({names}) VALUES ({','.join('?' for _ in cols)})"
    n = 0
    for did in PROJECT_IDS:
        select_ts = ("SELECT DISTINCT ts FROM carel_samples WHERE device_id=? AND ts>=? "
                     "ORDER BY ts DESC LIMIT ?")
        candidates = {row[0] for db in (dst, src) for row in db.execute(select_ts, (did, cutoff, MAX_ROWS))}
        if len(candidates) >= MAX_ROWS:
            bound = sorted(candidates, reverse=True)[MAX_ROWS - 1]
        else:
            bound = cutoff
        if trim(dst, did, bound, MAX_ROWS) is None:
            raise sqlite3.OperationalError("insufficient free space to trim Carel archive")

        query = f"SELECT {projection} FROM carel_samples WHERE device_id=? AND ts>=?"
        if long_format:
            query += " GROUP BY ts, device_id"
        rows = src.execute(query, (did, bound))
        while batch := rows.fetchmany(128):
            if path is not None and not change_fits(dst, len(batch)):
                raise sqlite3.OperationalError("insufficient free space for Carel archive transfer")
            n += dst.executemany(insert, batch).rowcount
    return n


def recover_rotations(active, dst, cutoff, archives=None):
    """Move just these two units' samples back into the shared active ring.
    Commit the destination before retiring the source rows; a power loss between
    commits is retried from the rotated file with primary-key deduplication."""
    if archives is None:
        if active.name != storage.ACTIVE_NAME:
            return True
        archives = storage.list_archive_dbs(active.parent)
    for archive in archives:
        if archive.is_symlink() or not archive.is_file() or archive.samefile(active):
            continue
        with closing(sqlite3.connect(archive.resolve().as_uri() + "?mode=ro", uri=True)) as probe:
            samples = has_project_rows(probe)
            events = has_project_rows(probe, "device_events")
            if not samples and not events:
                continue
        if not space_available(active):
            return False
        from sa02m_devices import event_journal_state as journal
        from sa02m_devices.device_history_migrate import _merge_events
        source, destination = journal.domain_for(archive), journal.domain_for(active)
        # A native rotation retains the authority of its active name. Honor a
        # separate authority if the archived file has since acquired one.
        if source.standalone and not source.directory.exists():
            source = destination
        guard = journal.guards([source, destination]) if events else nullcontext({})
        with guard as states, closing(sqlite3.connect(archive, timeout=2)) as src:
            if events:
                from sa02m_devices.device_events import ensure_events_schema_on
                ensure_events_schema_on(dst)
            src.execute("BEGIN IMMEDIATE")
            tables = [table for table, present in (("carel_samples", samples), ("device_events", events)) if present]
            count = sum(src.execute(f"SELECT count(*) FROM {table} WHERE device_id IN (?,?)", PROJECT_IDS).fetchone()[0]
                        for table in tables)
            if not change_fits(src, count):
                return False
            dst.execute("BEGIN IMMEDIATE")
            try:
                if samples:
                    merge_samples(dst, src, cutoff)
                if events:
                    _merge_events(dst, src, states[source], states[destination], project_only=True)
                dst.commit()
                if not change_fits(src, count):
                    return False
                for table in tables:
                    src.execute(f"DELETE FROM {table} WHERE device_id IN (?,?)", PROJECT_IDS)
                src.commit()
            except BaseException:
                dst.rollback()
                src.rollback()
                raise
    return True
