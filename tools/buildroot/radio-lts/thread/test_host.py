import unittest
from copy import deepcopy

import host


class HostPolicy(unittest.TestCase):
    def setUp(self):
        self.radio = dict(id="0123456789abcdef", stack="otrcp", protocol="thread", variant="sonoff",
                          resource="shared", issue="", persistent=True, generation="17")
        self.path = "/dev/serial/by-id/usb-SONOFF_Dongle_Plus_MG24_ABC-if00-port0"
        self.cfg = dict(id=self.radio["id"], serial=self.path, lan="eth0", baud=460800, flow=False)
        self.items = [self.radio, dict(self.radio, id="a"*16, protocol="zigbee", stack="ember")]
        self.status = dict(ok=True, protocols=dict(thread=dict(selected=self.cfg["id"])),
                           selected="", radios=[deepcopy(self.radio)])

    def build(self, **changes):
        return host.arguments(dict(self.cfg, **changes), self.items, self.status, lambda r: self.path)

    def test_bound_url_only(self):
        self.assertEqual(self.build()[-1], "spinel+hdlc+uart://" + self.path +
                         "?uart-baudrate=460800&uart-exclusive")
        self.assertTrue(self.build(flow=True)[-1].endswith("&uart-flow-control"))

    def test_unsafe_inputs(self):
        for cfg in (dict(lan="lo"), dict(lan="eth0%"), dict(flow=1), dict(baud=115200.0),
                    dict(id="a"*16), dict(serial="/dev/ttyUSB0"), dict(key=""),
                    dict(serial=self.path + "?uart-reset"), dict(serial=self.path+"2")):
            with self.subTest(cfg=cfg), self.assertRaises(ValueError):
                self.build(**cfg)
        with self.assertRaises(ValueError):
            host.fields([("baud", 115200), ("baud", 460800)])

    def test_state_and_hotswap(self):
        for change in (dict(issue="verify_station"), dict(generation="18"), dict(persistent=False)):
            self.status["radios"][0] = dict(self.radio, **change)
            with self.assertRaises(ValueError):
                self.build()
        self.status["radios"][0] = self.radio
        self.status["selected"] = "a"*16
        with self.assertRaises(ValueError):
            self.build()
        self.status["selected"] = ""
        self.items.append(self.radio)
        with self.assertRaises(ValueError):
            self.build()

    def test_claim_readable_for_service_and_not_public(self):
        import tempfile
        from pathlib import Path
        with tempfile.TemporaryDirectory() as directory:
            target = Path(directory) / "claim"
            host.publish_claim(self.cfg["id"], target)
            self.assertEqual(target.stat().st_mode & 0o777, 0o640)
            self.assertEqual(target.read_text(), self.cfg["id"])
            self.assertEqual(list(target.parent.iterdir()), [target])

    def test_no_selection(self):
        self.status["protocols"]["thread"]["selected"] = ""
        with self.assertRaises(ValueError):
            self.build()
