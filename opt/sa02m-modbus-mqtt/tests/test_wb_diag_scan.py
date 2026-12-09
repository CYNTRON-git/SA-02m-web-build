"""Replay CRC-verified WB COM1 / PI COM5 reads; no network or UART access."""
import json
from pathlib import Path
import struct
import sys
import unittest
from unittest import mock

DIR = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(DIR))
import mqtt_bus_scan as scan
from bridge_template_channels import parse_channels

CAPTURE = json.loads((Path(__file__).parent / "fixtures/wb-bench-readonly.json").read_text())
WB = {38: ("WB-MR6C", "wb-mr6c-diag", 4265597582),
      146: ("WB-DALI3", "wb-dali3-diag", 486846),
      169: ("WB-LED", "wb-led-diag", 434218)}


def frame(payload):
    return payload + struct.pack("<H", scan.crc16(payload))


class Wire:
    def __init__(self, peers=()):
        self.responses = {bytes.fromhex(k): bytes.fromhex(v) for k, v in CAPTURE.items()}
        self.peers = iter(peers)
        self.writes = []
        self.buf = b""

    def reset_input_buffer(self):
        self.buf = b""

    def write(self, req):
        assert scan.valid_crc(req), req
        self.writes.append(req)
        addr, fc = req[:2]
        if addr == 253:
            assert fc in (0x46, 0x60) and req[2] in (1, 2), req
            addr, sn = next(self.peers, (0, 0))
            self.buf = (frame(bytes([253, fc, 3]) + struct.pack(">IB", sn, addr))
                        if addr else frame(bytes([253, fc, 4])))
        else:
            assert fc in (3, 4), req
            self.buf = self.responses.get(req, frame(bytes([addr, fc | 0x80, 2])))

    def read(self, n):
        value, self.buf = self.buf[:n], self.buf[n:]
        return value

    def close(self):
        pass


class BenchReplay(unittest.TestCase):
    def gateway(self, wire, lo, hi, phase, **opt):
        with mock.patch.object(scan, "RtuTcpLink", return_value=wire):
            result = scan._scan_gateway("192.0.2.1", 14005, hi, addr_from=lo, phase=phase, **opt)
        self.assertTrue(result["ok"], result)
        return result

    def check_row(self, row, fast):
        label, stem, serial = WB[row["addr"]]
        self.assertEqual((row["type"], row["type_name"], row["template"]), ("template", label, stem))
        self.assertEqual(row["register_serial"], serial)
        self.assertEqual(row.get("fast_serial"), serial if fast else None)

    def test_fast_capture_both_profiles(self):
        for profile in ("modern", "legacy"):
            with self.subTest(profile=profile):
                w = Wire((a, t[-1]) for a,t in WB.items())
                result = self.gateway(w, 1, 247, "fast", fast_profile=profile)
                self.assertEqual(result["fast_scan"]["status"], "complete")
                self.assertEqual([r["addr"] for r in result["devices"]], list(WB))
                for row in result["devices"]:
                    self.check_row(row, True)

    def test_standard_multislot_even_without_reg_zero(self):
        for a in WB:
            with self.subTest(addr=a):
                result = self.gateway(Wire(), a-1, a, "standard")
                self.assertEqual(len(result["devices"]), 1)
                self.check_row(result["devices"][0], False)

    def test_conflict_and_bad_identity_never_select_a_template(self):
        for fault in ("wrong_fast", "bad_model_crc", "reserved", "noncanonical"):
            with self.subTest(fault=fault):
                w = Wire([(146, 486846 + (fault == "wrong_fast"))])
                if fault == "bad_model_crc":
                    key = scan.make_pdu(146, 3, 200, 20)
                    w.responses[key] = w.responses[key][:-2] + b"\0\0"
                if fault == "reserved":
                    w.responses[scan.make_pdu(146, 4, 270, 2)] = frame(bytes.fromhex("920404ffffffff"))
                if fault == "noncanonical":
                    key = scan.make_pdu(146, 3, 290, 12)
                    raw = bytearray(w.responses[key][:-2])
                    raw[3] = 1
                    w.responses[key] = frame(raw)
                row, = self.gateway(w, 1, 247, "fast")["devices"]
                self.assertEqual(row["type"], "unknown")
                self.assertIn("identity_error", row)
                self.assertNotIn("template", row)
                self.assertNotIn("register_serial", row)

    def test_other_dali3_generation_still_requires_model_and_registration(self):
        def regs(value, n): return list(map(ord, value)) + [0]*(n-len(value))
        words = regs("dali3G",12)
        with mock.patch.object(scan, "read_holding", return_value=regs("WB-DALI",20)), mock.patch.object(scan, "read_input", return_value=[7, 0x6dbe]):
            row=scan._wb_row(None,146,9600,2,486846,words)
            self.assertEqual((row["signature"],row["register_serial"],row["template"]),("dali3G",486846,"wb-dali3-diag"))
            self.assertIn("identity_error",scan._wb_row(None,146,9600,2,486847,words))

    def test_confirm_native_mr_serial_with_two_banks_only(self):
        for fields, fast, expected in (
                (([0x0e0a,0xc35a],[0xc35a,0x0e0a]),None,235586394),
                (([0xc35a,0x0e0a],[0xc35a,0x0e0a]),235586394,235586394),
                (([0x1234,0x1234],[0x1234,0x1234]),None,0x12341234),
                (([1,2],[4,5]),None,"error"), (([0,0],[0,0]),None,"error"),
                (([65535,65535],[65535,65535]),None,"error"),
                (([1,2],[2,1]),66,"error"), ((None,[1,2]),None,None)):
            row=dict(addr=11,type="mr02m",module_type=11)
            with self.subTest(fields=fields, fast=fast), mock.patch.object(scan,"read_holding",return_value=fields[0]), mock.patch.object(scan,"read_input",return_value=fields[1]):
                scan._confirm_mr_serial(row,None,"6DO5DI2AO",fast)
                self.assertEqual(row.get("register_serial"), expected if isinstance(expected,int) else None)
                self.assertEqual("identity_error" in row,expected=="error")
        for sig, flagged in (("x6DO5DI2AO", False), ("",False), ("6AI2AO",True)):
            row=dict(addr=11,type="mr02m",module_type=11)
            with mock.patch.object(scan,"read_holding") as r:
                scan._confirm_mr_serial(row,None,sig,None); r.assert_not_called()
            self.assertEqual("identity_error" in row,flagged)
            self.assertNotIn("register_serial",row)

    def test_templates_are_all_readonly(self):
        for _, name, _ in WB.values():
            dev = json.loads((DIR / "templates" / ("config-"+name+".json")).read_text())["device"]
            self.assertFalse(dev.get("setup"))
            channels = parse_channels(dev, lambda *e: self.fail(str(e)))
            self.assertTrue(all(not ch.writable and ch.readonly for ch in channels))
            self.assertEqual(len(channels), 16 if name=="wb-dali3-diag" else 8)

    def _poll_device(self, addr):
        from test_template_poller import _poller, FakeSerial, bridge
        regs, bits = {}, {}
        for k, v in CAPTURE.items():
            req, resp = bytes.fromhex(k), bytes.fromhex(v)
            self.assertTrue(scan.valid_crc(req) and scan.valid_crc(resp))
            if req[0] != addr:
                continue
            reg, n = struct.unpack(">HH", req[2:6])
            if req[1] == 4:
                regs.update({reg+i: w for i,w in enumerate(struct.unpack(">"+"H"*n, resp[3:-2]))})
            if req[1] == 2:
                bits.update({reg+i: (resp[3+i//8] >> (i%8)) & 1 for i in range(n)})

        class CapturedBus(FakeSerial):
            def read_input_registers(self, slave, start, n):
                assert slave == addr
                return [regs[start+i] for i in range(n)]

            def read_discrete_inputs(self, slave, start, n):
                assert slave == addr
                return [bits[start+i] for i in range(n)]

            def read_holding_registers(self, *args):
                raise AssertionError("unexpected holding read")

            def read_coils(self, *args):
                raise AssertionError("unexpected coil read")

        p, pub = _poller(WB[addr][1], DIR / "templates", address=addr)
        self.assertFalse(p._load_error)
        bus = CapturedBus()
        with mock.patch.object(p, "get_port", return_value=bus), mock.patch.object(bridge.DeviceLiveCache, "flush_file"):
            p.poll_io()
        self.assertFalse(bus.writes)
        return {c.args[1]: c.args[2] for c in pub.pub_control.call_args_list}

    def test_dali_real_poller_republishes_captured_readbacks(self):
        obs = self._poll_device(146)
        self.assertEqual(len(obs), 16)
        self.assertEqual(obs["serial"], "486846")
        for i,t in enumerate(("30.8", "29.9", "30.2"),1):
            self.assertEqual(obs[f"bus_{i}_temperature"],t)
            for key in ("state","overheat","powered","power_supply_status"):
                self.assertEqual(obs[f"bus_{i}_{key}"], "0")

    def test_mr6c_and_led_real_poller_republishes_captured_readbacks(self):
        for addr, count in ((38, 6), (169, 4)):
            with self.subTest(addr=addr):
                obs = self._poll_device(addr)
                self.assertEqual(len(obs), 8)
                self.assertEqual(obs["serial"], str(WB[addr][-1]))
                for i in range(1, count+1):
                    self.assertEqual(obs[f"input_{i}"], "0")
                if addr == 38:
                    self.assertEqual(obs["input_1_counter"], "0")
                else:
                    self.assertEqual(obs["board_temperature"], "29")
                    self.assertEqual(obs["allowed_power"], "100")
                    self.assertEqual(obs["overcurrent"], "0")
