"""E5: the logger's per-tick body is testable, and its WIRING is pinned.

Before this, commenting `insert_carel_sample(...)` out of the daemon left the
whole suite green (measured, audit 2026-09-08): every insert was unit-tested
but no test ever ran the tick that calls them. `logger_tick()` runs the real
body against a stubbed live_snapshot() and asserts a row lands in EVERY sample
table plus the Carel edge journal.
"""

from __future__ import annotations

import sqlite3
import time
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace

import sa02m_devices_logger as logger
from sa02m_devices.device_events import reset_carel_event_state


def _snapshot(ts: float, *, alarm: int, plant: str) -> dict:
    return {
        "ok": True,
        "ts": ts,
        "dtv": [{
            "ok": True, "id": "dtv-COM4-3", "room_temp": 21.0, "humidity": 40.0,
            "temp_sensors": [{"t": "HDC1080", "v": 21.0}],
            "humidity_sensors": [{"t": "HDC1080", "v": 40.0}],
        }],
        "ce": [{
            "ok": True, "id": "ce02m3-COM2-14", "kind": "ce",
            "voltage": {"a": 230.0, "b": 230.0, "c": 230.0},
            "current": {"a": 1.0, "b": 1.0, "c": 1.0},
            "power_w": {"a": 200.0, "b": 200.0, "c": 200.0, "total": 600.0},
            "frequency_hz": 50.0, "energy_kwh_import": 1.0,
        }],
        "mr": [{
            "id": "mr02m-COM3-7", "kind": "mr", "ai_count": 6,
            "channels": [{"ch": 1, "value": 22.5, "unit": "°C", "sensor_code": 3,
                          "enabled": True, "ok": True}],
        }],
        "carel": [{
            "id": "carel-COM3-1", "kind": "carel", "alarm": alarm,
            "plant_state": plant, "unit_on": 1, "alarm_count": alarm,
            "supply_temp": 26.5, "setpoint": 27.0,
        }],
        "mtd": [{
            "id": "mtdx62-mb-COM3-20", "kind": "mtd",
            "presence": 1, "illuminance_lux": 346.5, "target_distance_m": 1.4,
        }],
        "devices": [],
        "alerts": [],
    }


def _count(db: Path, table: str) -> int:
    conn = sqlite3.connect(str(db))
    try:
        return int(conn.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
    finally:
        conn.close()


def test_logger_tick_lands_rows_in_every_sample_table(tmp_path: Path, monkeypatch):
    db = tmp_path / "devices_history.db"
    now = time.time()
    snaps = iter([
        _snapshot(now - 2, alarm=0, plant="run"),
        _snapshot(now - 1, alarm=1, plant="alarm"),
    ])
    monkeypatch.setattr(logger, "live_snapshot", lambda: next(snaps))
    # The widgets config must not exist here (a removed ДТВ would be filtered).
    monkeypatch.setenv("STAND_DEVICES_WIDGETS_PATH", str(tmp_path / "none.json"))
    reset_carel_event_state()
    target = SimpleNamespace(backend="usb", active_path=db)
    state = logger.LoggerState()

    logger.logger_tick(target, state, now_m=100.0)
    # Second tick inside MR_INTERVAL_S: dtv/ce/events every tick, MR/Carel
    # samples on their own cadence.
    logger.logger_tick(target, state, now_m=101.0)

    assert _count(db, "dtv_samples") == 2
    assert _count(db, "ce_samples") == 2
    assert _count(db, "mr_samples") == 1
    # ONE row per tick since the wide table (1.0.6.41 B2) — the count pinned the
    # long table's cells, so it now reads the tick it always meant.
    assert _count(db, "carel_samples") == 1
    assert _count(db, "mtd_samples") == 1
    assert state.last_mr == 100.0
    conn = sqlite3.connect(str(db))
    try:
        row = conn.execute(
            "SELECT alarm, plant_state, unit_on, alarm_count, supply_temp"
            " FROM carel_samples"
        ).fetchone()
        kinds = [r[0] for r in conn.execute("SELECT kind FROM device_events ORDER BY id")]
    finally:
        conn.close()
    # Same wiring assertion, read as columns: every metric of the tick archived.
    assert all(v is not None for v in row), row
    # The 1 Hz edge detector ran on the tick that carried no Carel sample write.
    assert kinds == ["carel_alarm_on", "carel_plant_state"], kinds


def test_logger_tick_writes_mr_and_carel_again_after_the_interval(tmp_path: Path, monkeypatch):
    db = tmp_path / "devices_history.db"
    now = time.time()
    snaps = iter([
        _snapshot(now - 20, alarm=0, plant="run"),
        _snapshot(now - 10, alarm=0, plant="run"),
    ])
    monkeypatch.setattr(logger, "live_snapshot", lambda: next(snaps))
    monkeypatch.setenv("STAND_DEVICES_WIDGETS_PATH", str(tmp_path / "none.json"))
    reset_carel_event_state()
    target = SimpleNamespace(backend="emmc", active_path=db)
    state = logger.LoggerState()
    logger.logger_tick(target, state, now_m=100.0)
    logger.logger_tick(target, state, now_m=100.0 + logger.MR_INTERVAL_S)
    assert _count(db, "mr_samples") == 2
    assert _count(db, "carel_samples") == 2  # one wide row per Carel cadence tick
    assert _count(db, "mtd_samples") == 2


def test_offline_cards_leave_archive_gap_without_hiding_healthy_neighbor(
    tmp_path: Path, monkeypatch
):
    """Last-known controls belong on a card, not on the next archive tick."""
    db = tmp_path / "devices_history.db"
    now = time.time()
    snaps = [_snapshot(now - offset, alarm=0, plant="run") for offset in (40, 20, 0)]
    for snap in snaps:
        snap["dtv"].append(dict(snap["dtv"][0], id="dtv-COM3-15"))
        snap["spodes"] = [dict(snap["ce"][0], id="spodes-COM2-19")]
    for kind in ("dtv", "mtd", "ce", "spodes", "mr"):
        snaps[1][kind][0]["ok"] = False
    # Even a cached abnormal voltage must not create an event at this tick.
    snaps[1]["ce"][0]["voltage"] = {"a": 300.0}
    # A recovered, genuine zero is a measurement, not an outage.
    snaps[2]["mtd"][0]["presence"] = 0
    snapshots = iter(snaps)
    monkeypatch.setattr(logger, "live_snapshot", lambda: next(snapshots))
    monkeypatch.setenv("STAND_DEVICES_WIDGETS_PATH", str(tmp_path / "none.json"))
    reset_carel_event_state()
    target = SimpleNamespace(backend="emmc", active_path=db)
    state = logger.LoggerState()
    for i in range(len(snaps)):
        logger.logger_tick(target, state, now_m=100.0 + i * logger.MR_INTERVAL_S)

    with closing(sqlite3.connect(db)) as conn:
        bad_tick = snaps[1]["ts"]
        wrong_rows = {
            table: conn.execute(
                f"SELECT device_id FROM {table} WHERE ts=? AND device_id != ?",
                (bad_tick, "dtv-COM3-15"),
            ).fetchall()
            for table in ("dtv_samples", "ce_samples", "mtd_samples", "mr_samples")
        }
        assert not any(wrong_rows.values()), wrong_rows
        assert conn.execute("SELECT COUNT(*) FROM device_events").fetchone()[0] == 0
        assert conn.execute("SELECT COUNT(*) FROM dtv_samples").fetchone()[0] == 5
        assert conn.execute("SELECT COUNT(*) FROM ce_samples").fetchone()[0] == 4
        assert conn.execute("SELECT COUNT(*) FROM mr_samples").fetchone()[0] == 2
        assert conn.execute("SELECT presence FROM mtd_samples ORDER BY ts").fetchall() == [(1.0,), (0.0,)]
    # Archiving must not scrub the live UI.
    assert snaps[1]["dtv"][0]["room_temp"] == 21.0


def test_bad_mr_channel_is_not_replayed_as_new_sample(tmp_path: Path, monkeypatch):
    db = tmp_path / "devices_history.db"
    snap = _snapshot(time.time(), alarm=0, plant="run")
    mr = snap["mr"][0]
    mr["ok"] = True
    mr["channels"].append(dict(mr["channels"][0], ch=2, value=0.0))
    mr["channels"][0]["ok"] = False
    monkeypatch.setattr(logger, "live_snapshot", lambda: snap)
    monkeypatch.setenv("STAND_DEVICES_WIDGETS_PATH", str(tmp_path / "none.json"))
    reset_carel_event_state()
    logger.logger_tick(SimpleNamespace(backend="emmc", active_path=db), logger.LoggerState(), now_m=100.0)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT ch, value FROM mr_samples ORDER BY ch").fetchall() == [(2, 0.0)]
