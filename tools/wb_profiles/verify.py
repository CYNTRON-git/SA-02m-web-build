#!/usr/bin/env python3
"""Compare installed addresses and wire properties to every selected source row."""
import argparse
from collections import defaultdict
import json
from pathlib import Path

from generate import ROOT, sources, writable


def verify_register(model, raw, target, shift):
    def equal(field, expected):
        if target.get(field) != expected:
            name = target.get("name", target.get("id"))
            raise ValueError(f"{model}/{name} {field}: expected {expected!r}, got {target.get(field)!r}")

    kind = raw.get("reg_type", "holding")
    equal("reg_type", "input" if kind == "press_counter" else kind)
    if "address" in raw:
        address, *bits = str(raw["address"]).split(":")
        equal("address", int(address, 0) + shift)
        if bits:
            equal("bit_offset", int(bits[0]))
            equal("bit_width", int(bits[1]))
    else:
        equal("address", None)
    equal("format", raw.get("format", "bit" if kind in ("discrete", "coil") else "u16"))
    for key in ("scale", "round_to", "offset", "word_order", "fw", "write_address",
                "enum", "default", "allowed_values", "min", "max", "units"):
        if key in raw:
            equal(key, raw[key])
    for key in ("error_value", "unsupported_value"):
        if key in raw:
            equal(key, int(str(raw[key]), 0))
    if "string_data_size" in raw:
        equal("words", raw["string_data_size"])
    if target.get("readonly") is False:
        if kind not in ("coil", "holding") or raw.get("readonly") or raw.get("read_only"):
            raise ValueError(f"invalid write permission on {model}/{target['name']}")


def verify(model, original, profile):
    rows = defaultdict(list)
    for row in profile["channels"]:
        if row.get("readonly") is not (not writable(model, row)):
            raise ValueError(f"unexpected output permission {model}/{row['name']}")
        for variant in row.get("wb_variants", [row]):
            rows[variant["wb_index"]].append((row, variant))
    if sorted(rows) != list(range(len(original["channels"]))):
        raise ValueError(f"missing source channel in {model}")
    shift = original.get("stride", 0) + original.get("shift", 0)
    for i, raw in enumerate(original["channels"]):
        parts = raw.get("consists_of", [raw])
        if len(parts) != len(rows[i]):
            raise ValueError(f"component count {model}/{i}")
        for part, (target, variant) in zip(parts, rows[i]):
            if (variant.get("condition") != raw.get("condition")
                    or target["wb_enabled"] != raw.get("enabled", True)
                    or variant.get("sporadic") != raw.get("sporadic")):
                raise ValueError(f"conditional variant mismatch {model}/{i}")
            verify_register(model, part, target, shift)
    params = original.get("parameters", [])
    if isinstance(params, dict):
        params = [dict(row, id=key) for key, row in params.items()]
    if len(params) != len(profile["parameters"]):
        raise ValueError(f"missing source parameter in {model}")
    for raw, target in zip(params, profile["parameters"]):
        if target.get("readonly") is not True:
            raise ValueError(f"writable parameter {model}/{target['id']}")
        if raw["id"] != target["id"] or raw.get("condition") != target.get("condition"):
            raise ValueError(f"parameter mismatch {model}/{target['id']}")
        verify_register(model, raw, target, shift)
    return len(rows), len(params)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("upstream", type=Path)
    args = parser.parse_args()
    source = {filename: d["device"] for _, filename, d in sources(args.upstream / "templates")}
    keys = json.loads((ROOT / "wb_profiles.json").read_text())
    totals = [0, 0]
    count = 0
    outputs = 0
    for model in keys:
        profile = json.loads((ROOT / "templates" / f"config-{model}.json").read_text())
        wb = profile["wb"]
        if wb["hw"] != keys[model]["hw"]:
            raise ValueError(f"hardware index mismatch {model}")
        for row in profile["device"]["channels"]:
            if not row["readonly"]:
                if not wb["hw"] or wb.get("subset"):
                    raise ValueError(f"unidentified writable profile {model}")
                outputs += 1
        if wb.get("subset"):
            continue  # The narrower TH variant has a dedicated offline test.
        channels, parameters = verify(model, source[wb["source"]], profile["device"])
        count += 1
        totals[0] += channels
        totals[1] += parameters
    print(f"{count} source profiles, {totals[0]} channels, {totals[1]} parameters verified, "
          f"{outputs} command targets")


if __name__ == "__main__":
    main()
