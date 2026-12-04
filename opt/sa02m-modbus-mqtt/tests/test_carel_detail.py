"""Supervisory profile of two CRST AHUs, including a gateway carrying RTU frames."""
import socketserver
import sys
import threading
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import test_carel_poller as rtu
import bridge_bus
import bridge_carel
import bridge_rtu_tcp
import mqtt_bus_scan
from bridge_serial import crc16
from mbap_fake import Bank
from sa02m_carel import carel_ahu as ca
from test_carel_tcp import FC17_CRST, FC17_UARIA, _TcpCase


class DetailOverMbap(_TcpCase):
    def test_inaccessible_registers_have_bad_quality_other_data_survive(self):
        p = self.poller("crst", rtu.crst_bank(), ahu_detail=True)
        self.bank.reject.update({(4, 301, 17): 2, (4, 316, 1): 2,
                                 (4, 36, 1): 2, (2, 1, 2): 2})
        self.bank.regs["i", 311] = 0x0200
        p.poll_io()
        values, errors = rtu._published(self.pub), rtu._errors(self.pub)
        self.assertEqual((values["di_word_311"], values["supply_temp"]), ("512", "26.5"))
        for name in ("alarm_word_316", "alarm_count", "alarm", "alarm_text", "supply_fan_pct",
                     "damper_cmd", "supply_fan_cmd"):
            self.assertNotIn(name, values)
            self.assertEqual(errors[name], "r")
        self.assertEqual(errors["alarm_word_301"], "")
        self.assertEqual(values["alarm_word_301"], "0")

    def test_partial_alarm_map_keeps_the_summary_uncertain(self):
        p = self.poller("crst", rtu.crst_bank(), ahu_detail=True)
        self.bank.reject.update({(4, 301, 17): 2, (4, 316, 1): 2})
        self.bank.regs["i", 303] = 1
        p.poll_io()
        values = rtu._published(self.pub)
        self.assertEqual(values["alarm"], "1")
        self.assertEqual(values["alarm_word_303"], "1")
        self.assertNotIn("alarm_text", values)
        self.assertEqual(rtu._errors(self.pub)["alarm_text"], "r")

    def test_conflicting_application_cannot_receive_a_crst_write(self):
        p = self.poller("crst", rtu.crst_bank(), ahu_detail=True, fc17=FC17_UARIA)
        p.setup()
        p.poll_io()
        self.assertNotIn("supply_temp", rtu._published(self.pub))
        for identity in (FC17_UARIA, b"another application", b""):
            self.bank.fc17 = identity
            p._writeback("fan_supply", "50")
            self.assertEqual(self.srv.writes(), [])
            self.assertEqual(rtu._errors(self.pub)["fan_supply"], "w")
        self.bank.fc17 = FC17_CRST
        p.poll_io()
        p._writeback("fan_supply", "50")
        self.assertEqual(self.srv.writes(), [("reg", ca.HR_FAN_SUPPLY, 500)])

    def test_profile_is_opt_in_on_crst_only(self):
        for p, pub in (rtu._poller("crst", rtu.crst_bank())[:2],
                       rtu._poller("uaria", rtu.uaria_bank(), ahu_detail=True)[:2]):
            p.setup()
            p.poll_io()
            self.assertNotIn("di_word_311", rtu._published(pub))
            self.assertNotIn("damper_cmd", rtu._published(pub))

    def test_detail_catalog_includes_only_readonly_additions(self):
        p, pub, _ser = rtu._poller("crst", rtu.crst_bank(), ahu_detail=True)
        p.setup()
        p.poll_io()
        readonly = {c.args[1] for c in pub.pub_control_meta.call_args_list
                    if c.args[2:] == ("readonly", "1")}
        detail = {f"alarm_word_{r}" for r in ca.IR_ALARM_PACKS}
        detail.update(f"di_word_{r}" for r in ca.IR_DISTAT_PACKS)
        detail.update({"damper_cmd", "supply_fan_cmd", "supply_fan_pct", "keyboard_on",
                       "system_on", "active_setpoint"})
        self.assertLessEqual(detail, readonly)
        self.assertLessEqual(detail, rtu._published(pub).keys())
        writes = {c.args[1] for c in pub.subscribe_writeback.call_args_list}
        self.assertTrue(detail.isdisjoint(writes))


class RawRtuPeer(socketserver.StreamRequestHandler):
    def handle(self):
        while True:
            head = self.rfile.read(2)
            if len(head) != 2:
                return
            addr, fc = head
            frame = head + self.rfile.read(2 if fc == 17 else 6)
            if crc16(frame[:-2]) != int.from_bytes(frame[-2:], "little"):
                self.server.bad_crc.append(frame)
                return
            payload = frame[1:-2]
            self.server.received.append((addr, payload))
            reply = bytes([addr]) + self.server.banks[addr].reply_pdu(payload)
            self.wfile.write(reply + crc16(reply).to_bytes(2, "little"))


class DetailOverRtuTcp(unittest.TestCase):
    def test_both_units_share_socket_and_keep_independent_telemetry_and_writes(self):
        with socketserver.TCPServer(("127.0.0.1", 0), RawRtuPeer) as server:
            server.received, server.bad_crc = [], []
            server.banks = {i: Bank(*rtu.crst_bank(), fc17=FC17_CRST) for i in (1, 2)}
            server.banks[1].regs["i", 36] = 76
            server.banks[2].regs["i", 36] = 38
            server.banks[2].regs["i", 303] = 1
            server.banks[1].discretes.update({1: 1, 2: 0})
            thread = threading.Thread(target=server.serve_forever, daemon=True)
            thread.start()
            client = bridge_rtu_tcp.RtuTcpClient(*server.server_address, timeout=0.5, refuse_self=False)
            host = "192.168.1.50"
            devices = [dict(id=f"carel-p{i}", type="carel", transport="rtu_tcp", host=host,
                            tcp_port=4001, address=i, family="crst", ahu_detail=True)
                       for i in (1, 2)]
            try:
                server.banks[2].fc17 = FC17_UARIA
                scan = mqtt_bus_scan._scan_gateway(*server.server_address, 2, phase="standard",
                                                   read_floor=0.05)
                self.assertTrue(scan["ok"], scan)
                self.assertEqual([(row["addr"], row["type"], row.get("family"))
                                  for row in scan["devices"]],
                                 [(1, "carel", "crst"), (2, "carel", "uaria")])
                server.banks[2].fc17 = FC17_CRST
                self.assertEqual(bridge_bus.validate_devices(devices), [])
                with mock.patch.dict(bridge_rtu_tcp._pool, {(host, 4001): client}):
                    pollers = [bridge_carel.CarelPoller(row, mock.Mock()) for row in devices]
                    for p in pollers:
                        p.setup()
                        p.poll_io()
                        self.assertEqual(p._version, (2, 3, 0, 46))
                    a, b = [rtu._published(p.pub) for p in pollers]
                    self.assertEqual((a["supply_fan_pct"], b["supply_fan_pct"]), ("76", "38"))
                    self.assertEqual((a["alarm_word_303"], b["alarm_word_303"]), ("0", "1"))
                    self.assertEqual((a["damper_cmd"], a["supply_fan_cmd"]), ("1", "0"))
                    self.assertEqual((a["active_setpoint"], b["system_on"]), ("27.2", "1"))
                    self.assertIn("E32", b["alarm_text"])
                    self.assertEqual(server.bad_crc, [])
                    self.assertFalse(any(p[0] in (5, 6, 16) for _, p in server.received))
                    pollers[0]._writeback("unit_on", "1")
                    pollers[1]._writeback("setpoint", "23.5")
                    writes = [(addr, p.hex()) for addr, p in server.received if p[0] in (5, 6, 16)]
                    self.assertEqual(writes, [(1, "050082ff00"), (1, "050041ff00"),
                                              (2, "06003300eb")])
            finally:
                client.close()
                server.shutdown()
                thread.join(2)
