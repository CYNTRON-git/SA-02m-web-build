"""Supported WB template channel schema shared by the bridge and its web catalog."""
from collections import Counter
import math
import os
from pathlib import Path
import re

from bridge_meta import max_device_id_bytes, valid_control_id

# reg_type → the number of 16-bit words a scalar of `format` occupies.
_WORDS_BY_FORMAT = {
    "u16": 1, "s16": 1,
    "u32": 2, "s32": 2, "float": 2,
}
_SUPPORTED_REG_TYPES = ("coil", "discrete", "input", "holding")
_BIT_REG_TYPES = ("coil", "discrete")        # 1 bit, format ignored
_LOGICAL_TYPES = ("switch", "wo-switch", "pushbutton")
_MUTATION_KEYS = frozenset({
    "name", "id", "title", "reg_type", "address", "format", "word_order",
    "scale", "offset", "type", "units", "readonly", "enabled", "write_address",
    "write_reg_type", "min", "max", "enum", "enum_titles", "order", "group",
    "hidden", "description", "on_value", "off_value", "error_value", "round_to",
})

# A bare template name: no path separators, no traversal, no absolute path.
_TEMPLATE_NAME_RE = re.compile(r"^[A-Za-z0-9._-]+$")
_SURROGATE = re.compile(r"[\ud800-\udfff]")


class TemplateParseError(ValueError):
    """A template file could not be located or parsed into any poll channel."""


class TemplateChannel:
    """One decoded, supported channel flattened out of a template's channel list."""

    __slots__ = ("name", "title", "reg_type", "address", "fmt", "word_order",
                 "scale", "offset", "wb_type", "units", "readonly", "words",
                 "write_address", "write_reg_type", "min_value", "max_value",
                 "enum_values", "on_value", "off_value", "error_value", "round_to")

    def __init__(self, name, reg_type, address, fmt, word_order,
                 scale, offset, wb_type, units, readonly, words, title=None,
                 *, write_address=None, write_reg_type=None, min_value=None,
                 max_value=None, enum_values=None, on_value=None, off_value=None,
                 error_value=None, round_to=None):
        self.name = name
        self.title = title or name
        self.reg_type = reg_type
        self.address = address
        self.fmt = fmt
        self.word_order = word_order
        self.scale = scale
        self.offset = offset
        self.wb_type = wb_type
        self.units = units
        self.readonly = readonly
        self.words = words
        self.write_address = address if write_address is None else write_address
        self.write_reg_type = reg_type if write_reg_type is None else write_reg_type
        self.min_value = min_value
        self.max_value = max_value
        self.enum_values = enum_values
        self.on_value = on_value
        self.off_value = off_value
        self.error_value = error_value
        self.round_to = round_to

    @property
    def writable(self):
        # A separate write bank must have the same scalar shape as the read
        # bank. We never guess conversion between coils and registers, or
        # emit FC06 for an unsupported multiword setting.
        return (not self.readonly and
                ((self.write_reg_type == "holding" and self.fmt in ("u16", "s16"))
                 or (self.write_reg_type == "coil" and self.fmt == "bit")))

    @property
    def logical(self):
        return self.reg_type in _BIT_REG_TYPES or self.wb_type in _LOGICAL_TYPES

    @property
    def stateless(self):
        return self.wb_type in ("pushbutton", "wo-switch")


def resolve_template_path(name: str) -> Path:
    """Map a template `name` to a file under the drop-in dir, fail-closed.

    Base dir = ``templates/`` beside this module, overridable by the env seam
    ``SA02M_WB_TEMPLATES_DIR`` (mirrors SA02M_MQTT_CONFIG). Only a bare
    ``[A-Za-z0-9._-]+`` name is accepted — a value from web-written YAML is
    untrusted (docs/contracts/template-device.md §Security). The resolved path
    must stay strictly inside the base dir (realpath containment check), so a
    crafted name can never open an arbitrary file. Tries ``config-<name>.json``
    then ``<name>.json``. Raises TemplateParseError on a bad name or a miss.
    """
    base = Path(os.environ.get(
        "SA02M_WB_TEMPLATES_DIR", str(Path(__file__).resolve().parent / "templates")))
    if not isinstance(name, str) or not _TEMPLATE_NAME_RE.fullmatch(name) or ".." in name:
        raise TemplateParseError(f"invalid template name {name!r}")
    base_real = base.resolve()
    for fname in (f"config-{name}.json", f"{name}.json"):
        cand = (base / fname).resolve()
        # Containment floor: reject anything that escaped the base dir.
        if cand.parent != base_real:
            continue
        if cand.is_file():
            return cand
    raise TemplateParseError(
        f"template {name!r} not found in {base_real}")


def _flatten_channels(node, out: list, on_skip) -> None:
    """Walk a template's channel tree into a flat list of raw channel dicts.

    A WB template's ``device.channels`` is mostly flat, but a group entry may
    nest its own ``channels``. A sub-device entry (carries ``device_type`` or a
    nested ``device``) is out of scope — loud-skipped, not descended into.
    """
    if not isinstance(node, list):
        return
    for item in node:
        if not isinstance(item, dict):
            continue
        if "device_type" in item or "device" in item:
            on_skip(item.get("name", "?"), "sub-device")
            continue
        if "channels" in item and "reg_type" not in item:
            if item.get("enabled", True) is False:
                continue
            if (item.get("enabled", True) is not True or
                    item.keys() - {"name", "id", "title", "description", "order", "channels", "enabled"}):
                on_skip(item.get("name", "?"), "conditional/invalid channel group")
                continue
            _flatten_channels(item.get("channels"), out, on_skip)
            continue
        out.append(item)


def _parse_channel(raw: dict, on_skip, device_id):
    # WB uses the explicit stable MQTT id when supplied, with name as a
    # legacy fallback / display title, never as a second write alias.
    name = raw.get("id", raw.get("name"))
    # Disabled channels are a valid config choice — excluded silently.
    enabled = raw.get("enabled", True)
    if enabled is False:
        return None
    if not isinstance(enabled, bool):
        on_skip(name, "non-boolean enabled")
        return None
    if not valid_control_id(name, device_id):
        on_skip(name, "MQTT control ID (one literal UTF-8 topic level within the MQTT topic length limit required)")
        return None

    reg_type = str(raw.get("reg_type", "")).lower()
    if reg_type not in _SUPPORTED_REG_TYPES:
        on_skip(name, f"reg_type {reg_type!r}")
        return None

    # A composite / conditional / byte-swapped channel is out of the subset.
    if "consists_of" in raw:
        on_skip(name, "consists_of composite")
        return None
    if "condition" in raw or "fw" in raw or "unsupported_value" in raw:
        on_skip(name, "condition/firmware/unsupported_value expression")
        return None
    if raw.get("byte_order"):
        on_skip(name, "byte_order in-register swap")
        return None

    # A bitfield address ("reg:shift:width") is any colon-form string.
    addr_raw = raw.get("address")
    if isinstance(addr_raw, str) and ":" in addr_raw:
        on_skip(name, "bitfield address")
        return None
    try:
        address = register_address(addr_raw)
    except (TypeError, ValueError):
        on_skip(name, f"address {addr_raw!r}")
        return None

    wb_type = raw.get("type", "switch" if reg_type in _BIT_REG_TYPES else "value")
    units = raw.get("units", "")
    title = raw.get("title", raw.get("name", name))
    if units is None:
        units = ""
    if title is None or title == "":
        title = name
    for key, value in (("type", wb_type), ("units", units), ("title", title)):
        if not isinstance(value, str) or _SURROGATE.search(value):
            on_skip(name, f"non-UTF-8 string {key}")
            return None
    if not wb_type:
        on_skip(name, "empty control type")
        return None
    readonly = raw.get("readonly", True)
    if not isinstance(readonly, bool):
        on_skip(name, "non-boolean readonly")
        return None
    bit = reg_type in _BIT_REG_TYPES
    fmt = "bit" if bit else str(raw.get("format", "u16")).lower()
    if not bit and fmt not in _WORDS_BY_FORMAT:
        on_skip(name, f"format {fmt!r}")
        return None

    words = 1 if bit else _WORDS_BY_FORMAT[fmt]
    if address + words > 65536:
        on_skip(name, "register span outside the Modbus address space")
        return None

    word_order = str(raw.get("word_order", "big_endian")).lower()
    if word_order not in ("big_endian", "little_endian"):
        on_skip(name, f"word_order {word_order!r}")
        return None

    scale = _finite_number(raw.get("scale", 1))
    offset = _finite_number(raw.get("offset", 0))
    if scale is None or offset is None:
        field = "scale" if scale is None else "offset"
        on_skip(name, f"non-numeric or non-finite {field}")
        return None
    if bit and (scale != 1 or offset != 0):
        on_skip(name, "scale/offset on a bit channel")
        return None
    if scale == 0 and not readonly and raw.get("write_reg_type", reg_type) == "holding" and words == 1:
        on_skip(name, "zero scale for writable holding register")
        return None

    width = 1 if bit else 16 * words
    error_value = None
    if "error_value" in raw:
        try:
            error_value = wire_value(raw["error_value"], width, allow_signed=fmt in ("s16", "s32"))
        except ValueError:
            on_skip(name, "invalid error_value for register width")
            return None

    fields = {k: _finite_number(raw[k]) if k in raw else None for k in ("min", "max", "round_to")}
    lo, hi, step = (fields[k] for k in ("min", "max", "round_to"))
    if (any(v is None and k in raw for k, v in fields.items()) or
            (lo is not None and hi is not None and lo > hi) or
            (step is not None and step <= 0)):
        on_skip(name, "invalid min/max/round_to")
        return None
    enum_values = None
    if "enum" in raw:
        enum = raw["enum"]
        if not isinstance(enum, list) or not enum or any(_finite_number(v) is None for v in enum):
            on_skip(name, "unsupported nonnumeric or empty enum")
            return None
        enum_values = frozenset(_finite_number(v) for v in enum)

    logical = bit or wb_type in _LOGICAL_TYPES
    on_value, off_value = None, None
    if logical:
        try:
            if ("on_value" in raw or "off_value" in raw) and (scale != 1 or offset != 0):
                raise ValueError("ambiguous scaled logical mapping")
            if scale == 1 and offset == 0:
                on_value = wire_value(raw.get("on_value", 1), width, allow_signed=fmt in ("s16", "s32"))
                off_value = wire_value(raw.get("off_value", 0), width, allow_signed=fmt in ("s16", "s32"))
                if on_value == off_value:
                    raise ValueError("logical levels are not distinct")
        except ValueError:
            on_skip(name, "invalid on_value/off_value")
            return None
    elif "on_value" in raw or "off_value" in raw:
        on_skip(name, "on_value/off_value on a nonlogical channel")
        return None

    write_reg_type, write_address = reg_type, address
    if not readonly:
        try:
            extras = raw.keys() - _MUTATION_KEYS
            if extras:
                raise ValueError("unsupported write field(s): " + ", ".join(sorted(extras)))
            write_reg_type = raw.get("write_reg_type", reg_type)
            write_address = register_address(raw.get("write_address", address))
            if write_reg_type not in (("coil",) if bit else ("holding",)):
                raise ValueError("write_reg_type must be an unambiguous coil or holding bank")
            if logical and on_value is None:
                raise ValueError("unsupported scale/offset on a logical write")
            if logical and error_value in (on_value, off_value):
                raise ValueError("logical command overlaps error_value")
            if not logical and wb_type not in ("value", "range", "temperature", "rel_humidity"):
                raise ValueError(f"unsupported MQTT type for numeric write: {wb_type}")
        except ValueError as exc:
            on_skip(name, str(exc) + " (read only)")
            readonly = True
    elif "write_address" in raw or "write_reg_type" in raw:
        # Explicit local consent is still required: importing a WB template
        # must not silently turn a previously read-only SA control writable.
        on_skip(name, "write_address/write_reg_type without explicit readonly:false (read only)")

    return TemplateChannel(
        name=name, reg_type=reg_type, address=address, fmt=fmt,
        word_order=word_order, scale=scale, offset=offset,
        wb_type=wb_type, units=units, readonly=readonly,
        words=words, title=title, write_address=write_address, write_reg_type=write_reg_type,
        min_value=lo, max_value=hi, enum_values=enum_values, on_value=on_value,
        off_value=off_value, error_value=error_value, round_to=step)


def _finite_number(value):
    if isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (OverflowError, TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


def register_address(value):
    """A decimal integer or a WB hexadecimal address; Modbus addresses are 16-bit."""
    if type(value) is int:
        address = value
    elif isinstance(value, str) and re.fullmatch(r"(?:[0-9]+|0[xX][0-9a-fA-F]+)", value.strip()):
        text = value.strip()
        address = int(text, 16 if text[:2].lower() == "0x" else 10)
    else:
        raise ValueError("invalid Modbus address")
    if not 0 <= address <= 65535:
        raise ValueError("Modbus address outside 0..65535")
    return address


def wire_value(value, width, *, allow_signed=False):
    """Parse an explicit integral scalar without float/bool coercion."""
    if type(value) is not int:
        if not isinstance(value, str):
            raise ValueError("non-integer wire value")
        val = value.strip()
        if re.fullmatch(r"[+-]?[0-9]+", val):
            value = int(val, 10)
        elif re.fullmatch(r"0[xX][0-9a-fA-F]+", val):
            value = int(val, 16)
        else:
            raise ValueError("non-integer wire value")
    limit = 1 << width
    if not (-(limit // 2) if allow_signed else 0) <= value < limit:
        raise ValueError("wire value outside the register width")
    return value & (limit - 1)


def parse_setup(setup):
    """Validate a whole sequence of typed initialization writes before I/O."""
    if setup is None:
        return []
    if not isinstance(setup, list):
        raise ValueError("setup is not an array")
    writes = []
    seen = set()
    for entry in setup:
        if (not isinstance(entry, dict) or
                entry.keys() - {"title", "address", "value", "reg_type", "format", "description"}):
            raise ValueError("unsupported setup entry")
        bank = entry.get("reg_type", "holding")
        fmt = entry.get("format", "u16")
        if (bank, fmt) not in (("coil", "u16"), ("holding", "u16"), ("holding", "s16")):
            raise ValueError("unsupported setup bank or format")
        addr = register_address(entry.get("address"))
        raw = wire_value(entry.get("value"), 1 if bank == "coil" else 16, allow_signed=fmt == "s16")
        if (bank, addr) in seen:
            raise ValueError("duplicate setup write target")
        seen.add((bank, addr))
        writes.append((bank, addr, raw))
    return writes


def parse_channels(device, on_skip, device_id="x"):
    raw = []
    _flatten_channels(device.get("channels"), raw, on_skip)
    channels = []
    for row in raw:
        channel = _parse_channel(row, on_skip, device_id)
        if channel is not None:
            channels.append(channel)
    counts = Counter(ch.name for ch in channels)
    for duplicate in sorted(name for name, count in counts.items() if count > 1):
        on_skip(duplicate, "duplicate MQTT control ID (all conflicting channels refused)")
    return [ch for ch in channels if counts[ch.name] == 1]


def event_candidates(channels):
    """Only unique names with an unambiguous address span can select an event."""
    names = Counter(ch.name for ch in channels)
    occupied = Counter((ch.reg_type, address) for ch in channels
                       for address in range(ch.address, ch.address + ch.words))
    return {
        ch.name: ch for ch in channels
        if names[ch.name] == 1
        and all(occupied[ch.reg_type, address] == 1 for address in range(ch.address, ch.address + ch.words))
    }


def channel_catalog(doc, device_id="x"):
    """Project the runtime-accepted channels of one decoded template for the web UI."""
    device = doc.get("device") if isinstance(doc, dict) else None
    if not isinstance(device, dict):
        return []
    try:
        parse_setup(device.get("setup"))
    except ValueError:
        setup_safe = False
    else:
        setup_safe = True
    rows = parse_channels(device, lambda name, reason: None, device_id)
    eligible = event_candidates(rows)
    return [{"name": ch.name, "title": ch.title, "type": ch.wb_type, "reg_type": ch.reg_type,
             "units": ch.units, "readonly": not (setup_safe and ch.writable), "fast_eligible": ch.name in eligible,
             "max_device_id_bytes": max_device_id_bytes(ch.name)}
            for ch in rows]
