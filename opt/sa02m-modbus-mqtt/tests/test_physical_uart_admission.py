"""Offline-only checks for physical endpoint refusal, never UART traffic."""
from copy import deepcopy
import os
from pathlib import Path
import stat
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import bridge_admission
import bridge_bus
import bridge_roster


# Mock character-device numbers; actual tty numbering changes with board revision.
LAYOUTS = ({1: 0, 2: 3, 3: 4, 4: 5, 5: 7}, {1: 3, 2: 4, 3: 5, 4: 7})


def configure(kind, device_id, port, address=20, **extra):
    return {"type": kind, "id": device_id, "port": port, "address": address, **extra}


def stat_map(layout):
    records = {}
    for com, tty in layout.items():
        node = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=os.makedev(4, 64 + tty))
        for name in (f"COM{com}", f"RS-485-{com - 1}", f"ttyS{tty}"):
            records["/dev/" + name] = node
    return records


class PhysicalUartAdmissionTests(unittest.TestCase):
    def metadata(self, records):
        def read(path):
            if path not in records:
                raise FileNotFoundError(path)
            return records[path]
        return patch.object(bridge_bus, "_stat_uart_node", side_effect=read, create=True)

    def test_competing_unit_refuses_both_without_rebinding(self):
        for layout in LAYOUTS:
            for alias in ("/dev/RS-485-3", f"/dev/ttyS{layout[4]}"):
                with self.subTest(layout=layout, alias=alias), self.metadata(stat_map(layout)):
                    rows = [
                        configure("template", "first", "/dev/COM4", baudrate=115200),
                        configure("template", "candidate", alias, baudrate=9600),
                        configure("template", "other", "/dev/COM3"),
                    ]
                    baseline = deepcopy(rows)
                    expect = [{"index": 0, "id": "first", "reason": "duplicate_modbus_address"},
                              {"index": 1, "id": "candidate", "reason": "duplicate_modbus_address"}]
                    self.assertEqual(bridge_bus.validate_devices(rows), expect)
                    admitted, rejected = bridge_admission.prepare_devices(rows, bridge_bus)
                    self.assertEqual(rejected, expect)
                    self.assertEqual(list(admitted), [2])
                    self.assertEqual(admitted[2][1].port_path, "/dev/COM3")
                    self.assertEqual([r["com"] for r in bridge_roster.prepare(rows)], ["COM3"])
                    self.assertEqual(bridge_bus.device_bus(rows[1]).port, alias)
                    self.assertEqual(rows, baseline)

    def test_distinct_units_or_actual_uart_do_not_collide(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout), self.metadata(stat_map(layout)):
                a = configure("template", "a", "/dev/COM4")
                for b in (configure("template", "b", "/dev/RS-485-3", address=21),
                          configure("template", "b", f"/dev/ttyS{layout[3]}")):
                    self.assertEqual(bridge_bus.validate_devices([a, b]), [])
                    self.assertEqual(bridge_bus.device_bus(b).port, b["port"])

    def test_mixed_framing_is_also_detected_across_aliases(self):
        for layout in LAYOUTS:
            with self.subTest(layout=layout), self.metadata(stat_map(layout)):
                rows = [configure("template", "modbus", "/dev/COM4"),
                        configure("spodes", "hdlc", f"/dev/ttyS{layout[4]}"),
                        configure("template", "keep", "/dev/COM2")]
                self.assertEqual(
                    [(v["index"], v["reason"]) for v in bridge_bus.validate_devices(rows)],
                    [(0, "mixed_framing"), (1, "mixed_framing")],
                )

    def test_two_com_names_for_one_kernel_device_are_not_independent(self):
        records = stat_map(LAYOUTS[0])
        records["/dev/COM3"] = records["/dev/COM4"]
        rows = [configure("template", "a", "/dev/COM4"),
                configure("template", "b", "/dev/COM3")]
        with self.metadata(records):
            self.assertEqual([r["index"] for r in bridge_bus.validate_devices(rows)], [0, 1])

    def test_missing_nonchar_and_custom_names_are_not_physical_evidence(self):
        records = stat_map(LAYOUTS[0])
        dev = records["/dev/COM4"].st_rdev
        del records["/dev/RS-485-3"]
        records["/dev/ttyS5"] = SimpleNamespace(st_mode=stat.S_IFREG, st_rdev=dev)
        records["/dev/custom"] = records["/dev/COM4"]
        first = configure("template", "first", "/dev/COM4")
        for alias in ("/dev/RS-485-3", "/dev/ttyS5", "/dev/ttyS99", "/dev/custom"):
            with self.subTest(alias=alias), self.metadata(records) as read:
                second = configure("template", "other", alias)
                self.assertEqual(bridge_bus.validate_devices([first, second]), [])
                self.assertEqual(bridge_bus.device_bus(second).port, alias)
                observed = {c.args[0] for c in read.call_args_list}
                self.assertFalse(observed & {"/dev/custom", "/dev/ttyS99"})
        with self.metadata({}):
            self.assertEqual(len(bridge_bus.validate_devices([first, dict(first, id="duplicate")])), 2)
