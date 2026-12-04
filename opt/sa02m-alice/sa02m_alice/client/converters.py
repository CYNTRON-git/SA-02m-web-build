"""MQTT ↔ Yandex Smart Home capability/property converters (clean-room)."""

from __future__ import annotations

import colorsys
import math
from decimal import Decimal, InvalidOperation
from . import capability_values

from typing import Any, Dict, Optional, Tuple

from ..common import carel_import
from ..common import constants as C


# Boolean-ish MQTT payload → the (false, true) event value of an instance.
# A `None` slot means "this instance has no event for that state" — vibration
# reports the event, never its absence.
BOOL_EVENT_VALUES = {
    "motion": ("not_detected", "detected"),
    "open": ("closed", "opened"),
    "water_leak": ("dry", "leak"),
    "rain": ("dry", "wet"),
    "smoke": ("not_detected", "detected"),
    "gas": ("not_detected", "detected"),
    "vibration": (None, "vibration"),
    # Cloud-only (a ventilation unit's alarm flag): the bridge publishes 0/1,
    # the cloud page reads the word. Never sent to Yandex — the item carrying
    # this instance is `cloud_only` and the Yandex profile drops it.
    "alarm": ("normal", "alarm"),
    "pump": ("off", "on"),
}

# Cloud-only event instances whose value is FREE TEXT, not a closed set: a PLC
# status line («Выключено по тревоге») has no Yandex equivalent to map onto, and
# the cloud renders it verbatim. Anything here is admitted only on a `cloud_only`
# item (config/models.py), so it cannot reach Yandex.
FREE_TEXT_EVENT_INSTANCES = ("unit_status", "alarm_text")


def _truthy_mqtt(raw: str) -> bool:
    """Numeric first, then the word set.

    The Modbus→MQTT bridge publishes scaled registers, so a DTV coil arrives as
    `"1.0"` / `"0.0"` — a word-set-only test read every one of them as false.
    """
    s = (raw or "").strip().lower()
    if not s:
        return False
    try:
        return float(s) != 0.0
    except ValueError:
        return s in ("1", "true", "on", "yes")


def apply_on_off_inversion(value: bool, inverted: bool) -> bool:
    """The ONE home for `inverted` (active-low outputs). Absent ⇒ False.

    The rule: **the bus side holds the electrical value, the Yandex/cloud side
    holds the logical one**, and `inverted` says they are opposites — bus 0 =
    logically on. Typical case: a relay module whose coil input is active-low.

    The SA-02m controller's own do/beeper/alarm_led channels need NO flag: the
    telemetry daemon publishes their logical level already (why, and what an
    integrator does with a profile that still carries `inverted: true`:
    docs/contracts/alice-mqtt-mapping.md § Inverted).

    It lives here once and only once because the transformation is its own
    inverse: `not` applied twice is identity, so the SAME call converts
    bus→logical (read) and logical→bus (write). The two boundary functions
    below are the only places an on_off value crosses that boundary, and they
    both call THIS function — a change to the rule cannot land on one path and
    miss the other.
    """
    return (not bool(value)) if inverted else bool(value)


def mqtt_to_on_off(
    raw: str, parameters: Optional[Dict[str, Any]] = None, *, inverted: bool = False
) -> Dict[str, Any]:
    """Bus payload → the logical on/off Yandex and the cloud page see."""
    _ = parameters
    return {
        "type": "devices.capabilities.on_off",
        "state": {"instance": "on", "value": apply_on_off_inversion(_truthy_mqtt(raw), inverted)},
    }


def yandex_to_on_off(
    state: Dict[str, Any], *, inverted: bool = False
) -> Tuple[Optional[str], Optional[str]]:
    """Logical on/off → the bus payload. Return (mqtt_payload, error_code)."""
    if not isinstance(state, dict):
        return None, C.ERR_INVALID_VALUE
    if state.get("instance", "on") != "on":
        return None, C.ERR_INVALID_ACTION
    value = state.get("value")
    if not isinstance(value, bool):
        return None, C.ERR_INVALID_VALUE
    return ("1" if apply_on_off_inversion(value, inverted) else "0"), None


def mqtt_to_range(
    raw: str,
    parameters: Optional[Dict[str, Any]] = None,
    *,
    yandex: bool = False,
    range_scale: float = 1.0,
) -> Optional[Dict[str, Any]]:
    params = parameters or {}
    instance = params.get("instance", "brightness")
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        # Same "omit rather than fabricate" rule as the float property: a
        # garbled setpoint/brightness shown as 0 would read as a real value.
        return None
    if not capability_values.valid_range_scale(range_scale):
        return None
    value *= range_scale
    if capability_values.number(value) is None:
        return None
    if range_scale != 1.0:
        # 333 × 0.1 is 33.300000000000004 in binary floats: drop the noise
        # past 12 significant digits so the cloud and the scenario mirror see
        # 33.3. Unscaled reads stay exactly as parsed.
        value = float("%.12g" % value)
    if yandex:
        span = yandex_brightness_span(params)
        if span is not None:
            value = _stored_to_percent(value, span[0], span[1])
    return {
        "type": "devices.capabilities.range",
        "state": {"instance": instance, "value": value},
    }



def _energy_baseline_to_mqtt(value: Any, params: Dict[str, Any], relative: bool,
                             range_scale: float) -> Tuple[Optional[str], Optional[str]]:
    """Keep the cloud-only kWh baseline exact; never clamp or round a command."""
    if relative or range_scale != 1.0:
        return None, C.ERR_INVALID_VALUE
    try:
        bounds = params['range']
        amount = Decimal(str(value))
        low, high = Decimal(str(bounds['min'])), Decimal(str(bounds['max']))
        step = Decimal(str(bounds['precision']))
        if (not all(n.is_finite() for n in (amount, low, high, step))
                or step != Decimal('.001') or low < 0 or not low <= amount <= high
                or amount % step != 0):
            return None, C.ERR_INVALID_VALUE
    except (InvalidOperation, KeyError, TypeError, ValueError):
        return None, C.ERR_INVALID_VALUE
    return format(amount if amount else Decimal(0), '.3f'), None


def yandex_to_range(
    state: Dict[str, Any],
    current_raw: Optional[str] = None,
    parameters: Optional[Dict[str, Any]] = None,
    *,
    yandex: bool = False,
    range_scale: float = 1.0,
) -> Tuple[Optional[str], Optional[str]]:
    """Absolute or relative range → MQTT string."""
    if not isinstance(state, dict):
        return None, C.ERR_INVALID_VALUE
    params = parameters or {}
    if not capability_values.valid_range_scale(range_scale):
        return None, C.ERR_INVALID_VALUE
    instance = params.get("instance", "brightness")
    if state.get("instance", instance) != instance:
        return None, C.ERR_INVALID_ACTION
    value = state.get("value")
    relative = bool(state.get("relative"))
    if isinstance(value, bool):
        return None, C.ERR_INVALID_VALUE
    if instance == 'electricity_meter' and params.get('unit') == 'unit.kilowatt_hour':
        return _energy_baseline_to_mqtt(value, params, relative, range_scale)
    try:
        num = float(value)
    except (TypeError, ValueError, OverflowError):
        return None, C.ERR_INVALID_VALUE
    if capability_values.number(num) is None:
        return None, C.ERR_INVALID_VALUE
    span = yandex_brightness_span(params) if yandex else None
    if span is not None:
        lo_s, hi_s = span
        if relative:
            try:
                base_raw = float(str(current_raw).strip()) * range_scale if current_raw is not None else lo_s
            except (TypeError, ValueError):
                base_raw = lo_s
            num = _stored_to_percent(base_raw, lo_s, hi_s) + num
        num = _percent_to_stored(num, lo_s, hi_s)
    elif relative:
        try:
            base = float(str(current_raw).strip()) * range_scale if current_raw is not None else 0.0
        except (TypeError, ValueError):
            base = 0.0
        num = base + num
    lo = params.get("range", {}).get("min") if isinstance(params.get("range"), dict) else params.get("min")
    hi = params.get("range", {}).get("max") if isinstance(params.get("range"), dict) else params.get("max")
    if lo is not None:
        try:
            num = max(float(lo), num)
        except (TypeError, ValueError):
            pass
    if hi is not None:
        try:
            num = min(float(hi), num)
        except (TypeError, ValueError):
            pass
    num /= range_scale
    if capability_values.number(num) is None:
        return None, C.ERR_INVALID_VALUE
    # Prefer int when whole
    if abs(num - round(num)) < 1e-9:
        return str(int(round(num))), None
    return ("%g" % num), None


def mqtt_to_float_property(
    raw: str, parameters: Optional[Dict[str, Any]] = None, scale: float = 1.0,
    *, yandex: bool = False
) -> Optional[Dict[str, Any]]:
    params = parameters or {}
    instance = params.get("instance", "temperature")
    unit = params.get("unit")
    try:
        value = float(str(raw).strip())
    except (TypeError, ValueError):
        # An unparseable payload must not fabricate a 0.0 reading (Alice would
        # show 0 °C / 0 W as real). Callers skip falsy blocks — the property
        # is simply omitted from query/state.
        return None
    try:
        factor = float(scale)
    except (TypeError, ValueError):
        factor = 1.0
    if factor != 1.0:
        # The ONE home for reading arithmetic. Rounded because a raw product
        # (101.32 × 7.50062) carries a 16-digit mantissa that is ugly in the
        # app and bloats every device_state payload.
        value = round(value * factor, 3)
    if not math.isfinite(value):
        return None
    if instance in ("water_meter", "gas_meter", "heat_meter", "meter",
                    "carbon_monoxide", "rainfall") and value < 0:
        return None
    if instance in ("pm1_density", "pm2.5_density", "pm10_density") and (
            value < 0 or (yandex and value == 0)):
        return None
    if instance == "food_level" and not 0 <= value <= 100:
        return None
    block: Dict[str, Any] = {
        "type": "devices.properties.float",
        "state": {"instance": instance, "value": value},
    }
    if unit:
        block["parameters"] = {"instance": instance, "unit": unit}
    return block


def mqtt_to_event_property(
    raw: str, parameters: Optional[Dict[str, Any]] = None
) -> Optional[Dict[str, Any]]:
    """MQTT payload → a Yandex event value the platform actually accepts.

    Yandex takes only the closed value set of the instance (`detected` /
    `not_detected` for motion, …), so a raw `"1.0"` forwarded verbatim is
    refused. A payload that maps to nothing yields no block at all — the same
    "omit rather than fabricate" rule the float converter follows.
    """
    params = parameters or {}
    instance = str(params.get("instance", "open"))
    s = (raw or "").strip()
    if instance in FREE_TEXT_EVENT_INSTANCES:
        if not s:
            return None
        return {
            "type": "devices.properties.event",
            "state": {"instance": instance, "value": s},
        }
    allowed = []
    for ev in params.get("events") or []:
        if isinstance(ev, dict) and isinstance(ev.get("value"), str):
            allowed.append(ev["value"])
    # A hand-edited binding whose topic already publishes the Yandex word
    # (`"opened"`) keeps working untouched.
    if s and (s in allowed or (not allowed and s in (BOOL_EVENT_VALUES.get(instance) or ()))):
        return {
            "type": "devices.properties.event",
            "state": {"instance": instance, "value": s},
        }
    pair = BOOL_EVENT_VALUES.get(instance)
    if not pair:
        return None
    if not s:
        return None
    try:
        on = float(s) != 0.0
    except ValueError:
        low = s.lower()
        if low in ("1", "true", "on", "yes"):
            on = True
        elif low in ("0", "false", "off", "no"):
            on = False
        else:
            return None
    value = pair[1] if on else pair[0]
    if not value:
        return None
    return {
        "type": "devices.properties.event",
        "state": {"instance": instance, "value": value},
    }


def mqtt_to_color_setting(raw: str, parameters: Optional[Dict[str, Any]] = None) -> Optional[Dict[str, Any]]:
    params = parameters or {}
    if not isinstance(params, dict) or not isinstance(raw, str):
        return None
    instance = params.get("instance") or params.get("color_model") or "rgb"
    text = raw.strip()
    try:
        if instance in ("rgb", "hsv") and text.startswith("#"):
            if len(text) != 7:
                return None
            value = int(text[1:], 16)
        else:
            numeric = float(text)
            if capability_values.number(numeric) is None or not numeric.is_integer():
                return None
            value = int(numeric)
    except (TypeError, ValueError, OverflowError):
        return None
    if instance == "hsv":
        if not 0 <= value <= 0xFFFFFF:
            return None
        h, sat, val = colorsys.rgb_to_hsv(((value >> 16) & 255) / 255.,
                                         ((value >> 8) & 255) / 255., (value & 255) / 255.)
        value = {"h": round(h * 360, 3), "s": round(sat * 100, 3), "v": round(val * 100, 3)}
    state = {"instance": instance, "value": value}
    if not capability_values.valid_value("color_setting", state, dict(params, instance=instance)):
        return None
    return {"type": "devices.capabilities.color_setting", "state": state}


# Yandex colour temperature is an integer kelvin in this window. Anything
# outside it is refused: a 0…100 fraction or a two-digit "45" must not be
# published as if it were a colour.
_KELVIN_MIN = 2700
_KELVIN_MAX = 6500


def yandex_brightness_span(
    parameters: Optional[Dict[str, Any]],
) -> Optional[Tuple[float, float]]:
    """Stored brightness ``(min, max)`` that Yandex will not accept as-is.

    The skill's brightness function is ``unit.percent`` with max 100. A 0…255
    channel — with that unit or without it — is dropped, and a dropped device
    never comes back on «Обновить список устройств». A range that is already
    0…100 percent returns None (no scale). The stored document is not rewritten.
    """
    if not isinstance(parameters, dict):
        return None
    if str(parameters.get("instance") or "") != "brightness":
        return None
    rng = parameters.get("range")
    if not isinstance(rng, dict):
        return None
    if isinstance(rng.get("min"), bool) or isinstance(rng.get("max"), bool):
        return None
    try:
        lo = float(rng["min"])
        hi = float(rng["max"])
    except (KeyError, TypeError, ValueError):
        return None
    if not hi > lo:
        return None
    if parameters.get("unit") == "unit.percent" and lo >= 0 and hi <= 100:
        return None
    if hi > 100:
        return (lo, hi)
    return None


def _stored_to_percent(raw: float, lo: float, hi: float) -> int:
    pct = (float(raw) - lo) * 100.0 / (hi - lo)
    if pct < 0:
        pct = 0.0
    elif pct > 100:
        pct = 100.0
    return int(round(pct))


def _percent_to_stored(pct: float, lo: float, hi: float) -> float:
    if pct < 0:
        pct = 0.0
    elif pct > 100:
        pct = 100.0
    return lo + pct * (hi - lo) / 100.0


def yandex_range_parameters(
    parameters: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Stored range parameters → the Yandex discovery object.

    Brightness whose max is above 100 is advertised as ``unit.percent`` 0…100.
    Stripping the unit and leaving max 255 is still refused: the function's
    only legal unit is percent and its max is 100. A genuine 0…100 percent
    range is copied unchanged. The cloud profile does not call this.
    """
    if not isinstance(parameters, dict):
        return None
    span = yandex_brightness_span(parameters)
    if span is None:
        return parameters
    out = dict(parameters)
    out["unit"] = "unit.percent"
    out["range"] = {"min": 0, "max": 100, "precision": 1}
    return out


def yandex_color_setting_parameters(
    parameters: Optional[Dict[str, Any]],
) -> Optional[Dict[str, Any]]:
    """Stored window parameters → the Yandex discovery object.

    The window stores ``instance`` (``rgb`` or ``temperature_k``) because that
    is what a color_setting *state* carries. Discovery has no instance: an
    RGB lamp is ``color_model``, a kelvin lamp is ``temperature_k`` with the
    same 2700…6500 window this module already enforces on commands. Nothing
    else is added.
    """
    if not isinstance(parameters, dict):
        return None
    model = parameters.get("color_model")
    if model in ("rgb", "hsv"):
        return {"color_model": model}
    instance = str(parameters.get("instance") or "")
    if instance in ("rgb", "hsv"):
        return {"color_model": instance}
    if instance == "temperature_k":
        window = parameters.get("temperature_k")
        if isinstance(window, dict):
            lo, hi = window.get("min"), window.get("max")
            if (
                isinstance(lo, (int, float)) and isinstance(hi, (int, float))
                and not isinstance(lo, bool) and not isinstance(hi, bool)
            ):
                return {"temperature_k": {"min": int(lo), "max": int(hi)}}
        return {"temperature_k": {"min": _KELVIN_MIN, "max": _KELVIN_MAX}}
    return None


def yandex_to_color_setting(state: Dict[str, Any]) -> Tuple[Optional[str], Optional[str]]:
    if not isinstance(state, dict):
        return None, C.ERR_INVALID_VALUE
    instance = state.get("instance", "rgb")
    value = state.get("value")
    # bool is an int subclass; int(True) is 1 and must not become a colour.
    if isinstance(value, bool):
        return None, C.ERR_INVALID_VALUE
    if instance == "hsv":
        if not capability_values.valid_value("color_setting", state, {"instance": "hsv"}):
            return None, C.ERR_INVALID_VALUE
        rgb = colorsys.hsv_to_rgb(value["h"] / 360., value["s"] / 100., value["v"] / 100.)
        return "#%02X%02X%02X" % tuple(int(round(c * 255)) for c in rgb), None
    if instance == "temperature_k":
        try:
            kelvin = int(value)
        except (TypeError, ValueError):
            return None, C.ERR_INVALID_VALUE
        if kelvin < _KELVIN_MIN or kelvin > _KELVIN_MAX:
            return None, C.ERR_INVALID_VALUE
        return str(kelvin), None
    if instance == "rgb":
        try:
            colour = int(value)
        except (TypeError, ValueError):
            return None, C.ERR_INVALID_VALUE
        if colour < 0 or colour > 0xFFFFFF:
            return None, C.ERR_INVALID_VALUE
        # The LED bridge accepts only #RRGGBB. A decimal string is refused
        # and the strip stays on its previous colour.
        return "#%06X" % colour, None
    return None, C.ERR_INVALID_ACTION


def mqtt_to_mode(
    raw: str, parameters: Optional[Dict[str, Any]] = None, *,
    family: Optional[str] = None, mode_map: Optional[Dict[str, str]] = None,
) -> Optional[Dict[str, Any]]:
    """Bus payload → the mode name Yandex shows.

    Carel mappings belong to `sa02m_carel.carel_fan` (derived from the
    register map); other devices require an explicit mode_map. An unknown family, a
    missing package or an unreadable payload yields NO block, the same "omit
    rather than fabricate" rule the float converter follows.
    """
    if mode_map is not None:
        params = parameters or {}
        if not capability_values.valid_mode_map(mode_map, params.get("modes")):
            return None
        value = next((k for k, v in mode_map.items() if v == raw), None)
        return {"type": "devices.capabilities.mode", "state": {"instance": params.get("instance"), "value": value}} if value else None
    carel_fan = carel_import.carel_fan()
    if carel_fan is None:
        return None
    mode = carel_fan.mode_from_value(family, raw)
    if mode is None:
        return None
    params = parameters or {}
    instance = str(params.get("instance") or "fan_speed")
    return {
        "type": "devices.capabilities.mode",
        "state": {"instance": instance, "value": mode},
    }


def yandex_to_mode(
    state: Dict[str, Any], *,
    parameters: Optional[Dict[str, Any]] = None,
    family: Optional[str] = None, mode_map: Optional[Dict[str, str]] = None,
) -> Tuple[Optional[str], Optional[str]]:
    """Mode name → the bus payload. Return (mqtt_payload, error_code).

    Unconditional by design: choosing the name a unit is already shown at
    still writes that name's value (docs/contracts/carel-ahu.md §6). An
    unknown WORD is INVALID_VALUE — the app asked for something real that we
    cannot express; an unusable family or a missing package is
    INVALID_ACTION — this device has no such control at all.
    """
    if not isinstance(state, dict):
        return None, C.ERR_INVALID_VALUE
    params = parameters or {}
    instance = str(params.get("instance") or "fan_speed")
    if str(state.get("instance") or instance) != instance:
        return None, C.ERR_INVALID_ACTION
    if mode_map is not None:
        if not capability_values.valid_mode_map(mode_map, params.get("modes")):
            return None, C.ERR_INVALID_ACTION
        value = state.get("value")
        if not isinstance(value, str) or value not in mode_map:
            return None, C.ERR_INVALID_VALUE
        return mode_map[value], None
    carel_fan = carel_import.carel_fan()
    if carel_fan is None or not carel_fan.modes_for(family):
        return None, C.ERR_INVALID_ACTION
    value = state.get("value")
    if not isinstance(value, str):
        return None, C.ERR_INVALID_VALUE
    modes = params.get("modes")
    if isinstance(modes, list) and value not in [m.get("value") for m in modes if isinstance(m, dict)]:
        return None, C.ERR_INVALID_VALUE
    payload = carel_fan.payload_for_mode(family, value)
    if payload is None:
        return None, C.ERR_INVALID_VALUE
    return payload, None


def capability_mqtt_to_yandex(
    cap_type: str,
    raw: str,
    parameters: Optional[Dict[str, Any]] = None,
    inverted: bool = False,
    *,
    family: Optional[str] = None,
    mode_map: Optional[Dict[str, str]] = None,
    yandex: bool = False,
    range_scale: float = 1.0,
) -> Optional[Dict[str, Any]]:
    """`family` is KEYWORD-ONLY on purpose: `inverted` is passed positionally
    at every existing call site, and a positional family would bind to it."""
    if cap_type == "devices.capabilities.toggle":
        if str(raw).strip() not in ("0", "1"):
            return None
        return {"type": cap_type, "state": {"instance": (parameters or {}).get("instance"), "value": apply_on_off_inversion(str(raw).strip() == "1", inverted)}}
    if cap_type.endswith("on_off") or cap_type == "devices.capabilities.on_off":
        return mqtt_to_on_off(raw, parameters, inverted=inverted)
    if cap_type.endswith("range") or cap_type == "devices.capabilities.range":
        return mqtt_to_range(raw, parameters, yandex=yandex, range_scale=range_scale)
    if cap_type.endswith("mode") or cap_type == "devices.capabilities.mode":
        return mqtt_to_mode(raw, parameters, family=family, mode_map=mode_map)
    if cap_type.endswith("color_setting") or cap_type == "devices.capabilities.color_setting":
        return mqtt_to_color_setting(raw, parameters)
    return None


def property_mqtt_to_yandex(
    prop_type: str, raw: str, parameters: Optional[Dict[str, Any]] = None, scale: float = 1.0,
    *, yandex: bool = False
) -> Optional[Dict[str, Any]]:
    if prop_type.endswith("float") or prop_type == "devices.properties.float":
        return mqtt_to_float_property(raw, parameters, scale, yandex=yandex)
    if prop_type.endswith("event") or prop_type == "devices.properties.event":
        return mqtt_to_event_property(raw, parameters)
    return None


def capability_yandex_to_mqtt(
    cap_type: str,
    state: Dict[str, Any],
    *,
    current_raw: Optional[str] = None,
    parameters: Optional[Dict[str, Any]] = None,
    inverted: bool = False,
    family: Optional[str] = None,
    mode_map: Optional[Dict[str, str]] = None,
    yandex: bool = False,
    strict: bool = False,
    range_scale: float = 1.0,
) -> Tuple[Optional[str], Optional[str]]:
    if strict and not capability_values.valid_value(cap_type.rsplit(".", 1)[-1], state, parameters or {}):
        return None, C.ERR_INVALID_VALUE
    if cap_type == "devices.capabilities.toggle":
        if not capability_values.valid_value("toggle", state, parameters or {}):
            return None, C.ERR_INVALID_VALUE
        return ("1" if apply_on_off_inversion(state["value"], inverted) else "0"), None
    if cap_type.endswith("on_off") or cap_type == "devices.capabilities.on_off":
        return yandex_to_on_off(state, inverted=inverted)
    if cap_type.endswith("range") or cap_type == "devices.capabilities.range":
        return yandex_to_range(
            state, current_raw=current_raw, parameters=parameters, yandex=yandex,
            range_scale=range_scale
        )
    if cap_type.endswith("mode") or cap_type == "devices.capabilities.mode":
        return yandex_to_mode(state, parameters=parameters, family=family, mode_map=mode_map)
    if cap_type.endswith("color_setting") or cap_type == "devices.capabilities.color_setting":
        return yandex_to_color_setting(state)
    return None, C.ERR_INVALID_ACTION
