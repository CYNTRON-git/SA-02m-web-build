"""Validate the cache to SQLite boundary, including recovery in the same batch."""

import json
import sqlite3
import time
from contextlib import closing

import pytest

from sa02m_devices.device_events import detect_ce_events, reset_carel_event_state
from sa02m_devices.history_write import insert_mtd_sample, insert_sample
from sa02m_devices.history_writer import ArchiveWriter
from sa02m_devices.stand_devices import STALE_S, live_snapshot


def _cache(root, did, controls, *, age=0, **metadata):
    (root / (did + ".json")).write_text(json.dumps({
        "device": did, "ts": time.time() - age, "controls": controls, **metadata,
    }))
    return live_snapshot(root)


def test_carel_ignores_offline_and_stale_but_detects_real_recovery(tmp_path):
    reset_carel_event_state()
    db = tmp_path / "history.db"
    writer = ArchiveWriter(db, flush_every_s=30)
    start = time.time() - 40
    try:
        for i, (online, age) in enumerate(((True, 0), (False, 0), (True, STALE_S + 5), (True, 0))):
            snap = _cache(tmp_path, "carel-COM3-1", {
                "alarm": int(i > 0), "plant_state": "alarm" if i else "run", "supply_temp": 21,
            }, age=age, ok=online)
            assert snap["carel"][0]["ok"] == (i in (0, 3))
            snap["ts"] = start + i * 10
            writer.add(snap, mr_due=True)
        events = writer.flush(now_m=100)
    finally:
        writer.close()
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute("SELECT ts, alarm FROM carel_samples ORDER BY ts").fetchall() == [
            (start, 0), (start + 30, 1),
        ]
    assert [(e["ts"], e["kind"]) for e in events] == [
        (start + 30, "carel_alarm_on"), (start + 30, "carel_plant_state"),
    ]


@pytest.mark.parametrize("failed, expected", [
    (["presence_status"], [(None, 0, 1.25)]),
    (["illuminance"], [(1, None, 1.25)]),
    (["target_distance"], [(1, 0, None)]),
    (["presence_status", "illuminance", "target_distance"], []),
    ([], [(1, 0, 1.25)]),
])
def test_mtd_partial_error_preserves_card_and_good_channels(tmp_path, failed, expected):
    db = tmp_path / "history.db"
    snap = _cache(tmp_path, "mtdx62-mb-COM3-20", {
        "presence_status": 1, "illuminance": 0, "target_distance": 1.25,
    }, ok=True, errors={key: "r" for key in failed})
    insert_mtd_sample(snap, path=db)
    assert snap["mtd"][0]["presence"] == 1
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute(
            "SELECT presence, illuminance_lux, target_distance_m FROM mtd_samples"
        ).fetchall() == expected


def _ce(ts, voltage, current=1):
    return {"ts": ts, "ce": [{
        "ok": True, "id": "ce02m3-COM2-14",
        "voltage": {"a": voltage}, "current": {"a": current},
    }]}


@pytest.mark.parametrize("gap, kinds", [
    (STALE_S, ["voltage_up"]), (STALE_S + 1, []), (3600, []),
])
def test_ce_writer_limits_jump_comparisons_and_resumes(tmp_path, gap, kinds):
    start = time.time() - 4000
    writer = ArchiveWriter(tmp_path / "hist.db", flush_every_s=30)
    try:
        for snap in (_ce(start, 230), _ce(start + gap, 260), _ce(start + gap + 1, 230)):
            writer.add(snap, mr_due=False)
        events = writer.flush(now_m=100)
    finally:
        writer.close()
    assert [e["kind"] for e in events] == kinds + ["voltage_down"]


@pytest.mark.parametrize("gap, expected", [
    (600, ["voltage_up", "current_spike"]), (601, []), (3600, []),
])
def test_ce_sparse_series_limits_voltage_and_current_events(tmp_path, gap, expected):
    db = tmp_path / "hist.db"
    # Fixed morning UTC keeps the series in one Moscow calendar day.
    start = 1_700_020_800
    for i in range(10):
        insert_sample(_ce(start + i, 230), path=db)
    restored = _ce(start + 9 + gap, 260, 5)
    insert_sample(restored, path=db)
    assert [e["kind"] for e in detect_ce_events(restored, path=db)] == expected
