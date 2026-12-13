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


@pytest.mark.parametrize("phase", ["a", "b", "c"])
@pytest.mark.parametrize("missing, kind", [
    ("current", "current_spike"), ("voltage", "voltage_up"),
])
def test_ce_recovery_baselines_one_quantity_on_one_phase(tmp_path, phase, missing, kind):
    db = tmp_path / "hist.db"
    start = 1_700_020_800
    phases = ("a", "b", "c")

    def reading(offset, voltage=230, current=1):
        snap = _ce(start + offset, voltage, current)
        snap["ce"][0]["voltage"] = dict.fromkeys(phases, voltage)
        snap["ce"][0]["current"] = dict.fromkeys(phases, current)
        return snap

    def record(snap):
        insert_sample(snap, path=db)
        return [(e["phase"], e["kind"]) for e in detect_ce_events(snap, path=db)]

    for i in range(10):
        insert_sample(reading(i), path=db)
    gap = reading(2000)
    gap["ce"][0][missing][phase] = None
    assert record(gap) == []

    # Other phases and the other quantity on the affected phase are still valid.
    expected = [(ph.upper(), event) for ph in phases for event in ("voltage_up", "current_spike")
                if (ph, event) != (phase, kind)]
    assert record(reading(2001, 260, 5)) == expected

    # Only the newly baselined channel changes. An exact 5% current rise is insufficient.
    boundary = reading(2002, 260, 5)
    if missing == "current":
        boundary["ce"][0]["current"][phase] = 5.25
    assert record(boundary) == []
    next_sample = reading(2003, 260, 5)
    next_sample["ce"][0][missing][phase] = 6 if missing == "current" else 280
    assert record(next_sample) == [(phase.upper(), kind)]


def test_ce_zero_current_is_a_valid_baseline(tmp_path):
    db = tmp_path / "hist.db"
    start = 1_700_020_800
    for i in range(10):
        insert_sample(_ce(start + i, 230), path=db)
    insert_sample(_ce(start + 2000, 230, 0), path=db)
    restored = _ce(start + 2001, 230, 5)
    insert_sample(restored, path=db)
    assert [e["kind"] for e in detect_ce_events(restored, path=db)] == ["current_spike"]


@pytest.mark.parametrize("missing", ["current", "voltage"])
def test_ce_failed_phase_control_keeps_live_value_but_leaves_history_gap(tmp_path, missing):
    db = tmp_path / "hist.db"
    start = 1_700_020_800
    for i in range(10):
        insert_sample(_ce(start + i, 230), path=db)
    controls = {"voltage_a": 230, "current_a": 1}
    key = missing + "_a"
    controls[key] = 5 if missing == "current" else 260
    gap = _cache(tmp_path, "ce02m3-COM2-14", controls, ok=True, errors={key: "r"})
    gap["ts"] = start + 10
    insert_sample(gap, path=db)
    assert gap["ce"][0][missing]["a"] == controls[key]
    assert detect_ce_events(gap, path=db) == []
    with closing(sqlite3.connect(db)) as conn:
        row = conn.execute(
            "SELECT voltage_a, current_a FROM ce_samples WHERE ts=?", (gap["ts"],),
        ).fetchone()
    assert row == ((230, None) if missing == "current" else (None, 1))
    controls[key] = 6 if missing == "current" else 280
    restored = _cache(tmp_path, "ce02m3-COM2-14", controls, ok=True, errors={})
    restored["ts"] = start + 11
    insert_sample(restored, path=db)
    assert detect_ce_events(restored, path=db) == []


def test_dtv_bad_preferred_channels_fall_back_and_recover(tmp_path):
    db = tmp_path / "dtv.db"
    controls = dict(temp_hdc1080=29, temp_bme280=0, humidity_hdc1080=81,
                    humidity_bme280=45, pressure_bme280_kpa=101, eco2_zmod=650,
                    tvoc_zmod=0.3, temp_ext=14, ext_temp_mode=5, light_pct=0, presence=1)
    failed = ("temp_hdc1080", "humidity_hdc1080", "pressure_bme280_kpa",
              "eco2_zmod", "tvoc_zmod", "ext_temp_mode", "presence")
    for i, faults in enumerate((failed, ())):
        snap = _cache(tmp_path, "dtv-COM4-3", controls, ok=True,
                      errors=dict.fromkeys(faults, "r"))
        snap["ts"] = 1700020800 + i
        insert_sample(snap, path=db)
        assert snap["dtv"][0]["room_temp"] == (0 if faults else 29)
    with closing(sqlite3.connect(db)) as conn:
        rows = conn.execute(
            "SELECT room_temp, temp_hdc1080, temp_bme280, humidity, humidity_hdc1080, "
            "pressure_mmhg, eco2_ppm, tvoc_mg_m3, temp_ext, light_pct, presence "
            "FROM dtv_samples ORDER BY ts").fetchall()
    assert rows == [(0, None, 0, 45, None, None, None, None, None, 0, None),
                    (29, 29, 0, 81, 81, 757.6, 650, 0.3, 14, 0, 1)]


def test_ce_power_frequency_and_energy_errors_skip_rollups(tmp_path):
    db = tmp_path / "ce.db"
    controls = dict(voltage_a=230, power_a=0, power_b=40, power_c=25, power_total=65,
                    frequency=50, energy_active_import=12000)
    bad = ("power_b", "power_total", "frequency", "energy_active_import")
    for i, errors in enumerate(((), bad, ())):
        controls["energy_active_import"] = (12000, 999999, 12500)[i]
        snap = _cache(tmp_path, "ce02m3-COM2-14", controls, ok=True,
                      errors=dict.fromkeys(errors, "r"))
        snap["ts"] = 1700020800 + i
        insert_sample(snap, path=db)
    with closing(sqlite3.connect(db)) as conn:
        assert conn.execute(
            "SELECT power_w_a, power_w_b, power_w_c, power_w_total, frequency_hz, "
            "energy_kwh_import FROM ce_samples ORDER BY ts").fetchall() == [
                (0, 40, 25, 65, 50, 12), (0, None, 25, None, None, None),
                (0, 40, 25, 65, 50, 12.5)]
        assert conn.execute(
            "SELECT pa_n, pb_n, pc_n, pt_n, e_delta FROM ce_roll ORDER BY grain"
        ).fetchall() == [(3, 2, 3, 2, 0.5)] * 2
