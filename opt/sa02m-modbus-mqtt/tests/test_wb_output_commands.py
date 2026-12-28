"""Exercise the factory profiles, command callbacks and real RTU codec in memory.

Only the UART and MQTT publisher are simulated. A correct write echo alone
does not update the receiver banks and cannot satisfy the readback check.
"""
from decimal import Decimal
import json
import re
import struct
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_template_poller import TEMPLATES_DIR, _poller
from bridge_template import TemplatePoller
import bridge_serial
from bridge_mqtt import DeviceLiveCache
import wb_profile


class Receiver:
    def __init__(self, model, fw, mode=0):
        self.words = {(4, 270): 1, (4, 271): 2, (3, 4000): mode}
        self.identity(model, fw)
        self.events = []
        self.fault = None
        self.response = b""

    def identity(self, model, fw):
        for start, value, size in ((200, model, 20), (250, fw, 16)):
            self.words.update({(3, start + i): ord(c) for i, c in enumerate(value.ljust(size, "\0"))})

    def reset_input_buffer(self):
        self.response = b""

    @property
    def in_waiting(self):
        return len(self.response)

    def read(self, count):
        data, self.response = self.response[:count], self.response[count:]
        return data

    def flush(self):
        pass

    def write(self, req):
        addr, fc, start, arg = struct.unpack(">BBHH", req[:-2])
        if (addr != 30 or fc not in (1, 2, 3, 4, 5, 6)
                or req[-2:] != struct.pack("<H", bridge_serial.crc16(req[:-2]))):
            raise AssertionError("unexpected frame")
        self.events.append((fc, start, arg))
        if fc in (5, 6):
            if fc == 5 and arg not in (0, 0xff00):
                raise AssertionError("invalid coil encoding")
            if self.fault != "echo_only":
                self.words[1 if fc == 5 else 3, start] = int(bool(arg)) if fc == 5 else arg
            if self.fault == "lost_ack":
                raise TimeoutError("lost acknowledgement after commit")
            frame = req[:-2]
        else:
            data = [self.words.get((fc, start+i), 0) for i in range(arg)]
            if fc <= 2:
                payload = sum(bit << i for i, bit in enumerate(data)).to_bytes((arg+7)//8, "little")
            else:
                payload = struct.pack(f">{arg}H", *data)
            frame = bytes([addr, fc, len(payload)]) + payload
        crc = bridge_serial.crc16(frame)
        if (self.fault == "read_crc" and len(self.events) > 1
                and self.events[-2][0] in (5, 6)):
            crc ^= 1
        self.response = frame + struct.pack("<H", crc)
        return len(req)


class OutputTests(unittest.TestCase):
    def setUp(self):
        for stub in (patch.object(bridge_serial.serial, "STOPBITS_ONE", 1, create=True),
                     patch.object(bridge_serial.time, "sleep", lambda _t: None),
                     patch.object(DeviceLiveCache, "flush_file", lambda *_: None)):
            stub.start()
            self.addCleanup(stub.stop)

    def prepare(self, key, model, fw, mode=0, serial=65538, **cfg):
        wire = Receiver(model, fw, mode)
        port = bridge_serial.ModbusSerial("in-memory", 9600, inter_frame_delay_s=0)
        port._ensure_open = lambda: wire
        dev, pub = _poller(key, TEMPLATES_DIR, wb_serial=serial, poll_s=0, **cfg)
        self.assertFalse(dev._load_error)
        dev.get_port = lambda: port
        dev._wb_submit = lambda name, job: job()
        dev.setup()
        self.assertFalse(wire.events)
        self.callbacks = {c.args[1]: c.args[2] for c in pub.subscribe_writeback.call_args_list}
        dev.poll_io()
        self.assertTrue(dev._online)
        self.assertFalse([req for req in wire.events if req[0] > 4])
        self.dev, self.pub, self.wire = dev, pub, wire

    def send(self, name, value, *, retain=False):
        self.pub.reset_mock()
        self.wire.events.clear()
        message = SimpleNamespace(payload=value.encode(), retain=retain)
        self.callbacks[name](None, None, message)
        return [request for request in self.wire.events if request[0] > 4]

    def rejected(self, name, value):
        self.assertEqual(self.send(name, value), [])
        self.pub.pub_control.assert_not_called()
        self.pub.pub_error.assert_called_with(self.dev.device_id, name, "w")

    def confirmed(self, name, value, fc, reg, raw):
        writes = self.send(name, value)
        self.assertEqual(writes, [(fc, reg, raw)])
        self.assertEqual(self.wire.events[-2:], [(fc, reg, raw), (1 if fc == 5 else 3, reg, 1)])
        for req in ((3, 200, 20), (3, 250, 16), (4, 270, 2)):
            self.assertIn(req, self.wire.events[:-2])
        self.pub.pub_control.assert_called_once_with(self.dev.device_id, name, value, force=True)
        self.pub.pub_error.assert_called_with(self.dev.device_id, name, "")

    def test_all_bound_outputs_through_rtu(self):
        # The actual subscribed set must equal the factory policy AND web enum.
        root = TEMPLATES_DIR.parents[2]
        rules = (root / "www/network_config/cgi-bin/lib_mqtt_write_controls.sh").read_text()
        pattern = re.search(r"MQTT_WEB_WRITE_PATTERN='([^']+)'", rules)[1]
        wanted, confirmed = set(), set()
        for key, meta in wb_profile.index().items():
            channels = json.loads((TEMPLATES_DIR / f"config-{key}.json").read_text())["device"]["channels"]
            allowed = {c["name"] for c in channels if not c["readonly"]}
            if not allowed:
                continue
            wanted.update((key, name) for name in allowed)
            self.assertTrue(all(re.fullmatch(pattern, name) for name in allowed))
            model = meta["hw"][0]["signature"]
            fw = {"wb-led": "3.7.0", "wb-mdm3": "2.11.0", "wb-mao4": "2.8.0",
                  "wb-mao4-20ma": "2.8.0"}.get(key, "4.0.0")
            modes = (0, 17, 34, 256, 512, 768) if key.startswith("wb-led") else (0,)
            for mode in modes:
                if key == "wb-led" and mode == 768:
                    continue
                self.prepare(key, model, fw, mode)
                self.assertEqual(set(self.callbacks), allowed)
                for ch in self.dev._wb.active:
                    if not ch.writable:
                        continue
                    with self.subTest(key=key, mode=mode, name=ch.name):
                        if ch.reg_type == "coil":
                            self.confirmed(ch.name, "1", 5, ch.address, 0xff00)
                        elif "20ma" in key:
                            self.confirmed(ch.name, "0.3", 6, ch.address, 3)
                        else:
                            self.confirmed(ch.name, "27", 6, ch.address, 27)
                        confirmed.add((key, ch.name))
        self.assertEqual(len(wanted), 111)
        self.assertEqual(confirmed, wanted)

    def test_legacy_profiles_require_valid_identity_and_type(self):
        self.prepare("wb-mao4", "WBMAO4", "0.0.0")
        self.rejected("channel_1_switch", "1")
        ch = next(c for c in self.dev._wb.active if c.name == "channel_1_dimming_level")
        for value in (True, 1.25, None, 80):
            with self.assertRaises(ValueError):
                wb_profile.output_word(ch, value)
        other = next(c for c in self.dev._wb.active if c.name == "serial")
        with self.assertRaises(ValueError):
            wb_profile.output_word(other, "1")

    def test_all_current_levels_and_bad_steps(self):
        self.prepare("wb-mao4-20ma-fw-2.9", "WB-MAO4-20mA", "2.9.0")
        ch = next(c for c in self.dev._wb.active if c.name == "channel_4_level")
        for i in range(1001):
            payload = str(Decimal(i)/10)
            self.assertEqual(wb_profile.output_word(ch, payload), i)
            self.assertEqual(Decimal(wb_profile.reading(ch, i)), Decimal(payload))
        for value in ("-0.1", "100.1", "3.01", "nan", "inf", "1e0", "1.0000000000000000001"):
            self.rejected(ch.name, value)
        self.confirmed(ch.name, "99.9", 6, 19, 999)
        self.confirmed(ch.name, "100", 6, 19, 1000)
        self.confirmed(ch.name, "0", 6, 19, 0)
        self.assertIn((3, 63, 1), self.wire.events)

    def test_no_numeric_alias_or_retained_command(self):
        self.prepare("wb-led-fw-3.8", "WB-LED", "3.8.0", 0)
        self.rejected("channel_1", "2")  # same MQTT name as a valid MDM3 percentage
        self.rejected("channel_1_brightness", "0.1")
        self.assertFalse(self.send("channel_1", "1", retain=True))
        self.assertFalse(self.wire.events)
        self.prepare("wb-mdm3-fw-2.12", "WBMD3", "2.12.0")
        self.confirmed("channel_1", "2", 6, 0, 2)

    def test_cross_mode_and_wrong_receiver(self):
        self.prepare("wb-led-fw-3.8", "WB-LED", "3.10.0", 256)
        self.rejected("channel_1", "1")
        self.wire.words[3, 4000] = 0
        self.rejected("rgb_strip", "1")
        self.rejected("channel_4", "1")  # shared between modes, still stale
        self.wire.words[3, 4000] = 256
        self.wire.words[4, 271] = 44
        self.rejected("rgb_strip", "1")
        self.wire.words[4, 271] = 2
        for model, fw in (("WBMAO4", "3.10.0"), ("WB-LED", "3.7.0"), ("WB-LED", "bad"),
                          ("WB-LED", "3.10.1")):
            self.wire.identity(model, fw)
            self.rejected("rgb_strip", "1")

    def test_unknown_custom_and_changed_ranges(self):
        for key, model, register, control in (
                ("wb-mao4-fw-2.9", "WBMAO4", 10, "channel_1_switch"),
                ("wb-mao4-20ma-fw-2.9", "WB-MAO4-20mA", 60, "channel_1")):
            self.prepare(key, model, "2.10.0")
            self.wire.words[3, register] = 1
            self.rejected(control, "1")
            self.dev.fmb_firmware_invalidate()
            self.dev.poll_io()
            self.confirmed(control, "1", 5, 16, 0xff00)
            for mode in (100, 65535):
                self.wire.words[3, register] = mode
                self.rejected(control, "0")
                self.dev.fmb_firmware_invalidate()
                self.dev.poll_io()
                self.assertNotIn(control, {c.name for c in self.dev._wb.active})
                self.rejected(control, "0")

    def test_no_binding_without_scan_or_over_mbap(self):
        self.prepare("wb-mao4-fw-2.9", "WBMAO4", "2.9.0", serial=None)
        self.assertFalse(self.callbacks)
        cfg = dict(id="mbap", address=30, type="template", template="wb-mao4-fw-2.9",
                   wb_serial=65538, transport="tcp", host="192.0.2.7", tcp_port=502)
        with patch.dict("os.environ", {"SA02M_WB_TEMPLATES_DIR": str(TEMPLATES_DIR)}):
            dev = TemplatePoller(cfg, Mock())
        self.assertTrue(dev._channels)
        dev.setup()
        dev.pub.subscribe_writeback.assert_not_called()

    def test_no_confirmation_from_echo_or_retry_after_lost_ack(self):
        for fault in ("lost_ack", "echo_only", "read_crc"):
            self.prepare("wb-led-fw-3.8", "WB-LED", "3.10.0", 256)
            self.wire.fault = fault
            self.assertEqual(self.send("rgb_strip", "1"), [(5, 9, 0xff00)])
            self.pub.pub_control.assert_not_called()
            self.pub.pub_error.assert_called_with(self.dev.device_id, "rgb_strip", "w")
