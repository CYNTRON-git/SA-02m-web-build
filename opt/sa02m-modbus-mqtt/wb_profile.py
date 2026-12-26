"""WB register facts used by discovery and the SA template poller (stdlib only)."""
from __future__ import annotations

import ast
from decimal import Decimal, localcontext
from functools import lru_cache
from graphlib import TopologicalSorter
import json
import operator
from pathlib import Path
import re
import time

_COMPARE = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Gt: operator.gt,
            ast.GtE: operator.ge, ast.Lt: operator.lt, ast.LtE: operator.le}


@lru_cache(maxsize=1)
def index():
    try:
        data = json.loads(Path(__file__).with_name("wb_profiles.json").read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError):
        return {}


def version(text):
    if isinstance(text, str) and re.fullmatch(r"[0-9]{1,5}(?:\.[0-9]{1,5}){2}", text):
        return tuple(map(int, text.split(".")))
    return ()


def select_profile(model, fw, profiles):
    """Select a single most specific compatible revision, never guess on ties."""
    candidates = {}
    for key, item in profiles.items():
        for hw in item.get("hw", []):
            if hw.get("signature") != model:
                continue
            minimum = version(hw.get("fw"))
            if minimum and (not fw or fw < minimum):
                if not fw:
                    return None
                continue
            candidates.setdefault(minimum, set()).add(key)
    if candidates:
        matches = candidates[max(candidates)]
        if len(matches) == 1:
            return next(iter(matches))
    return None


def text_value(words):
    data = bytearray()
    for word in words:
        value = word & 255
        if value in (0, 255):
            break
        if not 32 <= value <= 126:
            raise ValueError("invalid register string")
        data.append(value)
    return data.decode("ascii")


def reading(ch, raw):
    """Decode sentinels before sign conversion. Never round a 64-bit integer via float."""
    spec = ch.wb
    if raw in (spec.get("error_value"), spec.get("unsupported_value")):
        return None
    if "bit_width" in spec:
        raw = (raw >> spec.get("bit_offset", 0)) & ((1 << spec["bit_width"]) - 1)
    if ch.fmt == "u8":
        raw &= 255
    if ch.fmt in ("s16", "s32") and raw >= 1 << (16 * ch.words - 1):
        raw -= 1 << (16 * ch.words)
    if ch.scale == 1 and not ch.offset and not spec.get("round_to"):
        return str(raw)
    with localcontext() as ctx:
        ctx.prec = 42
        value = Decimal(raw) * Decimal(str(ch.scale)) + Decimal(str(ch.offset))
        if spec.get("round_to"):
            step = Decimal(str(spec["round_to"]))
            value = (value / step).to_integral_value() * step
        return format(value.normalize(), "f") if value else "0"


@lru_cache(maxsize=512)
def _expression(source):
    # Parse only names, positive integers, comparisons, isDefined and boolean
    # groups. No execution of textual expressions from a register map.
    if len(source) > 1024 or not re.fullmatch(r"[A-Za-z0-9_() !=<>&|]+", source):
        raise ValueError("invalid channel condition")
    tree = ast.parse(source.replace("&&", " and ").replace("||", " or ").strip(), mode="eval")
    return tree.body


def _value(node, values):
    if isinstance(node, ast.Name):
        return values.get(node.id)
    if isinstance(node, ast.Constant) and type(node.value) is int:
        return node.value
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Name)
            and node.func.id == "isDefined" and len(node.args) == 1
            and not node.keywords and isinstance(node.args[0], ast.Name)):
        key = node.args[0].id
        # Absent by firmware design is distinct from an unsuccessful read.
        return int(key in values) if key not in values or values[key] is not None else None
    if isinstance(node, ast.Compare) and len(node.ops) == 1:
        left = _value(node.left, values)
        right = _value(node.comparators[0], values)
        if left is None or right is None:
            return None
        return _COMPARE[type(node.ops[0])](left, right)
    if isinstance(node, ast.BoolOp):
        results = [_value(part, values) for part in node.values]
        if isinstance(node.op, ast.And):
            return all(results)
        return any(results)
    raise ValueError("unsupported channel condition")


def condition(source, values):
    if not source:
        return True
    try:
        return bool(_value(_expression(source), values))
    except (KeyError, TypeError, ValueError, SyntaxError, RecursionError):
        return False


def parameter_names(channels):
    return {name for ch in channels
            for name in re.findall(r"[A-Za-z_][A-Za-z0-9_]*", ch.wb.get("condition", ""))
            if name != "isDefined"}


def _mode_values(parameters, names, fw, read, overrides):
    """Read the mode selectors only, never apply the factory parameter defaults."""
    # The order in the settings dialog is independent of register dependencies.
    graph = {}
    for item in parameters:
        targets = graph.setdefault(item["id"], set())
        targets.update(re.findall(r"[A-Za-z_][A-Za-z0-9_]*", item.get("condition", "")))
        targets.discard("isDefined")
    dependencies = {}
    pending = list(names)
    while pending:
        key = pending.pop()
        if key not in dependencies:
            dependencies[key] = graph.get(key, set())
            pending.extend(dependencies[key])
    values = dict.fromkeys(dependencies)
    choices = {}
    for item in parameters:
        key = item.get("id")
        if key not in dependencies:
            continue
        minimum = version(item.get("fw"))
        if minimum and fw and fw < minimum:
            values.pop(key, None)
            continue
        if minimum and not fw:
            continue
        choices.setdefault(key, []).append(item)
    cache = {}
    for key in TopologicalSorter(dependencies).static_order():
        items = choices.get(key)
        if not items:
            continue
        selected = [p for p in items if condition(p.get("condition"), values)]
        values[key] = None
        if not selected:
            continue
        latest = max(version(p.get("fw")) for p in selected)
        matched = [p for p in selected if version(p.get("fw")) == latest]
        if len({(p.get("reg_type"), p.get("address"), p.get("bit_offset"), p.get("bit_width"))
                for p in matched}) != 1:
            continue
        p = matched[0]
        if p.get("virtual"):
            value = overrides.get(key)
            if type(value) is int and value in p.get("enum", []):
                values[key] = value
            continue
        if not isinstance(p.get("address"), int):
            continue
        addr = p.get("reg_type", "holding"), p["address"]
        if addr not in cache:
            cache[addr] = read(*addr, 1)[0]
        val = cache[addr]
        if val in (p.get("error_value"), p.get("unsupported_value")):
            continue
        if "bit_width" in p:
            val = (val >> p.get("bit_offset", 0)) & ((1 << p["bit_width"]) - 1)
        values[key] = val
    return values


def configured_serial(cfg):
    serial = cfg.get("wb_serial")
    if serial is not None and (type(serial) is not int or not 0 < serial < 0xffffffff):
        raise ValueError("invalid WB serial")
    return serial


def check_serial(words, expected):
    hi, lo = words
    if any(type(w) is not int or not 0 <= w <= 65535 for w in (hi, lo)):
        raise ValueError("invalid WB serial words")
    serial = hi << 16 | lo
    if serial in (0, 0xffffffff) or (expected is not None and expected != serial):
        raise ValueError("WB serial mismatch")


class Profile:
    """Resolve one controller's actual identity and mode before choosing its read plan."""

    def __init__(self, key, doc, cfg):
        self.key = key
        self.hw = doc.get("wb", {}).get("hw") or []
        self.parameters = doc["device"].get("parameters", [])
        self.serial = configured_serial(cfg)
        self.overrides = cfg.get("wb_virtual", {})
        if not isinstance(self.overrides, dict):
            raise ValueError("invalid WB virtual parameters")
        self.interval = doc["device"].get("min_request_interval", 0) / 1000
        self.last = 0
        self.next_refresh = 0
        self.active = None

    def pace(self):
        if self.interval:
            delay = self.last + self.interval - time.monotonic()
            if delay > 0:
                time.sleep(delay)
            self.last = time.monotonic()

    def resolve(self, poller, channels, *, writing=False, serial_words=None):
        def read(kind, start, count):
            # Identity and selector reads must not independently restore
            # availability, especially if another unit has taken this address.
            port = poller.get_port()
            method = {"input": port.read_input_registers, "holding": port.read_holding_registers,
                      "discrete": port.read_discrete_inputs, "coil": port.read_coils}[kind]
            self.pace()
            return method(poller.address, start, count)

        fw = ()
        if self.hw or any(ch.wb.get("fw") for ch in channels):
            fw = version(text_value(read("holding", 250, 16)))
        if self.hw:
            model = text_value(read("holding", 200, 20))
            if not any(item["signature"] == model and fw >= version(item.get("fw")) for item in self.hw):
                raise ValueError("WB model or firmware does not match the selected profile")
            if writing and select_profile(model, fw, index()) != self.key:
                raise ValueError("WB profile not unique for this firmware")
        if self.serial is not None or writing:
            if writing or serial_words is None:
                serial_words = read("input", 270, 2)
            check_serial(serial_words, self.serial)
            if writing and (not self.hw or not fw or self.serial is None):
                raise ValueError("WB write requires a scanned identity")
        names = parameter_names(channels)
        values = _mode_values(self.parameters, names, fw, read, self.overrides)
        return tuple(ch for ch in channels if fw >= version(ch.wb.get("fw"))
                     and condition(ch.wb.get("condition"), values))
