"""Offline completeness and wire contracts for the installed WB catalog."""
import json
from pathlib import Path
import sys
import unittest

BRIDGE = Path(__file__).resolve().parents[1]
TOOLS = BRIDGE.parents[1] / "tools/wb_profiles"
sys.path.insert(0, str(BRIDGE))
from bridge_template_channels import channel_catalog, parse_channels
from wb_profile import condition, index, select_profile


def read(path):
    return json.loads(path.read_text(encoding="utf-8"))


def channels(model):
    doc = read(BRIDGE / "templates" / f"config-{model}.json")
    return {c["name"]: c for c in doc["device"]["channels"]}


class WbFactoryCatalog(unittest.TestCase):
    def test_current_products_only(self):
        products = read(TOOLS / "products.json")
        report = read(TOOLS / "selection.json")
        files = {
            path.stem.removeprefix("config-"): read(path)
            for path in (BRIDGE / "templates").glob("config-wb*.json")
            if read(path)["device"].get("wb_profile")
        }
        self.assertEqual((len(products), len(files)), (42, 52))
        self.assertEqual(set(files), {m for models in products.values() for m in models})
        self.assertEqual(set(files), set(index()))
        rejected = {name for batch in report["excluded"].values() for name in batch}
        kept = {doc["wb"]["source"] for doc in files.values()}
        self.assertEqual((len(kept), len(rejected)), (51, 66))
        self.assertFalse(kept & rejected)
        self.assertTrue(all(d["wb"]["group"] == "g-wb" for d in files.values()))
        self.assertEqual(len({d["device"]["title"] for d in files.values()}), len(files))
        self.assertFalse(set(files) & {"wb-mai11", "wb-msw_v3", "wb-msw_v4_lora", "wb-mr6c-nc",
                                      "wb-mwac", "wb-mrgbw-d", "wbio-ai-dv-12", "wbio-di-dr-14"})
        self.assertEqual(sum(len(d["device"]["channels"]) for d in files.values()), 4797)
        self.assertEqual(sum(len(d["device"]["parameters"]) for d in files.values()), 5724)

    def test_catalog_matches_poller_and_all_source_indexes(self):
        for key, item in index().items():
            with self.subTest(key=key):
                doc = read(BRIDGE / "templates" / f"config-{key}.json")
                dev, wb = doc["device"], doc["wb"]
                self.assertNotIn("setup", dev)
                self.assertEqual(item["title"], dev["title"])
                self.assertEqual(item["hw"], wb["hw"])
                self.assertEqual(item["channels"], len(dev["channels"]))
                self.assertEqual(item["parameters"], len(dev["parameters"]))
                self.assertEqual(wb["source_parameters"], len(dev["parameters"]))
                covered = {v["wb_index"] for c in dev["channels"] for v in c.get("wb_variants", [c])}
                self.assertEqual(covered, set(range(wb["source_channels"])))
                for p in dev["parameters"]:
                    self.assertTrue(p["id"] and p["readonly"])
                    self.assertRegex(p["title"], "[А-Яа-яЁё]")
                    self.assertEqual("address" not in p, bool(p.get("virtual")))
                visible = set()
                active = set()
                for raw in dev["channels"]:
                    self.assertRegex(raw["title"], "[А-Яа-яЁё]")
                    self.assertRegex(raw["name"], r"^[a-z0-9_]+$")
                    if raw["enabled"]:
                        active.add(raw["name"])
                    if raw.get("hidden"):
                        self.assertFalse(raw["enabled"])
                    else:
                        self.assertNotIn(raw["name"], visible)
                        visible.add(raw["name"])
                    if not raw["readonly"]:
                        self.assertTrue(item["hw"] and raw["enabled"] and not raw["wb_readonly"])
                        if raw["reg_type"] == "holding":
                            self.assertEqual((raw["min"], raw["max"], raw["format"]), (0, 100, "u16"))
                            if key.startswith("wb-mao4"):
                                suffix = "level" if "20ma" in key else "dimming_level"
                                self.assertIn(raw["address"], range(16, 20))
                                self.assertEqual(raw["name"], f"channel_{raw['address'] - 15}_{suffix}")
                                self.assertEqual(raw.get("scale", 1), 0.1 if "20ma" in key else 1)
                        else:
                            self.assertEqual((raw["reg_type"], raw["type"]), ("coil", "switch"))
                            if key in ("wb-led", "wb-led-fw-3.8"):
                                allowed = ("channel_1", "channel_2", "channel_3", "channel_4",
                                           "channels_1_2", "channels_3_4", "channels_1_2_3_4",
                                           "cct1", "cct2", "rgb_strip", None, "cct1_cct2")
                                self.assertIn(raw["address"], range(12 if key.endswith("3.8") else 10))
                                self.assertEqual(raw["name"], allowed[raw["address"]])
                                self.assertIn("dimmer_mode", raw["condition"])
                            elif key.startswith("wb-mao4"):
                                suffix = "" if "20ma" in key else "_switch"
                                self.assertIn(raw["address"], range(16, 20))
                                self.assertEqual(raw["name"], f"channel_{raw['address'] - 15}{suffix}")
                            else:
                                self.assertEqual(raw["name"], f"relay_{raw['address'] + 1}")
                self.assertTrue(active)
                self.assertEqual(active, {c.name for c in parse_channels(dev, self.fail_channel)})
                self.assertEqual(visible, {c["name"] for c in channel_catalog(doc)})

    def fail_channel(self, name, reason):
        self.fail(f"rejected {name}: {reason}")

    def test_identity_and_conditional_write_targets(self):
        self.assertEqual(select_profile("WB-LED", (3, 10, 0), index()), "wb-led-fw-3.8")
        self.assertEqual(select_profile("WB-LED", (3, 7, 1), index()), "wb-led")
        self.assertEqual(select_profile("WBMR6C", (1, 23, 0), index()), "wb-mr6c")
        self.assertEqual(select_profile("MRWL3", (1, 23, 0), index()), "wb-mr3")
        self.assertIsNone(select_profile("MAP3E", (2, 2, 0), index()))
        self.assertIsNone(select_profile("WBM1W2", (4, 35, 0), index()))
        mr = channels("wb-mr6c")
        self.assertTrue(condition(mr["relay_1"]["condition"], {"curtain1_mode": 0}))
        self.assertFalse(condition(mr["relay_1"]["condition"], {"curtain1_mode": 1}))
        self.assertTrue(mr["relay_1_v2"]["readonly"])
        self.assertEqual((mr["input_1"]["address"], mr["input_1_counter"]["address"]), (0, 32))
        led = channels("wb-led-fw-3.8")
        self.assertEqual([led["rgb_palette_" + c]["address"] for c in ("red", "green", "blue")],
                         [2011, 2012, 2013])
        self.assertTrue(condition(led["rgb_strip_brightness"]["condition"], {"dimmer_mode": 256}))
        self.assertFalse(condition(led["rgb_strip_brightness"]["condition"], {"dimmer_mode": 0}))
        for model in ("wb-led", "wb-led-fw-3.8", "wb-dali", "wb-mr6c"):
            sn = channels(model)["serial"]
            self.assertEqual((sn["enabled"], sn["reg_type"], sn["address"], sn["format"]),
                             (True, "input", 270, "u32"))
        dali = channels("wb-dali")
        self.assertFalse(any(not c["readonly"] for c in dali.values()))
        for n in range(3):
            c = dali[f"bus_{n + 1}_temperature"]
            self.assertEqual((c["enabled"], c["address"], c["format"], c["scale"]),
                             (True, 4020 + n, "s16", 0.1))

    def test_slot_and_sensor_options(self):
        for key, base in (("wbio-di-wd-14", 1000), ("wbio-do-r10a-8", 1500)):
            doc = read(BRIDGE / "templates" / f"config-{key}.json")
            for slot in range(1, 5):
                parsed = parse_channels(doc["device"], self.fail_channel, slot=slot)
                self.assertEqual(parsed[0].address, base + 1000 * (slot - 1))
        th = channels("wb-msw_v4_th")
        self.assertEqual({c["name"] for c in th.values() if c["enabled"]}, {"temperature", "humidity", "serial"})
        self.assertEqual((th["temperature"]["address"], th["humidity"]["address"]), (4, 5))
        self.assertNotIn("co2", th)
