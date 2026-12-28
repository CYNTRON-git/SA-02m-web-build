#!/usr/bin/env python3
"""Build SA register profiles from a pinned set of WB hardware specifications."""
import argparse
import hashlib
import json
import re
from collections import Counter
from pathlib import Path

from labels import channel_id, device_title, label, model_name

ROOT = Path(__file__).resolve().parents[2] / "opt/sa02m-modbus-mqtt"
REVISION = "330b54ec84faa56d8d4f147e07591a8185b75d93"
SOURCE_SHA256 = "546bb58fe33ccd1ddde2d67035fb5a2a509fa68906c52ee62e04f6a4a9a76d38"
FIELDS = (
    "condition", "fw", "scale", "offset", "word_order", "round_to", "min", "max",
    "units", "type", "group", "default", "required", "enum", "allowed_values",
    "hidden", "sporadic", "semi-sporadic", "value", "write_address",
)
UNITS = {
    "temperature": "deg C", "power": "W", "current": "A", "voltage": "V",
    "power_consumption": "kWh", "rel_humidity": "%", "resistance": "Ohm",
    "lux": "lx", "sound_level": "dB",
}
# Control requires positive identification of a simple output. Most holding
# registers and many coils are commands, settings or parts of a state machine.
RELAY = re.compile(r"wb-(?:mr(?:3|6c|6cu|6cv3|wm2|m2-mini)|mdm3(?:-fw-2\.12)?)$")
LED = ("wb-led", "wb-led-fw-3.8")
MAO = ("wb-mao4", "wb-mao4-fw-2.9")
MAO_CURRENT = ("wb-mao4-20ma", "wb-mao4-20ma-fw-2.9")

# WB-LED on/off coil, brightness register and exact HR4000 mode set.
# Coil 10 changes hue continuously. H21xx and H22xx have side effects.
LED_OUTPUTS = {
    "channel_1": (0, 2000, (0, 16, 32)),
    "channel_2": (1, 2001, (0, 16, 32)),
    "channel_3": (2, 2002, (0, 1, 2)),
    "channel_4": (3, 2003, (0, 1, 2, 256)),
    "channels_1_2": (4, 2004, (1, 17, 33)),
    "channels_3_4": (5, 2005, (16, 17, 18)),
    "channels_1_2_3_4": (6, 2006, (512,)),
    "cct1": (7, 2008, (2, 18, 34)),
    "cct2": (8, 2010, (32, 33, 34)),
    "rgb_strip": (9, 2016, (256,)),
    "cct1_cct2": (11, 2019, (768,)),
}


def sources(directory):
    """Check the entire source tree before rendering any Jinja include."""
    from jinja2 import DictLoader, Environment

    digest = hashlib.sha256()
    files = {}
    for path in sorted(directory.iterdir()):
        data = path.read_bytes()
        digest.update(path.name.encode() + b"\0" + hashlib.sha256(data).digest())
        files[path.name] = data.decode()
    if digest.hexdigest() != SOURCE_SHA256:
        raise ValueError(f"unexpected template tree, expected wb-mqtt-serial {REVISION}")
    env = Environment(loader=DictLoader(files), autoescape=False)
    for filename, source in files.items():
        if filename.endswith(".jinja"):
            source = env.get_template(filename).render()
        # The source is JSON with line comments. Preserve quoted URLs.
        doc = json.loads(re.sub(r'("(?:[^"\\]|\\.)*")|//[^\n]*', lambda m: m[1] or "", source))
        if doc.get("group") in ("g-wb", "g-wb-old") or doc["device"]["name"].lower().startswith("wb"):
            model = filename.removeprefix("config-").split(".json")[0].lower()
            if not model.startswith("wb"):
                model = "wb-" + model
            yield model, filename, doc


def number(value):
    return int(value, 0) if isinstance(value, str) else value


def parameters(device):
    rows = device.get("parameters", [])
    if isinstance(rows, dict):
        return [dict(row, id=key) for key, row in rows.items()]
    return rows


def register(row, shift=0):
    result = {key: row[key] for key in FIELDS if key in row}
    if "max:" in row:
        result["max"] = row["max:"]
    kind = row.get("reg_type", "holding")
    if kind == "press_counter":
        kind = "input"
        result["wb_press_counter"] = True
    result["reg_type"] = kind
    result["format"] = row.get("format", "u16" if kind in ("input", "holding") else "bit")
    if "address" in row:
        parts = str(row["address"]).split(":")
        result["address"] = number(parts[0]) + shift
        if len(parts) > 1:
            _, offset, width = parts
            result.update(bit_offset=int(offset), bit_width=int(width))
    if result["format"] == "string":
        result["words"] = row["string_data_size"]
    if result.get("type") in UNITS:
        result.setdefault("units", UNITS[result["type"]])
    for key in ("error_value", "unsupported_value"):
        if key in row:
            result[key] = number(row[key])
    result["wb_readonly"] = bool(kind in ("discrete", "input") or row.get("readonly") or row.get("read_only"))
    result["readonly"] = True
    return result


def parameter(row, shift):
    record = register(row, shift)
    key = row["id"]
    record["id"] = key
    record["title"] = label(key)
    if "address" not in record:
        record["virtual"] = True
    return record


def writable(model, row):
    """Admit only paired, readable outputs. All settings stay read-only."""
    if row["wb_readonly"] or not row["enabled"] or row.get("hidden"):
        return False
    if any(k in row for k in ("write_address", "bit_offset", "bit_width", "round_to")) or row.get("offset"):
        return False
    name, address = row["name"], row["address"]
    binary = (row["reg_type"], row["type"], row["format"]) == ("coil", "switch", "bit")
    level = (row["reg_type"], row["type"], row["format"]) == ("holding", "range", "u16")
    scale = row.get("scale", 1)
    if not (binary or level) or type(scale) not in (int, float):
        return False

    if model in MAO + MAO_CURRENT:
        # Direct levels only. Raw V/mA, auto-on, scenes and ramps are distinct.
        if row.get("condition") or address not in range(16, 20):
            return False
        n = address - 15
        current = model in MAO_CURRENT
        switch = f"channel_{n}" if current else f"channel_{n}_switch"
        percent = f"channel_{n}_level" if current else f"channel_{n}_dimming_level"
        if binary:
            return scale == 1 and name == switch
        return (name == percent and scale == (0.1 if current else 1)
                and row.get("min", 0) == 0 and row.get("max") == 100
                and (not current or row.get("units") == "%"))

    if scale != 1:
        return False
    if model in LED:
        key = name.removesuffix("_brightness")
        if key not in LED_OUTPUTS or (key == "cct1_cct2" and model == "wb-led"):
            return False
        coil, holding, modes = LED_OUTPUTS[key]
        condition = "(" + "||".join(f"dimmer_mode=={mode}" for mode in modes) + ")"
        if row.get("condition") != condition:
            return False
        if binary:
            return name == key and address == coil
        return (name == key + "_brightness" and address == holding
                and row.get("min") == 0 and row.get("max") == 100)
    if binary and RELAY.fullmatch(model):
        return address in range(6) and name == f"relay_{address + 1}"
    return (level and model in ("wb-mdm3", "wb-mdm3-fw-2.12")
            and address in range(3) and name == f"channel_{address + 1}"
            and row.get("min", 0) == 0 and row.get("max") == 100)


def channel(model, row, shift, source_number):
    record = register(row, shift)
    name = channel_id(row)
    record["name"] = name
    record["title"] = label(name)
    record.setdefault("type", "switch" if record["format"] == "bit" else "value")
    record["wb_enabled"] = row.get("enabled", True)
    record["wb_index"] = source_number
    if record["type"] == "pushbutton" or "address" not in record:
        record["hidden"] = True
    # Maintain coverage of the independently qualified diagnostic profiles.
    diagnostic = model == "wb-dali" and record["reg_type"] == "input" and record.get("address") in range(4020, 4023)
    record["enabled"] = bool(
        (diagnostic or record["wb_enabled"]) and "address" in record
        and not record.get("hidden")
    )
    record["readonly"] = not writable(model, record)
    if not record["readonly"] and record["reg_type"] == "holding":
        record.setdefault("min", 0)
    return record


def expand(model, device):
    shift = device.get("stride", 0) + device.get("shift", 0)
    settings = [parameter(p, shift) for p in parameters(device)]
    result = []
    if device.get("subdevices"):
        raise ValueError("unexpected legacy template")
    for index, row in enumerate(device["channels"]):
        if "consists_of" not in row:
            result.append(channel(model, row, shift, index))
            continue
        if row["type"] != "rgb" or len(row["consists_of"]) != 3:
            raise ValueError("unexpected composite channel")
        for name, element in zip(("red", "green", "blue"), row["consists_of"]):
            part = dict(row, **element)
            part.update(name=row["name"] + " " + name, type="value")
            result.append(channel(model, part, shift, index))
    return result, settings


def unique_channels(rows):
    # A pair of complementary event/poll definitions describes a single input
    # when SA polls it. Never collapse differing formats, access or defaults.
    seen = {}
    counts = Counter()
    result = []
    for row in rows:
        key = json.dumps({k: v for k, v in row.items() if k not in ("condition", "sporadic", "wb_index")})
        first = seen.get(key)
        if (first and all("condition" in x and "sporadic" in x for x in (first, row))
                and first["sporadic"] != row["sporadic"]):
            first["wb_variants"] = [{k: x[k] for k in ("condition", "sporadic", "wb_index")} for x in (first, row)]
            first["condition"] = f"({first['condition']})||({row['condition']})"
            first.pop("sporadic")
            continue
        seen[key] = row
        counts[row["name"]] += 1
        n = counts[row["name"]]
        if n > 1:
            row["name"] += f"_v{n}"
            row["title"] += f" ({n})"
        result.append(row)
    return result


def profile(model, filename, doc):
    device = doc["device"]
    rows, settings = expand(model, device)
    rows = unique_channels(rows)
    name = model_name(model, device["name"])
    title = device_title(model, name)
    # Hardware versions that were retired still share a vendor profile with
    # the current products. Limit identification to the current revision.
    hw = [h for h in doc.get("hw", []) if h["signature"] not in ("WBM1W2", "MAI2CC")]

    wb = {"source": filename, "device_type": doc["device_type"], "group": doc.get("group", "g-wb"),
          "hw": hw, "source_channels": len(device["channels"]),
          "source_parameters": len(parameters(device))}
    header = {"name": name, "title": title, "device_type": model, "wb_profile": True,
              "max_read_registers": device.get("max_read_registers") or 32}
    index = {"title": title, "hw": wb["hw"], "device_type": model, "group": wb["group"],
             "channels": len(rows), "parameters": len(settings)}
    if device.get("min_request_interval"):
        header["min_request_interval"] = device["min_request_interval"]
    if device.get("stride"):
        header["wb_slot_stride"] = index["wb_slot_stride"] = device["stride"]
    return index, {"wb": wb, "device": dict(header, channels=rows, parameters=settings)}


def compact(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def encoded(doc):
    # One row per register keeps diffs readable without a large pretty-print.
    device = doc["device"].copy()
    lists = {key: device.pop(key) for key in ("channels", "parameters")}
    text = '{"wb":' + compact(doc["wb"]) + ',\n"device":' + compact(device)[:-1]
    for key, rows in lists.items():
        text += ',\n"' + key + '":[\n' + ",\n".join(map(compact, rows)) + "\n]"
    return text + "}}\n"


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path, help="wb-mqtt-serial v2.302.0 source directory")
    parser.add_argument("--check", action="store_true", help="compare against installed profiles")
    args = parser.parse_args()
    products = json.loads(Path(__file__).with_name("products.json").read_text())
    keep = {key for names in products.values() for key in names}
    excluded = {"old_group": [], "deprecated": [], "out_of_catalog": []}
    output = {}
    index = {}
    for model, filename, doc in sources(args.upstream / "templates"):
        if doc.get("group") == "g-wb-old":
            excluded["old_group"].append(filename)
            continue
        if doc.get("deprecated") or "deprecated" in filename:
            excluded["deprecated"].append(filename)
            continue
        if model not in keep:
            excluded["out_of_catalog"].append(filename)
            continue
        if model in index:
            raise ValueError(f"duplicate model {model}")
        index[model], payload = profile(model, filename, doc)
        output[ROOT / f"templates/config-{model}.json"] = encoded(payload)
        if model == "wb-msw_v4":
            # TH shares the v.4 register map but lacks the full sensor suite.
            # Its narrower manual profile must not compete for auto-discovery.
            th = "wb-msw_v4_th"
            device = doc["device"]
            subset = dict(device, channels=[
                ch for ch in device["channels"] if ch["reg_type"] == "input"
                and ch["address"] in (4, 5, 101, 102, 104, 121, 122, 123, 124,
                                      250, 270, 284, 285, 304, 366, 367)
            ], parameters=[p for p in parameters(device) if p["id"] in {
                "selfheating_compensation_deg", "baud_rate", "rs485_response_delay_ms",
            }])
            index[th], narrow = profile(th, filename, dict(doc, device=subset, hw=[]))
            narrow["wb"]["subset"] = model
            output[ROOT / f"templates/config-{th}.json"] = encoded(narrow)
    if set(index) != keep:
        raise ValueError(f"missing or extra profiles {set(index) ^ keep}")
    report = {
        "revision": REVISION,
        "active_products": len(products),
        "profiles": len(index),
        "channels": sum(v["channels"] for v in index.values()),
        "parameters": sum(v["parameters"] for v in index.values()),
        "excluded_count": sum(map(len, excluded.values())),
        "excluded": excluded,
    }
    output[Path(__file__).with_name("selection.json")] = json.dumps(report, indent=2) + "\n"
    output[ROOT / "wb_profiles.json"] = "{\n" + ",\n".join(
        compact(k) + ":" + compact(v) for k, v in index.items()) + "\n}\n"
    # Retired factory files must not survive a catalogue rebuild. Never
    # remove a locally authored file or the separate diagnostic templates.
    for path in (ROOT / "templates").glob("config-wb*.json"):
        if path not in output and json.loads(path.read_text()).get("device", {}).get("wb_profile"):
            raise SystemExit(f"unexpected WB profile, review for removal: {path}")
    for path, text in output.items():
        if args.check:
            if path.read_bytes() != text.encode():
                raise SystemExit(f"profile mismatch: {path}")
        else:
            path.write_bytes(text.encode())
    print(len(index), "profiles,", sum(v["channels"] for v in index.values()), "channels,",
          sum(v["parameters"] for v in index.values()), "parameters")


if __name__ == "__main__":
    main()
