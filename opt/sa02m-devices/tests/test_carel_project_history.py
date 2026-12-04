"""Physical SQLite and logger entry points for both project rings."""
from contextlib import closing
import sqlite3
import time

from sa02m_devices import carel_history_profile as profile
from sa02m_devices import device_events, device_history_migrate, history_query, history_store, history_write
from sa02m_devices.history_writer import ArchiveWriter
from sa02m_devices.stand_devices import _build_carel


P1, P2 = profile.PROJECT_IDS
OTHER = "carel-COM4-9"


def dev(did=P1, **values):
    return {"id": did, "ok": True, **values}


def select(db, sql, params=()):
    with closing(sqlite3.connect(db)) as conn:
        return list(conn.execute(sql, params))


def insert(db, ts, *items):
    history_write.insert_carel_sample({"ts": ts, "carel": list(items)}, path=db)


def archive_tick(writer, ts, *units, mr=False):
    writer.add({"ts": ts, "carel": list(units)}, mr_due=mr)
    return writer.flush()


def test_change_quality_checkpoint_and_restart(tmp_path):
    db = tmp_path / "test.db"
    base = int(time.time()) - 300
    writer = ArchiveWriter(db, flush_every_s=1)
    def tick(dt, temp, percent=50, run=0, **kw):
        archive_tick(writer, base + dt, dev(supply_temp=temp, supply_fan_pct=percent, system_on=run, **kw))

    tick(0, 20)
    tick(1, 22)  # too soon, despite a large excursion
    tick(9, 20.14, 50.9)
    tick(10, 20.15, 51)
    tick(11, 22, 55, 1)  # discrete immediate, analog holds until 10 s elapsed
    writer.close()
    writer = ArchiveWriter(db, flush_every_s=1)
    tick(19, 22, 55, 1)
    tick(20, 22, 55, 1)
    tick(21, None, 55, 1)
    tick(22, 0, 55, 1)
    tick(59, 0.02, 55.5, 0)
    tick(60, 0.02, 55.5, 0)
    tick(61, 0.02, 55.5, 0, ok=False)
    tick(62, 0.02, 55.5, 0, ok=False)
    tick(63, 0.02, 55.5, 0)
    writer.close()
    assert select(db, "SELECT ts-?,supply_temp,supply_fan_pct,system_on FROM carel_samples ORDER BY ts", (base,)) == [
        (0,20,50,0),(10,20.15,51,0),(11,20.15,51,1),(20,22,55,1),(21,None,55,1),
        (22,0,55,1),(59,0,55,0),(60,0.02,55.5,0),(61,None,None,None),(63,0.02,55.5,0),
    ]
    assert not select(db, "SELECT * FROM device_events")


def test_live_probe_errors_and_ranges():
    raw = {"device": P1, "ts": time.time(), "controls": {
        "plant_state": "run", "alarm": 1, "alarm_count": 1, "pump": 2, "system_on": 1,
        "supply_fan_cmd": 0, "supply_fan_pct": -1, "heat_valve": 101,
        "fan_supply": 19.9, "fan_exhaust": 20, "setpoint": 100, "active_setpoint": 25.1,
        "outdoor_temp": -41.7, "room_temp": 0, "supply_temp": 0, "return_water_temp": 130,
        "alarm_word_301": 1 << 5,
    }, "errors": {"plant_state": "r", "alarm": "r", "system_on": "r"}}
    card = _build_carel(raw)
    for field in ("system_on", "alarm", "pump", "supply_fan_pct", "heat_valve", "fan_supply",
                  "setpoint", "room_temp", "return_water_temp"):
        assert card[field] is None, field
    assert card["plant_state"] == ""
    assert [card[k] for k in ("supply_temp", "outdoor_temp", "fan_exhaust", "active_setpoint", "supply_fan_cmd")] == [
        0, -41.7, 20, 25.1, 0,
    ]
    raw["ts"] -= 200
    assert not _build_carel(raw)["ok"]
    raw.pop("controls")
    assert _build_carel(raw)["id"] == P1
    assert _build_carel({**raw, "device": OTHER}) is None


def test_bounds_age_foreign_rows_and_full_transaction_rollback(tmp_path, monkeypatch):
    db = tmp_path / "ring.db"
    monkeypatch.setattr(profile, "MAX_ROWS", 3)
    monkeypatch.setattr(history_write, "RETENTION_S", 10)
    base = int(time.time()) - 100
    for t in range(8):
        insert(db, base+t, dev(system_on=t%2), dev(P2, system_on=t%2), dev(OTHER, system_on=t%2))
    conn = history_store._connect(db)
    conn.execute("BEGIN IMMEDIATE")
    history_write.insert_carel_sample({"ts":base+9, "carel":[dev(system_on=0)]}, conn=conn)
    conn.rollback()
    conn.close()
    for did, n in ((P1,3), (P2,3), (OTHER,8)):
        assert select(db, "SELECT ts-? FROM carel_samples WHERE device_id=? ORDER BY ts", (base,did)) == [
            (t,) for t in range(8-n,8)
        ]
    insert(db, base+80, dev(system_on=0))
    assert select(db, "SELECT ts-? FROM carel_samples WHERE device_id=?", (base,P1)) == [(80,)]
    assert select(db, "SELECT count(*) FROM carel_samples WHERE device_id=?", (OTHER,)) == [(8,)]


def test_sparse_series_keeps_quality_and_state_boundaries(tmp_path, monkeypatch):
    db = tmp_path / "chart.db"
    for ts, val in ((100,1),(160,1),(220,None),(240,1),(300,1),(400,0),(460,0)):
        insert(db, ts, dev(system_on=val, active_setpoint=21.5 if val is not None else None))
    monkeypatch.setattr(history_query, "resolve_time_range", lambda _: (110, 545, 600))
    def points(field):
        return history_query.history_carel(P1, metric=field, path=db)["series"][0]["points"]
    assert points("system_on") == [[110000,1],[160000,1],[220000,None],[240000,1],[300000,1],
                                  [375000,None],[400000,0],[460000,0],[535000,None]]
    temps = points("active_setpoint")
    assert [p for p in temps if p[1] is None] == [[220000,None],[375000,None],[535000,None]]
    assert all(v in (21.5,None) for _,v in temps)


def test_real_logger_bounds_events_including_equal_timestamp(tmp_path, monkeypatch):
    db = tmp_path / "events.db"
    monkeypatch.setattr(profile, "MAX_EVENTS", 3)
    base = int(time.time()) - 100
    device_events.reset_carel_event_state()
    writer = ArchiveWriter(db, flush_every_s=1)
    for t in range(6):
        state = {"alarm":t%2,"plant_state":"alarm" if t%2 else "run"}
        archive_tick(writer, base+t, *(dev(did, **state) for did in (P1,P2,OTHER)), mr=True)
    writer.close()
    assert select(db, "SELECT device_id,count(*) FROM device_events GROUP BY device_id ORDER BY device_id") == [
        (OTHER,10),(P1,3),(P2,3),
    ]
    assert select(db, "SELECT ts-? FROM device_events WHERE device_id=? ORDER BY ts,id", (base,P1)) == [(4,),(5,),(5,)]


def test_low_space_pinned_wal_leaves_rows_and_foreign_logger_continues(tmp_path, monkeypatch):
    db = tmp_path / "devices_history.db"
    base = time.time()
    with closing(history_store._connect(db)) as conn:
        conn.execute("PRAGMA journal_mode=WAL")
        conn.executemany("INSERT INTO carel_samples(ts,device_id,system_on) VALUES(?,?,1)",
                          ((base-4e6-k,P1) for k in range(12000)))
        conn.commit()
        conn.execute("PRAGMA wal_checkpoint(TRUNCATE)")
        with closing(sqlite3.connect(db)) as reader:
            reader.execute("BEGIN")
            assert reader.execute("SELECT count(*) FROM carel_samples").fetchone()[0] == 12000
            monkeypatch.setattr(profile.storage, "free_bytes", lambda _: profile.storage.MIN_FREE_BYTES + 300*1024)
            before = (tmp_path/"devices_history.db-wal").stat().st_size
            insert(db, base, dev(system_on=0))
            assert (tmp_path/"devices_history.db-wal").stat().st_size == before
            assert select(db, "SELECT count(*) FROM carel_samples") == [(12000,)]
    writer = ArchiveWriter(db, flush_every_s=1)
    for t in range(2):
        archive_tick(writer, base+t, dev(alarm=t), dev(OTHER, alarm=t), mr=True)
    writer.close()
    assert select(db, "SELECT DISTINCT device_id FROM device_events") == [(OTHER,)]


def test_rotation_merge_and_recovery_are_scoped_and_retryable(tmp_path, monkeypatch):
    db = tmp_path / "devices_history.db"
    monkeypatch.setattr(profile, "MAX_EVENTS", 3)
    monkeypatch.setattr(profile, "MAX_ROWS", 4)
    monkeypatch.setattr(history_store, "ROTATE_BYTES", 1)
    base = int(time.time()) - 100
    def fill(path, start, stop):
        wr = ArchiveWriter(path, flush_every_s=1)
        for t in range(start, stop):
            state = {"alarm":t%2,"system_on":t%2}
            archive_tick(wr, base+t, dev(**state), dev(OTHER, **state), mr=True)
        wr.close()
    fill(db, 0, 7)
    result = history_store.rotate_if_needed(db)
    old = result["archive"]
    assert select(old, "SELECT DISTINCT device_id FROM carel_samples") == [(OTHER,)]
    assert select(old, "SELECT DISTINCT device_id FROM device_events") == [(OTHER,)]
    assert select(db, "SELECT count(*) FROM carel_samples") == [(4,)]
    assert select(db, "SELECT count(*) FROM device_events") == [(3,)]
    src = tmp_path / "staging.db"
    fill(src, 5, 10)
    for _ in range(2):
        device_history_migrate.merge_db_into(src,db)
    assert select(db, "SELECT ts-? FROM carel_samples WHERE device_id=? ORDER BY ts", (base,P1)) == [(6,),(7,),(8,),(9,)]
    assert select(db, "SELECT ts-? FROM device_events WHERE device_id=? ORDER BY ts", (base,P1)) == [(7,),(8,),(9,)]
    assert select(old, "SELECT count(*) FROM carel_samples") == [(7,)]


def test_corrupt_foreign_rotation_does_not_block_other_units(tmp_path):
    db = tmp_path/"devices_history.db"
    bad = tmp_path/"devices_history_20260101_000000.db"
    bad.write_bytes(b"damaged archive")
    writer = ArchiveWriter(db, flush_every_s=1)
    archive_tick(writer, time.time(), dev(system_on=1), dev(OTHER, system_on=1), mr=True)
    writer.close()
    assert select(db, "SELECT device_id FROM carel_samples") == [(OTHER,)]
    assert bad.read_bytes() == b"damaged archive"


def test_legacy_mixed_archive_retry_after_interrupted_handoff(tmp_path):
    base = int(time.time()) - 43
    old, active = tmp_path / "devices_history_20000101_000000.db", tmp_path / "devices_history.db"
    with closing(sqlite3.connect(old)) as src:
        src.executescript("""
            CREATE TABLE carel_samples(ts REAL, device_id TEXT, metric TEXT, value REAL, unit TEXT,
                                       PRIMARY KEY(ts,device_id,metric));
            CREATE TABLE device_events(id INTEGER PRIMARY KEY, ts REAL, device_id TEXT, kind TEXT,
                phase TEXT, port_num INTEGER, addr INTEGER, value REAL, ref_value REAL, message TEXT);
            CREATE TRIGGER pause_retirement BEFORE DELETE ON carel_samples WHEN old.device_id='carel-p1'
                BEGIN SELECT RAISE(ABORT,'simulated interruption after destination commit'); END;
        """)
        src.executemany("INSERT INTO carel_samples VALUES (?,?,?,?,?)", [
            (base,P1,"supply_temp",-4,"°C"),(base,P1,"plant_state",1,""),(base,OTHER,"supply_temp",24,"°C"),
        ])
        src.execute("INSERT INTO device_events VALUES(1,?,?,'carel_alarm_on','',1,3,1,0,'E04')", (base,P1))
        src.commit()
    writer = ArchiveWriter(active, flush_every_s=1)
    archive_tick(writer, base+1, dev(system_on=1), dev(OTHER, system_on=1), mr=True)
    writer.close()
    assert select(old, "SELECT count(*) FROM carel_samples") == [(3,)]
    assert select(active, "SELECT supply_temp,plant_state FROM carel_samples WHERE device_id=?", (P1,)) == [(-4,1)]
    with closing(sqlite3.connect(old)) as conn:
        conn.execute("DROP TRIGGER pause_retirement")
    writer = ArchiveWriter(active, flush_every_s=1)
    archive_tick(writer, base+2, dev(system_on=1), dev(OTHER, system_on=1), mr=True)
    writer.close()
    assert select(old, "SELECT device_id,value FROM carel_samples") == [(OTHER,24)]
    assert select(active, "SELECT count(*) FROM carel_samples WHERE device_id=?", (P1,)) == [(2,)]
    assert select(active, "SELECT journal_generation,message FROM device_events WHERE device_id=?", (P1,)) == [
        ("legacy","E04"),
    ]


def test_wide_upgrade_and_project_api_contract(tmp_path):
    db = tmp_path / "wide.db"
    base = time.time() - 10
    with closing(sqlite3.connect(db)) as conn:
        conn.execute("CREATE TABLE carel_samples(ts REAL,device_id TEXT,supply_temp REAL,PRIMARY KEY(ts,device_id))")
        conn.execute("INSERT INTO carel_samples VALUES(?,?,?)", (base,OTHER,23))
        conn.commit()
    insert(db, base, dev(pump=1, active_setpoint=-1.4, supply_fan_cmd=0, supply_fan_pct=0,system_on=0))
    assert select(db, "SELECT active_setpoint,supply_fan_pct FROM carel_samples WHERE device_id=?", (OTHER,)) == [(None,None)]
    batch = history_query.history_carel_batch(P1, path=db)
    assert batch["explicit_gaps"] is True
    assert [next(m for m in batch["metrics"] if m["metric"] == field)["series"][0]["points"][0][1]
            for field in ("active_setpoint", "supply_fan_pct", "system_on", "pump", "supply_fan_cmd")] == [-1.4,0,0,1,0]
    assert "explicit_gaps" not in history_query.history_carel_batch(OTHER,path=db)


def test_clear_generation_stays_cleared_on_copy_and_rotated_recovery(tmp_path, monkeypatch):
    db = tmp_path / "devices_history.db"
    base = int(time.time()) - 10
    writer = ArchiveWriter(db, flush_every_s=1)
    archive_tick(writer, base, dev(alarm=0))
    archive_tick(writer, base+1, dev(alarm=1))
    writer.close()
    old = tmp_path / "devices_history_20010101_000000.db"
    with closing(sqlite3.connect(db)) as source, closing(sqlite3.connect(old)) as target:
        source.backup(target)
    assert device_events.clear_events(path=db) == 1
    writer = ArchiveWriter(db, flush_every_s=1)
    archive_tick(writer, base+2, dev(alarm=1))
    writer.close()
    assert not device_events.list_events(path=db)["events"]
    assert select(old, "SELECT count(*) FROM device_events") == [(0,)]


def test_default_row_cap_with_multiple_units(tmp_path):
    db = tmp_path / "full.db"
    base = int(time.time())
    cap = profile.MAX_ROWS
    with closing(history_store._connect(db)) as conn:
        for did in (P1,P2):
            conn.executemany("INSERT INTO carel_samples(ts,device_id,system_on) VALUES(?,?,0)",
                             ((base-i,did) for i in range(cap)))
        conn.commit()
    insert(db, base+1, dev(system_on=1), dev(P2,system_on=1))
    assert select(db, "SELECT device_id,count(*),min(ts),max(ts) FROM carel_samples GROUP BY device_id") == [
        (P1,cap,base-cap+2,base+1),(P2,cap,base-cap+2,base+1),
    ]


def test_default_event_ring_retention_and_index(tmp_path, monkeypatch):
    base = time.time()
    db = tmp_path / "events-cap.db"
    device_events.ensure_events_schema(db)
    cap = profile.MAX_EVENTS
    with closing(sqlite3.connect(db)) as conn:
        insert = ("INSERT INTO device_events(ts,device_id,kind,message) "
                  "VALUES(?,?, 'carel_plant_state','old')")
        for did in (P1,P2):
            conn.executemany(insert, ((base-i,did) for i in range(cap)))
        conn.execute(insert, (base-500, OTHER))
        conn.commit()
        for did in (P1,P2):
            with conn:
                assert device_events._insert_event(conn,ts=base+1,device_id=did,kind="carel_plant_state",
                                                   phase="",port_num=1,addr=4,value=1,ref_value=0,
                                                   message="new",cooldown_s=0)
        plan = conn.execute(
            f"EXPLAIN QUERY PLAN SELECT ts,id FROM device_events WHERE {profile.PROJECT_PREDICATE} "
            "AND device_id=? AND ts>=? ORDER BY ts DESC,id DESC LIMIT 1 OFFSET ?", (P1,0,cap),
        ).fetchall()
        assert any("idx_project_events_ts" in row[-1] for row in plan)
        assert all("TEMP B-TREE" not in row[-1] for row in plan)
        assert conn.execute("SELECT count(*) FROM device_events WHERE device_id=?", (P1,)).fetchone() == (cap,)
        monkeypatch.setattr(history_store, "EVENT_RETENTION_S", 5)
        with conn:
            assert device_events._insert_event(conn,ts=base+3,device_id=P1,kind="carel_plant_state",
                                              phase="",port_num=1,addr=4,value=0,ref_value=1,
                                              message="newer",cooldown_s=0)
        assert dict(conn.execute("SELECT device_id,count(*) FROM device_events GROUP BY device_id")) == {
            P1:5, P2:cap, OTHER:1,
        }
