"""Offline regression tests for the dated inventory, including mutations in memory."""
from collections import Counter
import csv
import io
import json
from pathlib import Path
import sys
import unittest
from unittest.mock import patch

sys.dont_write_bytecode = True
import inventory as audit


class InventoryTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.data = audit.inventory()
        cls.rows = cls.data["channels"]

    def test_counts_and_access(self):
        self.assertEqual({k: len(v) for k, v in self.data.items()},
                         dict(profiles=52, channels=4797, parameters=5724, gaps=66))
        self.assertEqual(Counter(r["status"] for r in self.rows),
                         dict(active=2151, optional=2237, hidden=409))
        counts = Counter(r.get("write_fc") for r in self.rows)
        permissions = tuple(sum(r[k] for r in self.rows) for k in ("cgi_name", "web_write"))
        self.assertEqual((permissions, counts["FC05"], counts["FC06"]), ((141, 111), 68, 43))
        self.assertEqual(sum(r["card_match"] for r in self.rows), 111)
        self.assertEqual(sum(bool(r.get("write_guard")) for r in self.rows),
                         32)
        self.assertEqual(sum(r["write_evidence"] == "readback_20261213" for r in self.rows), 7)
        self.assertEqual(sum("bit_width" in r for r in self.rows), 22)
        self.assertEqual(sum(r.get("mask") == "0x00FF" for r in self.rows if r["format"] == "u8"), 25)
        self.assertEqual(sum("read_fc" not in r for r in self.rows), 2)
        self.assertEqual(sum(bool(r.get("virtual")) for r in self.data["parameters"]), 42)
        self.assertFalse(any(r["web_write"] for r in self.rows if r["profile"] == "wb-dali"))

    def test_round_trip(self):
        for name, data in self.data.items():
            for delimiter in ("\t", ","):
                stream = io.StringIO()
                audit.export(name, data, stream, delimiter)
                stream.seek(0)
                parsed = csv.DictReader(stream, delimiter=delimiter)
                self.assertEqual(parsed.fieldnames, audit.FIELDS[name])
                for raw, result in zip(data, parsed, strict=True):
                    self.assertEqual(result["source"], raw["source"])
                    self.assertNotIn(None, result)
                    self.assertNotIn(None, result.values())

    def test_write_access_mutation(self):
        raw = dict(next(r for r in self.rows if r["profile"] == "wb-dali"))
        raw["readonly"] = False
        with self.assertRaisesRegex(ValueError, "write policy mismatch"):
            audit.channel("wb-dali", raw, raw | {"optional": False}, audit.web_rules())

    def test_unknown_widget_rule(self):
        read = Path.read_text

        def changed(path, **kwargs):
            text = read(path, **kwargs)
            return text.replace("const WB_MR =", "const other =") if path.name == "mqtt.js" else text
        with patch.object(Path, "read_text", changed):
            self.assertEqual(audit.web_rules()[1], {})

    def test_missing_source_channel(self):
        key = "wb-dali"
        doc = json.loads((audit.BRIDGE / "templates/config-wb-dali.json").read_bytes())
        item = json.loads((audit.BRIDGE / "wb_profiles.json").read_bytes())[key]
        doc["device"]["channels"][0]["wb_index"] = 1
        with self.assertRaisesRegex(ValueError, "source channel coverage"):
            audit.profile_rows(key, item, doc, [], audit.web_rules())

    def test_missing_source_tree(self):
        with self.assertRaisesRegex(ValueError, "missing selected"):
            audit.check_upstream(audit.BRIDGE, {"missing.json"})

    def test_invalid_mask(self):
        with self.assertRaisesRegex(ValueError, "invalid bit"):
            audit.register(dict(address=205, reg_type="input", format="u16", bit_width=2, bit_offset=15))


if __name__ == "__main__":
    unittest.main()
