"""Live snapshot ДТВ / СЭ-02м-3 / MR-02m AI / Carel / MTD262-MB для вкладки «Устройства».

Источник: кэш sa02m-modbus-mqtt (`/run/sa02m-modbus-mqtt/<id>.json`).
Все устройства dtv-* / ce02m3-* / carel-* / mtdx62-mb-* из кэша → виджеты; MR — только AI.
Подпись «№ addr порт N».
"""

from __future__ import annotations

import ipaddress
import json
import math
import os
import re
import stat
import time
from pathlib import Path
from typing import Any

DEFAULT_CACHE_DIR = Path(
    os.environ.get("SA02M_MQTT_CACHE_DIR", "/run/sa02m-modbus-mqtt")
)
STALE_S = float(os.environ.get("STAND_DEVICES_STALE_S", "90"))
KPA_TO_MMHG = 7.50061683

_DTV_TEMP_KEYS = (
    "temp_hdc1080",
    "temp_mcp9808",
    "temp_bme280",
    "temp_ds18b20",
    "temp_bme680",
)
_DTV_RH_KEYS = ("humidity_hdc1080", "humidity_bme280", "humidity_bme680")
_DTV_ECO2_KEYS = ("eco2_zmod", "eco2_bme680")
_DTV_PRESS_KPA_KEYS = ("pressure_bme280_kpa", "pressure_bme680_kpa")

# Per-sensor rosters for the ДТВ multi-sensor metrics, in the SAME priority order
# as the first-available _DTV_*_KEYS above. Each entry: (control key, chip label).
# The chip label is the caption the card rotates through and the series name in
# the chart; it also keys the archive column (device_history_db._DTV_SENSOR_*).
# The first-available scalars (room_temp/humidity/eco2_ppm/pressure_mmhg) are kept
# unchanged; these lists carry EVERY present sensor so the card can cycle them and
# the logger can archive all of them. tvoc (single ZMOD4410) stays scalar.
_DTV_TEMP_SENSORS = (
    ("temp_hdc1080", "HDC1080"),
    ("temp_mcp9808", "MCP9808"),
    ("temp_bme280", "BME280"),
    ("temp_ds18b20", "DS18B20"),
    ("temp_bme680", "BME680"),
)
_DTV_RH_SENSORS = (
    ("humidity_hdc1080", "HDC1080"),
    ("humidity_bme280", "BME280"),
    ("humidity_bme680", "BME680"),
)
_DTV_ECO2_SENSORS = (
    ("eco2_zmod", "ZMOD4410"),
    ("eco2_bme680", "BME680"),
)
# Pressure sensors publish kPa; the list values are converted to mmHg to match the
# `pressure_mmhg` scalar and the archive `pressure_*` columns.
_DTV_PRESS_SENSORS = (
    ("pressure_bme280_kpa", "BME280"),
    ("pressure_bme680_kpa", "BME680"),
)

# External analog temperature input (DTV Holding reg 6, code 0..7, EEPROM). Its
# TYPE selects the caption the card cycles for temp_ext: 0=Off (hidden); 1..4 =
# NTC10k families (B3950/B3988/B3435/B3470); 5..7 = Pt1000 (α385/1000П/1000М).
# The bridge publishes the code as `ext_temp_mode`. Homes: ../cyntron-dtv
# MODBUS_VARIABLES.txt reg 6 (mode map), Core/Inc/analog_input_table.h (sentinels).
_DTV_EXT_MODE_LABEL = {
    1: "NTC10k", 2: "NTC10k", 3: "NTC10k", 4: "NTC10k",
    5: "Pt1000", 6: "Pt1000", 7: "Pt1000",
}
# Firmware break/open-circuit sentinels the external channel publishes per NTC
# mode: on an open/short the analog table clamps to its UNDER/OVER limit
# (×0.1 °C → °C). B3950/B3988/B3470 clamp to −55.0/125.0; B3435 to −50.0/105.0.
# A Pt1000 open publishes 0 °C (indistinct from a real 0), so Pt1000 has no
# distinct sentinel — modes 5..7 are absent from this map and rely on the band.
_DTV_EXT_BREAK = {
    1: (-55.0, 125.0), 2: (-55.0, 125.0),
    3: (-50.0, 105.0), 4: (-55.0, 125.0),
}
_DTV_EXT_BREAK_EPS = 0.5   # published temp is quantized to 0.1 °C; clamp is exact
_DTV_EXT_MIN_C = -60.0     # sane external floor (below any table UNDER sentinel)
_DTV_EXT_MAX_C = 130.0     # sane external ceil (above any table OVER sentinel)

# RS-485: `<family>-COM<n>-<addr>`. Network forms: `carel-tcp-…` and
# `spodes-tcp-…` — the host with dots as underscores, no COM port.
_ID_RE = re.compile(
    r"^(?:(?P<prefix>dtv|ce02m3|mr02m|carel|mtdx62-mb|spodes)"
    r"-COM(?P<port>\d+)-(?P<addr>\d+)"
    r"|(?P<tcp_prefix>carel|spodes)-tcp-"
    r"(?P<host>[0-9]{1,3}(?:_[0-9]{1,3}){3})-(?P<tcp_addr>[0-9]+))$",
    re.IGNORECASE,
)

# MR-02m analog modules that get an AI card, module_type name → AI channel count.
# The count is authoritative (a disabled channel still gets its fixed-grid cell),
# never re-counted from the published ai_* controls. A module_type NOT in this map
# (14DI / 16DO / 12AO / 12DI / …) is not AI-bearing → no card (see _build_mr).
_MR_AI_COUNT_BY_TYPE = {
    "6AI6AO": 6,
    "12AI": 12,
    "6AI2AO": 6,
}


def _f(val: Any) -> float | None:
    """A control as a finite float, else None. float() alone accepts "nan" /
    "inf", which json.dumps writes as NaN / Infinity — tokens JSON.parse
    rejects, so one bad control would blank the whole Devices tab."""
    if val is None or val == "":
        return None
    try:
        out = float(val)
    except (TypeError, ValueError):
        return None
    return out if math.isfinite(out) else None


def _int_or_none(val: Any) -> int | None:
    """Parse a control to int (via float, so «5.0» parses); None on absent/junk.

    Distinct from `_int` (which defaults to 0 = «Off») — an unpublished
    `ext_temp_mode` must read «unknown» (hide the entry), never «Off»."""
    v = _f(val)
    return None if v is None else int(v)


def _dtv_ext_entry(controls: dict[str, Any]) -> dict[str, Any] | None:
    """External-temp roster entry (DTV Holding reg-6 mode + Input reg-6 value), or
    None when it must not show.

    Omitted when: the channel is Off (mode 0), the mode is unset/out-of-range
    (old bridge, or a code the firmware rejects), the value is a break sentinel
    (an NTC open/short clamped to the analog table's UNDER/OVER limit), or the
    value is outside a sane external band. The caption is dynamic — NTC10k
    (modes 1..4) or Pt1000 (5..7) — so this cannot go through `_sensor_list`
    (which takes a static chip label); the caller appends it to `temp_sensors`
    explicitly, AFTER the onboard sensors."""
    mode = _int_or_none(controls.get("ext_temp_mode"))
    label = _DTV_EXT_MODE_LABEL.get(mode) if mode is not None else None
    if label is None:   # Off (0), unset, or out-of-range code → hide
        return None
    val = _f(controls.get("temp_ext"))
    if val is None or val < _DTV_EXT_MIN_C or val > _DTV_EXT_MAX_C:
        return None
    band = _DTV_EXT_BREAK.get(mode)
    if band is not None:
        under, over = band
        if (abs(val - under) <= _DTV_EXT_BREAK_EPS
                or abs(val - over) <= _DTV_EXT_BREAK_EPS):
            return None
    return {"t": label, "v": round(val, 1)}


def _dtv_distance_cm(controls: dict[str, Any]) -> float | None:
    """LD2412 «расстояние до объекта» (см). moving_distance републикуется раз в
    ~1 с и живо для движущейся цели; still/detect обновляются реже (событие / ~30 с
    страховка). Берём первое ненулевое: живой moving → detect → still."""
    for _k in ("moving_distance", "detect_distance", "still_distance"):
        v = _f(controls.get(_k))
        if v is not None and v > 0:
            return v
    return None


def _first_float(
    controls: dict[str, Any],
    keys: tuple[str, ...],
    *,
    lo: float | None = None,
    hi: float | None = None,
) -> float | None:
    for key in keys:
        v = _f(controls.get(key))
        if v is None:
            continue
        if lo is not None and v < lo:
            continue
        if hi is not None and v > hi:
            continue
        return v
    return None


def _sensor_list(
    controls: dict[str, Any],
    spec: tuple[tuple[str, str], ...],
    *,
    lo: float | None = None,
    hi: float | None = None,
    scale: float | None = None,
    decimals: int | None = None,
) -> list[dict[str, Any]]:
    """Present-sensor roster [{"t": chip, "v": value}] in ``spec`` (priority) order.

    A sensor whose control is missing or out of the [lo, hi] plausibility band is
    omitted, so the card only cycles through sensors that actually reported. When
    ``scale`` is given the raw value is multiplied (kPa→mmHg) and rounded to
    ``decimals`` — matching the corresponding scalar's units.
    """
    out: list[dict[str, Any]] = []
    for key, chip in spec:
        v = _f(controls.get(key))
        if v is None:
            continue
        if lo is not None and v < lo:
            continue
        if hi is not None and v > hi:
            continue
        if scale is not None:
            v = v * scale
            if decimals is not None:
                v = round(v, decimals)
        out.append({"t": chip, "v": v})
    return out


def _fmt_age(age: float | None) -> str:
    if age is None:
        return "—"
    if age < 5:
        return "только что"
    if age < 60:
        return f"{int(age)} с назад"
    if age < 3600:
        return f"{int(age // 60)} мин назад"
    return f"{age / 3600:.1f} ч назад"


def _age_s(ts: Any, mtime: float | None = None) -> float | None:
    now = time.time()
    try:
        t = float(ts)
    except (TypeError, ValueError):
        t = None
    if t is not None:
        age = now - t
        if age < -3600:
            return 0.0
        if age < 0:
            return 0.0
        if age < 86400 * 30:
            return round(age, 1)
    if mtime is not None:
        return round(max(0.0, now - mtime), 1)
    return None


def parse_device_id(device_id: str) -> dict[str, Any]:
    """Разобрать ``dtv-COM4-3`` / ``ce02m3-COM2-14`` → port_num, addr, kind.

    ``carel-tcp-192_168_1_50-1`` → kind carel, addr, host «192.168.1.50»,
    port_num None (a Modbus TCP device has no COM port).
    """
    m = _ID_RE.match(str(device_id or "").strip())
    if not m:
        return {
            "kind": "",
            "port_num": None,
            "addr": None,
            "com": "",
        }
    if m.group("host"):
        tcp_prefix = (m.group("tcp_prefix") or "").lower()
        return {
            "kind": "spodes" if tcp_prefix == "spodes" else "carel",
            "port_num": None,
            "addr": int(m.group("tcp_addr")),
            "com": "",
            "host": m.group("host").replace("_", "."),
        }
    prefix = m.group("prefix").lower()
    port_num = int(m.group("port"))
    addr = int(m.group("addr"))
    if prefix == "dtv":
        kind = "dtv"
    elif prefix == "mr02m":
        kind = "mr"
    elif prefix == "carel":
        kind = "carel"
    elif prefix == "mtdx62-mb":
        kind = "mtd"
    elif prefix == "spodes":
        kind = "spodes"
    elif prefix == "ce02m3":
        kind = "ce"
    else:
        # An unknown prefix is not a СЭ. The old else painted every miss as CE.
        kind = ""
    return {
        "kind": kind,
        "port_num": port_num,
        "addr": addr,
        "com": f"COM{port_num}",
    }


def _sample_meta(raw, device_id):
    if not raw or "poll_location" not in raw:
        coords = parse_device_id(device_id)
        coords.pop("kind", None)
        return dict(coords, location_source="legacy_id")
    unknown = {"com": "", "port_num": None, "addr": None, "location_source": "unknown"}
    loc = raw["poll_location"]
    if not isinstance(loc, dict) or type(loc.get("addr")) is not int or not 1 <= loc["addr"] <= 16383:
        return unknown
    if set(loc) == {"com", "addr"} and isinstance(loc["com"], str) and re.fullmatch(r"COM[1-5]", loc["com"]):
        return dict(loc, port_num=int(loc["com"][-1]), location_source="sample")
    if set(loc) == {"host", "addr"} and isinstance(loc["host"], str):
        try:
            host = str(ipaddress.IPv4Address(loc["host"]))
        except ValueError:
            return unknown
        return dict(loc, host=host, com="", port_num=None, location_source="sample")
    return unknown


def device_label(kind: str, addr: int | None, port_num: int | None, *, host: str = "") -> str:
    """Подпись виджета: ``СЭ-02м-3 № 14 порт 2``."""
    if kind == "dtv":
        sku = "ДТВ-RS-485"
    elif kind == "carel":
        sku = "Carel"
    elif kind == "mr":
        sku = "MR-02m"
    elif kind == "mtd":
        sku = "MTD262-MB"
    elif kind == "spodes":
        sku = "Меркурий"
    else:
        sku = "СЭ-02м-3"
    a = "—" if addr is None else str(addr)
    if host:
        return f"{sku} № {a} · {host}"
    p = "—" if port_num is None else str(port_num)
    return f"{sku} № {a} порт {p}"


def _load_cache(path: Path) -> dict[str, Any] | None:
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), encoding="utf-8") as fh:
            st = os.fstat(fh.fileno())
            if not stat.S_ISREG(st.st_mode):
                return None
            data = json.load(fh)
    except (OSError, ValueError):
        return None
    if not isinstance(data, dict):
        return None
    if "observed_at" in data:
        ts = data["observed_at"]
        # New writers distinguish a tracked result from a file or writeback heartbeat.
        data["ts"] = ts if type(ts) in (float, int) and 0 < ts <= time.time() else None
        if data["ts"] is None:
            data["ok"] = False
        data.pop("_mtime", None)
    else:
        data["_mtime"] = st.st_mtime
    return data


def _sample_age(raw):
    if "observed_at" in raw:
        ts = raw.get("ts")
        return round(time.time() - ts, 1) if ts is not None else None
    return _age_s(raw.get("ts"), raw.get("_mtime"))


def _empty_dtv(device_id: str = "") -> dict[str, Any]:
    meta = _sample_meta(None, device_id)
    kind = "dtv"
    return {
        "id": device_id or "",
        "kind": kind,
        "sku": "ДТВ-RS-485",
        "label": device_label(kind, meta.get("addr"), meta.get("port_num")),
        "title": device_label(kind, meta.get("addr"), meta.get("port_num")),
        **meta,
        "ok": False,
        "ts": None,
        "age_s": None,
        "age_label": "нет данных",
        "room_temp": None,
        "humidity": None,
        "eco2_ppm": None,
        "tvoc_mg_m3": None,
        "pressure_mmhg": None,
        "temp_sensors": [],
        "humidity_sensors": [],
        "eco2_sensors": [],
        "pressure_sensors": [],
        "light_pct": None,
        "presence": None,
        "moving_distance_cm": None,
        "still_distance_cm": None,
        "detect_distance_cm": None,
        "distance_cm": None,
        "alerts": [],
    }


def _empty_ce(device_id: str = "") -> dict[str, Any]:
    meta = _sample_meta(None, device_id)
    kind = "ce"
    return {
        "id": device_id or "",
        "kind": kind,
        "sku": "СЭ-02м-3",
        "label": device_label(kind, meta.get("addr"), meta.get("port_num")),
        "title": device_label(kind, meta.get("addr"), meta.get("port_num")),
        **meta,
        "ok": False,
        "ts": None,
        "age_s": None,
        "age_label": "нет данных",
        "voltage": {"a": None, "b": None, "c": None},
        "current": {"a": None, "b": None, "c": None},
        "power_w": {"a": None, "b": None, "c": None, "total": None},
        "frequency_hz": None,
        "energy_kwh_import": None,
        "alerts": [],
    }


def _build_dtv(raw: dict[str, Any] | None, *, fallback_id: str = "") -> dict[str, Any]:
    if not raw:
        return _empty_dtv(fallback_id)
    controls = raw.get("controls") if isinstance(raw.get("controls"), dict) else {}
    device_id = str(raw.get("device") or fallback_id or "")
    meta = _sample_meta(raw, device_id)
    age = _sample_age(raw)
    ok_flag = bool(raw.get("ok", True)) and bool(controls)
    if age is not None and age > STALE_S:
        ok_flag = False
    # Retained values from an errored input are not samples. Filter before
    # choosing the preferred chip, composing sensor lists and converting units.
    errors = raw.get("errors")
    if isinstance(errors, dict) and errors:
        controls = {key: value for key, value in controls.items() if not errors.get(key)}
        ok_flag = ok_flag and bool(controls)
    press_kpa = _first_float(controls, _DTV_PRESS_KPA_KEYS, lo=50.0, hi=120.0)
    # Onboard 5 temp sensors (band −40..85), then the external analog input
    # appended AFTER them when present, not Off, and not a break sentinel. The
    # external entry bypasses the onboard band (industrial range is wider) and
    # carries a mode-dynamic caption; the onboard 5 stay byte-identical.
    temp_sensors = _sensor_list(controls, _DTV_TEMP_SENSORS, lo=-40.0, hi=85.0)
    ext_entry = _dtv_ext_entry(controls)
    if ext_entry is not None:
        temp_sensors.append(ext_entry)
    label = device_label("dtv", meta.get("addr"), meta.get("port_num"), host=meta.get("host", ""))
    return {
        "id": device_id,
        "kind": "dtv",
        "sku": "ДТВ-RS-485",
        "label": label,
        "title": label,
        **meta,
        "ok": ok_flag,
        "ts": raw.get("ts"),
        "age_s": age,
        "age_label": _fmt_age(age),
        "room_temp": _first_float(controls, _DTV_TEMP_KEYS, lo=-40.0, hi=85.0),
        "humidity": _first_float(controls, _DTV_RH_KEYS, lo=0.0, hi=100.0),
        "eco2_ppm": _first_float(controls, _DTV_ECO2_KEYS, lo=0.0, hi=100000.0),
        "tvoc_mg_m3": _f(controls.get("tvoc_zmod")),
        "pressure_mmhg": (
            None if press_kpa is None else round(press_kpa * KPA_TO_MMHG, 1)
        ),
        "temp_sensors": temp_sensors,
        "humidity_sensors": _sensor_list(
            controls, _DTV_RH_SENSORS, lo=0.0, hi=100.0
        ),
        "eco2_sensors": _sensor_list(
            controls, _DTV_ECO2_SENSORS, lo=0.0, hi=100000.0
        ),
        "pressure_sensors": _sensor_list(
            controls,
            _DTV_PRESS_SENSORS,
            lo=50.0,
            hi=120.0,
            scale=KPA_TO_MMHG,
            decimals=1,
        ),
        "light_pct": _f(controls.get("light_pct")),
        "presence": _f(controls.get("presence")),
        "moving_distance_cm": _f(controls.get("moving_distance")),
        "still_distance_cm": _f(controls.get("still_distance")),
        "detect_distance_cm": _f(controls.get("detect_distance")),
        "distance_cm": _dtv_distance_cm(controls),
        "alerts": [],
    }


# Three decimals = one Wh of the register. The archive (`ce_samples`) and the
# hourly ΔE bars read this value as stored, so a coarser rounding here zeroes
# every hour of a small load (≈32 W ≈ 0.03 kWh/h read as 0 at one decimal).
# Mercury (СПОДЭС) cards reuse `_build_ce`, so they share it.
CE_ENERGY_DECIMALS = 3
_CE_PHASE_KEYS = tuple(f"{metric}_{phase}" for metric in ("voltage", "current") for phase in "abc")


def ce_phase_readings(card: dict[str, Any], metric: str) -> dict[str, Any]:
    """Exclude retained values with read errors from both archival and event comparisons."""
    values = card.get(metric)
    if not isinstance(values, dict):
        return {}
    failed = card.get("invalid_metrics")
    if not failed:
        return values
    return {ph: v for ph, v in values.items() if f"{metric}_{ph}" not in failed}


def _energy_kwh(e_wh: float | None, decimals: int) -> float | None:
    """`energy_active_import` / 1000, rounded to `decimals`.

    The value is the Wh the bridge publishes (unit and conversion: one home,
    docs/contracts/ce-energy-mqtt.md); the daemon stores it as is, at Wh
    resolution (three decimals of kWh).
    """
    return None if e_wh is None else round(e_wh / 1000.0, decimals)


def _build_ce(raw: dict[str, Any] | None, *, fallback_id: str = "") -> dict[str, Any]:
    if not raw:
        return _empty_ce(fallback_id)
    controls = raw.get("controls") if isinstance(raw.get("controls"), dict) else {}
    device_id = str(raw.get("device") or fallback_id or "")
    meta = _sample_meta(raw, device_id)
    age = _sample_age(raw)
    ok_flag = bool(raw.get("ok", True)) and bool(controls)
    if age is not None and age > STALE_S:
        ok_flag = False
    errors = raw.get("errors") if isinstance(raw.get("errors"), dict) else {}
    # Phase currents and voltages retain their last values for diagnostics.
    # The remaining measurements feed both raw and aggregated history.
    def measurement(key: str) -> float | None:
        return None if errors.get(key) else _f(controls.get(key))

    e_wh = measurement("energy_active_import")
    label = device_label("ce", meta.get("addr"), meta.get("port_num"), host=meta.get("host", ""))
    return {
        "id": device_id,
        "kind": "ce",
        "sku": "СЭ-02м-3",
        "label": label,
        "title": label,
        **meta,
        "ok": ok_flag,
        "ts": raw.get("ts"),
        "age_s": age,
        "age_label": _fmt_age(age),
        "voltage": {
            "a": _f(controls.get("voltage_a")),
            "b": _f(controls.get("voltage_b")),
            "c": _f(controls.get("voltage_c")),
        },
        "current": {
            "a": _f(controls.get("current_a")),
            "b": _f(controls.get("current_b")),
            "c": _f(controls.get("current_c")),
        },
        "power_w": {
            "a": measurement("power_a"),
            "b": measurement("power_b"),
            "c": measurement("power_c"),
            "total": measurement("power_total"),
        },
        "frequency_hz": measurement("frequency"),
        "energy_kwh_import": _energy_kwh(e_wh, CE_ENERGY_DECIMALS),
        "invalid_metrics": [key for key in _CE_PHASE_KEYS if errors.get(key)],
        "alerts": [],
    }


def _build_spodes(raw: dict[str, Any] | None, *, fallback_id: str = "") -> dict[str, Any]:
    """Same live fields as a СЭ card. Energy stays Wh/1000 → kWh. Own label."""
    card = _build_ce(raw, fallback_id=fallback_id)
    device_id = str(card.get("id") or fallback_id or "")
    meta = _sample_meta(raw, device_id)
    if meta.get("host"):
        addr = "—" if meta.get("addr") is None else str(meta.get("addr"))
        label = f"Меркурий № {addr} · {meta['host']}"
    else:
        label = device_label("spodes", meta.get("addr"), meta.get("port_num"))
    controls = {}
    if isinstance(raw, dict) and isinstance(raw.get("controls"), dict):
        controls = raw["controls"]
    card.update({
        "kind": "spodes",
        "sku": "Меркурий",
        "label": label,
        "title": label,
        **meta,
        "host": meta.get("host") or "",
        "association": str(controls.get("association") or ""),
    })
    return card


def _int(val: Any, default: int = 0) -> int:
    try:
        return int(str(val).strip())
    except (TypeError, ValueError):
        return default


def _build_mr(
    raw: dict[str, Any] | None, *, fallback_id: str = ""
) -> dict[str, Any] | None:
    """Read-only AI card for an MR-02m analog module (6AI6AO / 12AI / 6AI2AO).

    Returns ``None`` when the device is not an AI-bearing module — a DI/DO/AO
    MR-02m (14DI, 16DO, 12AO, …) shares the ``mr02m-COM<p>-<a>`` id space but must
    NOT get a card (the module_type is not in _MR_AI_COUNT_BY_TYPE), and a device
    whose module_type has not been published yet cannot be classified. Unlike
    ДТВ/СЭ (kind is fixed by the id prefix), an MR-02m's analog subtype lives only
    in the cached ``module_type`` control, so there is no id-only «empty» card to
    build — hence no ``_empty_mr`` counterpart to _empty_dtv/_empty_ce.
    """
    if not raw:
        return None
    controls = raw.get("controls") if isinstance(raw.get("controls"), dict) else {}
    module_type = str(controls.get("module_type") or "").strip()
    ai_count = _MR_AI_COUNT_BY_TYPE.get(module_type)
    if not ai_count:
        return None

    units = raw.get("units") if isinstance(raw.get("units"), dict) else {}
    sensor_types = (
        raw.get("sensor_types") if isinstance(raw.get("sensor_types"), dict) else {}
    )
    errors = raw.get("errors") if isinstance(raw.get("errors"), dict) else {}

    device_id = str(raw.get("device") or fallback_id or "")
    meta = _sample_meta(raw, device_id)
    age = _sample_age(raw)
    # Staleness mirrors _build_dtv/_build_ce: age is the signal. A missing OR None
    # online flag ("ok") is «unknown», not «offline» — the bench 12AI publishes a
    # None flag while fresh and must read online (coordinator note, board 1.135).
    ok_raw = raw.get("ok", True)
    ok_flag = (True if ok_raw is None else bool(ok_raw)) and bool(controls)
    if age is not None and age > STALE_S:
        ok_flag = False

    channels: list[dict[str, Any]] = []
    for ch in range(1, ai_count + 1):
        key = f"ai_{ch}"
        sensor_code = _int(sensor_types.get(key), 0)
        err = str(errors.get(key) or "")
        enabled = sensor_code != 0  # code 0 = «Выключен»
        ch_ok = err == ""
        # A transient per-channel read error must NOT blank the value — controls
        # still holds the last good reading. Mirror _build_dtv/_build_ce: read
        # controls directly, let device-level age > STALE_S be the «data is old»
        # signal. ch_ok is surfaced (below) for a future per-cell indicator only.
        value = _f(controls.get(key)) if enabled else None
        channels.append({
            "ch": ch,
            "value": value,
            "unit": str(units.get(key) or ""),
            "sensor_code": sensor_code,
            "enabled": enabled,
            "ok": ch_ok,
        })

    a = meta.get("addr")
    p = meta.get("port_num")
    label = (
        f"MR-02m {module_type} № "
        f"{'—' if a is None else a} порт {'—' if p is None else p}"
    )
    if meta.get("host"):
        label = f"MR-02m {module_type} № {a} · {meta['host']}"
    return {
        "id": device_id,
        "kind": "mr",
        "sku": "MR-02m",
        "module_type": module_type,
        "ai_count": ai_count,
        "label": label,
        "title": label,
        **meta,
        "ok": ok_flag,
        "ts": raw.get("ts"),
        "age_s": age,
        "age_label": _fmt_age(age),
        "channels": channels,
        "alerts": [],
    }


def _carel_family(controls: dict[str, Any]) -> str:
    """uAria publishes fan_step; c.pCOmini publishes sys_mode / fan_supply."""
    if controls.get("fan_step") is not None and str(controls.get("fan_step")) != "":
        return "uaria"
    return "crst"


def _carel_metric(
    controls: dict[str, Any], errors: dict[str, Any], key: str
) -> float | None:
    """Skip a probe the PLC marked unread ('r') — unfitted outdoor/room."""
    if errors.get(key):
        return None
    return _f(controls.get(key))


# Russian words for the wire plant_state (sa02m_carel PLANT_RUN/STOP/ALARM);
# the events journal reads the same map for its «was → now» message.
CAREL_PLANT_RU = {"run": "Работает", "stop": "Остановлена", "alarm": "Авария"}


def _build_carel(
    raw: dict[str, Any] | None, *, fallback_id: str = ""
) -> dict[str, Any] | None:
    """Card for a Carel AHU (c.pCOmini / uAria) from the MQTT cache file."""
    if not raw:
        return None
    controls = raw.get("controls") if isinstance(raw.get("controls"), dict) else {}
    if not controls:
        return None
    errors = raw.get("errors") if isinstance(raw.get("errors"), dict) else {}
    device_id = str(raw.get("device") or fallback_id or "")
    meta = _sample_meta(raw, device_id)
    age = _sample_age(raw)
    ok_raw = raw.get("ok", True)
    ok_flag = (True if ok_raw is None else bool(ok_raw)) and bool(controls)
    if age is not None and age > STALE_S:
        ok_flag = False
    family = _carel_family(controls)
    sku = "Carel uAria" if family == "uaria" else "Carel c.pCOmini"
    a = meta.get("addr")
    p = meta.get("port_num")
    host = meta.get("host")
    if host:
        label = f"{sku} № {'—' if a is None else a} · {host}"
    else:
        label = f"{sku} № {'—' if a is None else a} порт {'—' if p is None else p}"
    plant = str(controls.get("plant_state") or "").strip().lower()
    return {
        "id": device_id,
        "kind": "carel",
        "sku": sku,
        "family": family,
        "label": label,
        "title": label,
        **meta,
        "ok": ok_flag,
        "ts": raw.get("ts"),
        "age_s": age,
        "age_label": _fmt_age(age),
        "plant_state": plant,
        "plant_state_text": CAREL_PLANT_RU.get(
            plant, str(controls.get("unit_status_text") or plant or "—")
        ),
        "unit_on": _f(controls.get("unit_on")),
        "unit_status_text": str(controls.get("unit_status_text") or ""),
        "supply_temp": _carel_metric(controls, errors, "supply_temp"),
        "return_water_temp": _carel_metric(controls, errors, "return_water_temp"),
        "room_temp": _carel_metric(controls, errors, "room_temp"),
        "outdoor_temp": _carel_metric(controls, errors, "outdoor_temp"),
        "setpoint": _carel_metric(controls, errors, "setpoint"),
        "setpoint_summer": _carel_metric(controls, errors, "setpoint_summer"),
        "season": _f(controls.get("season")),
        "heat_valve": _carel_metric(controls, errors, "heat_valve"),
        "fan_supply": _carel_metric(controls, errors, "fan_supply"),
        "fan_exhaust": _carel_metric(controls, errors, "fan_exhaust"),
        "fan_step": _carel_metric(controls, errors, "fan_step"),
        "alarm": _f(controls.get("alarm")),
        "alarm_count": _f(controls.get("alarm_count")),
        "alarm_text": str(controls.get("alarm_text") or ""),
        "alerts": [],
    }


def _build_mtd(raw: dict[str, Any] | None, *, fallback_id: str = "") -> dict[str, Any]:
    """Keep cached values on the card and mark failed readings for the archive."""
    device_id = str((raw or {}).get("device") or fallback_id or "")
    meta = _sample_meta(raw, device_id)
    controls = {}
    if raw and isinstance(raw.get("controls"), dict):
        controls = raw.get("controls") or {}
    age = _sample_age(raw) if raw else None
    ok_flag = bool(raw) and bool((raw or {}).get("ok", True)) and bool(controls)
    if age is not None and age > STALE_S:
        ok_flag = False
    errors = raw.get("errors") if raw and isinstance(raw.get("errors"), dict) else {}
    metrics = {
        "presence": "presence_status",
        "illuminance_lux": "illuminance",
        "target_distance_m": "target_distance",
    }
    label = device_label("mtd", meta.get("addr"), meta.get("port_num"), host=meta.get("host", ""))
    return {
        "id": device_id,
        "kind": "mtd",
        "sku": "MTD262-MB",
        "label": label,
        "title": label,
        **meta,
        "ok": ok_flag,
        "ts": (raw or {}).get("ts") if raw else None,
        "age_s": age,
        "age_label": _fmt_age(age),
        **{metric: _f(controls.get(key)) for metric, key in metrics.items()},
        "invalid_metrics": [metric for metric, key in metrics.items() if errors.get(key)],
        "device_status": _f(controls.get("device_status")),
        "detection_distance_m": _f(controls.get("detection_distance")),
        "detection_shielding_m": _f(controls.get("detection_shielding_distance")),
        "admission_delay_s": _f(controls.get("admission_confirmation_delay")),
        "departure_delay_s": _f(controls.get("departure_disappearance_delay")),
        "trigger_sensitivity": _f(controls.get("trigger_sensitivity")),
        "maintain_sensitivity": _f(controls.get("maintain_sensitivity")),
        "entrance_reduction_m": _f(controls.get("entrance_distance_reduction")),
        "alerts": [],
    }


def live_snapshot(cache_dir: Path | None = None) -> dict[str, Any]:
    """Снимок для ``GET /api/devices`` — списки всех ДТВ/СЭ/Carel из кэша MQTT."""
    root = Path(cache_dir) if cache_dir is not None else DEFAULT_CACHE_DIR
    builders = {"dtv": _build_dtv, "ce02m3": _build_ce, "mr02m": _build_mr,
                "carel": _build_carel, "spodes": _build_spodes, "mtdx62-mb": _build_mtd}
    groups = {prefix: [] for prefix in builders}
    forced = {prefix: os.environ.get(f"STAND_DEVICES_{prefix.upper().replace('-', '_')}_ID")
              for prefix in builders}
    prefixes = tuple(prefix + "-" for prefix in builders)
    for path in root.glob("*.json"):
        if (path.name == "_roster.json" or path.name.endswith((".profile.json", ".events.json"))
                or path.is_symlink() or not path.is_file()):
            continue
        stem = path.stem
        encoded = bool(re.fullmatch(r"@[0-9a-f]{64}", stem))
        if not encoded and not stem.startswith(prefixes) and stem not in forced.values():
            continue
        raw = _load_cache(path)
        identity = (raw or {}).get("device", None if encoded else stem)
        if type(identity) not in (str, int) or (not encoded and str(identity) != stem):
            continue
        device_id = str(identity)
        for prefix, builder in builders.items():
            selected = forced[prefix]
            if selected and device_id != selected:
                continue
            if not selected and not device_id.startswith(prefix + "-"):
                continue
            card = builder(raw, fallback_id=device_id)
            if card is not None:
                groups[prefix].append(card)
    dtv_list, ce_list, mr_list = groups["dtv"], groups["ce02m3"], groups["mr02m"]
    carel_list, spodes_list, mtd_list = groups["carel"], groups["spodes"], groups["mtdx62-mb"]
    # Сортировка: порт, затем адрес
    def _sort_key(d: dict[str, Any]) -> tuple:
        return (
            d.get("port_num") if d.get("port_num") is not None else 999,
            d.get("addr") if d.get("addr") is not None else 999,
            str(d.get("id") or ""),
        )

    dtv_list.sort(key=_sort_key)
    ce_list.sort(key=_sort_key)
    mr_list.sort(key=_sort_key)
    carel_list.sort(key=_sort_key)
    spodes_list.sort(key=_sort_key)
    mtd_list.sort(key=_sort_key)
    # AHU cards first — the ones the Operator looks at daily (decision F5,
    # 2026-09-03); the rest keep the additive dtv → ce → mr order.
    # MTD262-MB is last: a presence sensor, not an AHU.
    devices = [*carel_list, *dtv_list, *ce_list, *spodes_list, *mr_list, *mtd_list]
    return {
        "ok": True,
        "ts": time.time(),
        "source": "mqtt_cache",
        "cache_dir": str(root),
        "dtv": dtv_list,
        "ce": ce_list,
        "spodes": spodes_list,
        "mr": mr_list,
        "carel": carel_list,
        "mtd": mtd_list,
        "devices": devices,
        "alerts": [],
    }
