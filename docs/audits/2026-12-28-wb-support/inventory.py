#!/usr/bin/env python3
"""Export the dated SA/WB catalog without contacting hardware or executing vendor code."""
import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import re
import sys
from types import SimpleNamespace

ROOT = Path(__file__).resolve().parents[3]
BRIDGE = ROOT / "opt/sa02m-modbus-mqtt"
TOOLS = ROOT / "tools/wb_profiles"
WEB = ROOT / "www/network_config"
CGI = WEB / "cgi-bin"
sys.dont_write_bytecode = True
sys.path.insert(0, str(BRIDGE))
from wb_profile import Profile
from bridge_template_channels import channel_catalog  # Pure parser used by mqtt_templates.cgi.

sys.path.insert(0, str(TOOLS))
from generate import REVISION, SOURCE_SHA256, writable  # Jinja is only used inside sources().

READ = {"coil": "FC01", "discrete": "FC02", "holding": "FC03", "input": "FC04"}
SPAN = {"bit": 1, "u8": 1, "s16": 1, "u16": 1, "s32": 2, "u32": 2, "u64": 4}
DIAGNOSTICS = {"wb-dali3-diag", "wb-led-diag", "wb-mr6c-diag"}
WIRE = """group condition fw reg_type address read_fc span bit_offset bit_width mask format
          word_order scale offset round_to units min max enum default error_value unsupported_value
          type wb_readonly readonly""".split()
FIELDS = {
    "channels": ["family", "profile", "row", "name", "title", "status", "access", "write_fc",
                 "command_range", "write_guard", "cgi_name", "web_write", "card_match", "write_evidence",
                 *WIRE, "write_address", "value", "wb_enabled", "wb_press_counter", "sporadic",
                 "semi-sporadic", "slot_stride", "source", "wb_index", "wb_variants", "subset"],
    "parameters": ["family", "profile", "row", "id", "title", "virtual", "required",
                   "allowed_values", *WIRE, "source", "subset"],
    "profiles": ["family", "profile", "title", "products", "product_urls", "hw", "slot_stride",
                 "channels", "active", "optional", "hidden", "conditional", "fw_limited",
                 "web_write", "card_match", "parameters", "virtual", "source", "source_url",
                 "source_channels", "source_parameters", "subset"],
    "gaps": ["family", "reason", "source", "source_url"],
}


def check(ok, message):
    if not ok:
        raise ValueError(message)


def digest(files):
    result = hashlib.sha256()
    for path in sorted(files):
        result.update(path.name.encode() + b"\0" + hashlib.sha256(path.read_bytes()).digest())
    return result.hexdigest()


def family(name):
    name = name.removeprefix("config-").split(".json")[0].removeprefix("wb-").lower()
    for prefix in ("map", "wbio", "wbe2-i-opentherm", "wbe2-i-ebus", "mrgb", "mr",
                   "msw", "ms", "m1w", "mai", "mao", "mcm", "mdm", "mir", "mwac"):
        if name.startswith(prefix):
            return prefix.upper()
    return name.split("-")[0].upper()


def check_upstream(path, sources):
    files = list((path / "templates").iterdir())
    check(sources <= {f.name for f in files}, "missing selected or excluded WB source")
    check(len(files) == 266 and digest(files) == SOURCE_SHA256, "upstream template tree mismatch")
    with (path / "debian/changelog").open(encoding="utf-8") as log:
        check(log.readline().startswith("wb-mqtt-serial (2.302.0) "), "unexpected upstream version")


def web_rules():
    cgi = (CGI / "mqtt_set.cgi").read_text(encoding="utf-8")
    check('! [[ "$CONTROL" =~ $MQTT_WEB_WRITE_PATTERN ]]' in cgi
          and 'lib_mqtt_write_controls.sh' in cgi and '10#$VAL > 100 ' in cgi,
          "review changed mqtt_set.cgi validation")
    library = (CGI / "lib_mqtt_write_controls.sh").read_text(encoding="utf-8")
    pattern, = re.findall(r"^MQTT_WEB_WRITE_PATTERN='([^']+)'$", library, re.M)
    card = (WEB / "static/js/wb-widgets.js").read_text(encoding="utf-8")
    js = (WEB / "static/js/mqtt.js").read_text(encoding="utf-8")
    # This field checks family eligibility, not a JS execution. The browser
    # suite exercises the corresponding channel, type and scale checks.
    if "sa02mWbOutputs?.spec(dev.template, ch)" not in card:
        return re.compile(pattern), {}
    expressions = {}
    for key in ("WB_MR", "WB_LED", "WB_MDM", "WB_MAO"):
        literals = re.findall(rf"^const {key} = /(\^[^/]+)/;", js, re.M)
        if len(literals) != 1 or f"{key}.test(template)" not in js:
            return re.compile(pattern), {}
        expressions[key] = re.compile(literals[0])
    return re.compile(pattern), expressions


def register(row):
    result = dict(row)
    result.setdefault("scale", 1)
    result.setdefault("offset", 0)
    if "address" not in row:
        return result
    span = row["words"] if row["format"] == "string" else SPAN[row["format"]]
    check(span > 0 and 0 <= row["address"] <= 65536 - span, "invalid register span")
    result.update(read_fc=READ[row["reg_type"]], span=span)
    if span > 1:
        result.setdefault("word_order", "big_endian")
    if "bit_width" in row:
        width, offset = row["bit_width"], row["bit_offset"]
        check(width >= 1 and 0 <= offset <= span * 16 - width, "invalid bit range")
        result["mask"] = f"0x{((1 << width) - 1) << offset:04X}"
    elif row["format"] == "u8":
        result["mask"] = "0x00FF"
    return result


def channel(profile, raw, live, rules):
    name = raw["name"]
    status = "hidden" if raw.get("hidden") else "active" if raw["enabled"] else "optional"
    check((live is None) == (status == "hidden"), f"{profile}/{name}: unexpected catalog visibility")
    if live:
        check(live["optional"] == (status == "optional")
              and all(live[k] == raw[k] for k in ("address", "readonly", "reg_type", "format")),
              f"{profile}/{name}: bridge projection mismatch")
    pattern, js = rules
    matched = bool(pattern.fullmatch(name))
    web = bool(live and not live["readonly"] and matched)
    card = None if not js else web and any(expr.fullmatch(profile) for expr in js.values())
    out = register(raw)
    out.update(status=status, cgi_name=matched, web_write=web, card_match=card,
               access="excluded" if not live else "read", write_evidence="none")
    check(writable(profile, dict(raw)) == (not raw["readonly"]), f"{profile}/{name}: write policy mismatch")
    if raw["readonly"]:
        return out
    check(web and status == "active" and not raw["wb_readonly"] and "mask" not in out
          and "write_address" not in raw and out["span"] == 1, f"{profile}/{name}: unexpected write")
    if raw["reg_type"] == "coil":
        out.update(write_fc="FC05", command_range="0|1")
    else:
        check(raw["reg_type"] == "holding" and raw["format"] == "u16"
              and (raw["min"], raw["max"]) == (0, 100)
              and out["scale"] in (1, 0.1),
              f"{profile}/{name}: unknown write range")
        out.update(write_fc="FC06", command_range="0..100")
    historical = (profile == "wb-mr6c" and out["write_fc"] == "FC05"
                  or profile == "wb-led-fw-3.8" and raw["address"] == 2003)
    out.update(access="conditional_rw", write_evidence="readback_20261213" if historical else "static_only")
    return out


def profile_rows(key, item, doc, products, rules):
    device, wb = doc["device"], doc["wb"]
    channels, params = device["channels"], device["parameters"]
    check(device["wb_profile"] is True and key == item["device_type"] == device["device_type"]
          and item["title"] == device["title"] and wb["hw"] == item["hw"]
          and wb["group"] == item["group"] and item.get("wb_slot_stride") == device.get("wb_slot_stride")
          and item["channels"] == len(channels) and len(params) == item["parameters"] == wb["source_parameters"],
          f"{key}: index/template mismatch")
    counts = Counter(v["wb_index"] for c in channels for v in c.get("wb_variants", [c]))
    check(set(counts) == set(range(wb["source_channels"])) and set(counts.values()) <= {1, 3},
          f"{key}: source channel coverage mismatch")
    check(len({c["name"] for c in channels}) == len(channels), f"{key}: duplicate control")
    visible = {c["name"]: c for c in channel_catalog(doc)}
    base = dict(profile=key, family=family(key), source=wb["source"], subset=wb.get("subset"),
                slot_stride=device.get("wb_slot_stride"))
    rows = [dict(base, row=n, **channel(key, c, visible.get(c["name"]), rules))
            for n, c in enumerate(channels)]
    settings = [dict(base, row=n, **register(p)) for n, p in enumerate(params)]
    guard = getattr(Profile(key, doc, {}), "_mode_guard", None)
    for row in rows:
        if guard and row["web_write"]:
            row["write_guard"] = guard(SimpleNamespace(writable=True, address=row["address"]))
            if row["write_guard"]:
                check(any(p["id"] == row["write_guard"] for p in params), f"{key}: unknown mode guard")
    summary = dict(base, **item, products=products,
                   product_urls=[f"https://wirenboard.com/ru/product/{p}/" for p in products],
                   source_channels=wb["source_channels"], source_parameters=wb["source_parameters"],
                   conditional=sum("condition" in r for r in rows), fw_limited=sum("fw" in r for r in rows),
                   virtual=sum(bool(p.get("virtual")) for p in settings))
    for state in ("active", "optional", "hidden"):
        summary[state] = sum(r["status"] == state for r in rows)
    for flag in ("web_write", "card_match"):
        summary[flag] = None if any(r[flag] is None for r in rows) else sum(r[flag] for r in rows)
    return summary, rows, settings


def inventory(upstream=None):
    paths = [BRIDGE / "wb_profiles.json", TOOLS / "products.json", TOOLS / "selection.json"]
    index, products, selection = (json.loads(p.read_bytes()) for p in paths)
    templates = {p.stem[7:]: p for p in (BRIDGE / "templates").glob("config-wb*.json")}
    check(set(templates) == set(index) | DIAGNOSTICS, "unexpected or missing WB template")
    models = defaultdict(list)
    for product, keys in products.items():
        for key in keys:
            models[key].append(product)
    check(models.keys() == index.keys() and len(products) == selection["active_products"]
          and len(index) == selection["profiles"], "product/profile mismatch")
    check(selection["revision"] == REVISION, "source revision mismatch")
    url = f"https://github.com/wirenboard/wb-mqtt-serial/blob/{selection['revision']}/templates/"
    result = {k: [] for k in FIELDS}
    rules = web_rules()
    for key in sorted(index, key=lambda k: (family(k), k)):
        doc = json.loads(templates[key].read_bytes())
        profile, channels, parameters = profile_rows(key, index[key], doc, models[key], rules)
        profile["source_url"] = url + profile["source"]
        result["profiles"].append(profile)
        result["channels"].extend(channels)
        result["parameters"].extend(parameters)
    for reason, names in selection["excluded"].items():
        result["gaps"].extend(dict(family=family(n), reason=reason, source=n, source_url=url+n) for n in names)
    selected = {r["source"] for r in result["profiles"]}
    excluded = {r["source"] for r in result["gaps"]}
    check(len(selected) == 51 and not selected & excluded
          and len(excluded) == len(result["gaps"]) == selection["excluded_count"], "source partition mismatch")
    if upstream:
        check_upstream(upstream, selected | excluded)
    for table in ("channels", "parameters"):
        check(len(result[table]) == selection[table], f"{table}: total mismatch")
        result[table].sort(key=lambda r: (r["family"], r["profile"], r.get("group", ""),
                                          r.get("condition", ""), r["row"]))
    return result


def export(table, rows, stream, delimiter):
    writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
    writer.writerow(FIELDS[table])
    for row in rows:
        values = (row.get(k, "") for k in FIELDS[table])
        writer.writerow(json.dumps(v, ensure_ascii=False, separators=(",", ":"))
                        if isinstance(v, (list, dict, bool)) else v for v in values)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("table", choices=FIELDS, nargs="?", default="channels")
    parser.add_argument("--format", choices=("tsv", "csv"), default="tsv")
    parser.add_argument("--upstream", type=Path, help="also check the unpacked wb-mqtt-serial source tree")
    args = parser.parse_args()
    try:
        tables = inventory(args.upstream)
    except (OSError, KeyError, TypeError, ValueError, re.error) as exc:
        parser.error(str(exc))
    sys.stdout.reconfigure(encoding="utf-8", newline="")
    export(args.table, tables[args.table], sys.stdout, "\t" if args.format == "tsv" else ",")


if __name__ == "__main__":
    main()
