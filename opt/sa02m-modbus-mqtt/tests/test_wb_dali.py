"""Run the shipped TemplatePoller, RTU codec and MQTT cache against a simulated UART."""
import json
import os
from pathlib import Path
import stat
import struct
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import Mock, patch

from test_template_poller import TEMPLATES_DIR, _poller
import bridge_mqtt
import bridge_serial
import bridge_wb_dali as dali


CFG = dict(port="/dev/COM1", address=146, baudrate=9600, stopbits=2, wb_serial=486846,
           wb_dali_gears=True, id="wb-dali-COM1-146")
BASE = "/devices/wb-dali-COM1-146/controls/"


class Admission(unittest.TestCase):
    def test_binding_is_strict(self):
        cfg = dict(CFG, type="template", template="wb-dali")
        self.assertTrue(dali.configured(cfg))
        for key, value in (("enabled", 0), ("template", "wb-dali3-diag"), ("port", "/dev/COM2"),
                           ("address", 146.1), ("baudrate", "9600"), ("stopbits", 1),
                           ("wb_serial", 486847), ("transport", "tcp"), ("wb_dali_gears", 1)):
            self.assertFalse(dali.configured(dict(cfg, **{key: value})))
        for field in ("port", "address", "baudrate", "stopbits", "wb_serial", "wb_dali_gears"):
            self.assertFalse(dali.configured({k: v for k, v in cfg.items() if k != field}))

    def test_conflict_is_rejected_before_registration(self):
        import bridge_bus, bridge_admission
        cfg = dict(CFG, type="template", template="wb-dali", fast_modbus=False)
        self.assertFalse(bridge_bus.dali_conflict([cfg], 0))
        for other in (dict(cfg, id="other"), dict(id="other", address=146),
                      dict(id="other", port="/dev/ttyS0", address="146"),
                      dict(id=cfg["id"], address=12),
                      dict(id="other", wb_serial=486846, port="/dev/COM2")):
            self.assertTrue(bridge_bus.dali_conflict([cfg, other], 0))
            self.assertNotIn(0, bridge_admission.prepare_devices([cfg,other],bridge_bus)[0])
        for bad in ({"host":"test"}, {"identity_error":"changed"}, {"parity":"E"}, {"databits":7}):
            self.assertTrue(bridge_bus.dali_conflict([dict(cfg, **bad)],0))

    def test_exact_code_round_trip(self):
        for code in range(255):
            self.assertEqual(dali.level_code(dali.level_percent(code)), code)
        for text, value in (("0", 0), ("0.1", 1), ("25", 64), ("50.0", 127), ("100", 254)):
            self.assertEqual(dali.level_code(text), value)
        for invalid in ("NaN", "-1", "100.1", "1.00", ".1", " 1", "1e2", "０", True):
            with self.assertRaises(ValueError):
                dali.level_code(invalid)
        for invalid in (255, -1, 1.0, False):
            with self.assertRaises(ValueError):
                dali.level_percent(invalid)

    def test_boot_single_ttl_permissions_and_com_mapping(self):
        boot_id = "01234567-89ab-cdef-0123-456789abcdef"
        permit = dict(boot_id=boot_id, serial=486846, port="/dev/COM1", wb_disconnected=True,
                      da3_single=False, expires=1300)
        uart = SimpleNamespace(st_mode=stat.S_IFCHR, st_rdev=os.makedev(4, 64))
        attrs = SimpleNamespace(st_uid=0, st_mode=stat.S_IFREG | 0o600, st_size=180, st_nlink=1,
                                st_ino=123, st_mtime_ns=1)
        fs = SimpleNamespace(**{k: getattr(os, k) for k in (
            "open", "fdopen", "makedev", "O_RDONLY", "O_NOFOLLOW", "O_NONBLOCK", "O_CLOEXEC")})
        fs.stat = lambda _: uart
        fs.fstat = lambda _: attrs
        fs.path = SimpleNamespace(realpath=lambda _: "/dev/ttyS0")
        with tempfile.TemporaryDirectory() as tmp, patch.object(dali, "os", fs), \
                patch.object(dali, "MARK", Path(tmp) / "permit"), \
                patch.object(dali, "BOOT_ID", Path(tmp) / "boot"), \
                patch.object(dali, "time", SimpleNamespace(time=lambda: 1000)):
            dali.BOOT_ID.write_text(boot_id + "\n")
            self.assertFalse(dali.armed())
            dali.MARK.write_text(json.dumps(permit))
            self.assertTrue(dali.armed())
            self.assertFalse(dali.armed(True))
            permit["da3_single"] = True
            for field, value in (("expires", 1000), ("expires", 44201), ("wb_disconnected", 1),
                                 ("serial", 486846.0), ("boot_id", "a" * 36), ("port", "/dev/COM2"),
                                 ("da3_single", 1), ("extra", True)):
                dali.MARK.write_text(json.dumps(dict(permit, **{field: value})))
                self.assertFalse(dali.armed(True))
            dali.MARK.write_text('{"serial":486846,' + json.dumps(permit)[1:])
            self.assertFalse(dali.armed())
            dali.MARK.write_text(json.dumps(permit))
            self.assertTrue(dali.armed(True))
            for field, value in (("st_uid", 33), ("st_nlink", 2), ("st_mode", stat.S_IFREG | 0o640)):
                with patch.object(attrs, field, value):
                    self.assertFalse(dali.armed(True))
            uart.st_rdev = os.makedev(4, 65)
            self.assertFalse(dali.armed(True))


class Wire:
    """One gateway, two single-frame slots. Time includes bytes at 9600 8N2."""

    def __init__(self):
        self.now = 1000
        self.controls = {0: 10, 1: 13, 126: 12}
        self.random = {0: [180, 151, 137], 1: [208, 126, 52]}
        self.reply = b""
        self.words = {(4, 270): 7, (4, 271): 28094, (3, 128): 146,
                      (3, 110): 96, (3, 112): 2, (2, 1000): 1, (2, 1020): 1,
                      (2, 1002): 1, (2, 1022): 1, (3, 1432): 14, (3, 3432): 3}
        for base, text in ((200, "WB-DALI"), (250, "1.3.0"), (290, "dali3G15")):
            self.words.update({(3, base+i): ord(c) for i, c in enumerate(text)})
        self.frames = []
        self.commands = []
        self.reads = []
        self.fault = ""
        self.after = lambda _: None

    def monotonic(self):
        return self.now

    def time(self):
        return self.now + 1800000000

    def sleep(self, delta):
        self.now += delta

    @property
    def in_waiting(self):
        return len(self.reply)

    def reset_input_buffer(self):
        self.reply = b""

    def read(self, count):
        chunk, self.reply = self.reply[:count], self.reply[count:]
        return chunk

    def flush(self):
        pass

    def write(self, request):
        assert request[-2:] == struct.pack("<H", bridge_serial.crc16(request[:-2]))
        unit, fc, reg, count = struct.unpack(">BBHH", request[:6])
        assert unit == 146
        if fc == 16:
            length, frame, priority = struct.unpack(">BHH", request[6:-2])
            assert (count, length, priority) == (2, 4, 0x2000)
            assert reg in (1800, 1804)
            self.frames.append((reg, frame))
            self.slot(reg, frame)
            self.after(frame)
            data = request[:6]
            if self.fault == "wrong_echo" and not (frame & 0x100):
                data = data[:5] + b"\x03"
        else:
            assert fc in (2, 3, 4)
            self.reads.append((fc, reg, count))
            self.words[4, 105] = int(self.now)
            values = [self.words.get((fc, reg+i), 0) for i in range(count)]
            if fc == 2:
                payload = sum(v << i for i, v in enumerate(values)).to_bytes((count+7)//8, "little")
            else:
                payload = struct.pack(f">{count}H", *values)
            data = bytes([146, fc, len(payload)]) + payload
        self.reply = data + struct.pack("<H", bridge_serial.crc16(data))
        self.now += (len(request) + len(self.reply)) * 11 / 9600
        return len(request)

    def slot(self, reg, frame):
        addr, op = divmod(frame, 256)
        assert addr in ((0, 1, 2, 3) if reg == 1800 else (252, 253, 255))
        key = addr // 2
        if not addr & 1:
            assert op < 255
            self.commands.append((reg, frame))
            if self.fault != "echo_only":
                self.controls[key] = op
            reply = None
            if self.fault == "lost_ack":
                raise TimeoutError("lost FC16 acknowledgement")
            if self.fault == "fade_once":
                self.fault = "fading"
        elif frame == 0xFF96:
            reply = 255 if self.fault != "no_single" else None
        elif op in (194, 195, 196):
            reply = self.random[key][op - 194]
        else:
            status = 64 if key == 126 else 0
            if self.fault == "lamp":
                status |= 2
            if self.fault == "fade":
                status |= 16
            if self.fault == "fading":
                status |= 16
                if op == 144:
                    self.fault = ""
            reply = {145: 255, 144: status, 160: self.controls[key], 162: 1, 161: 254}[op]
        if self.fault == "frozen" and op == 160:
            return
        words = [0] * 6 if reply is None else [reply, 0, 8, 1, 0, 0]
        if self.fault == "collision":
            words[3] = 2
        base = 1600 if reg == 1800 else 3600
        self.words.update({(4, base+i): n for i, n in enumerate(words)})


class Integration(unittest.TestCase):
    def stub(self, obj, name, value):
        p = patch.object(obj, name, value, create=True)
        p.start()
        self.addCleanup(p.stop)

    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.wire = Wire()
        self.stub(bridge_mqtt, "LIVE_CACHE_DIR", Path(directory.name))
        self.cache = Path(directory.name) / (CFG["id"] + ".json")
        for field in ("_controls", "_units", "_errors", "_online", "_observed_at"):
            self.stub(bridge_mqtt.DeviceLiveCache, field, {})
        self.stub(bridge_mqtt.mqtt, "Client", Mock())
        self.stub(bridge_serial.serial, "STOPBITS_TWO", 2)
        self.stub(bridge_serial, "time", self.wire)
        self.stub(dali, "time", self.wire)
        self.permit = (self.wire.time() + 3600, 1)
        self.stub(dali, "_permission", lambda single: self.permit)
        self.port = bridge_serial.ModbusSerial("simulated", 9600, stopbits=2, inter_frame_delay_s=0.008)
        self.port._ensure_open = lambda: self.wire
        self.pub = bridge_mqtt.MQTTPublisher({})
        self.dev, _ = _poller("wb-dali", TEMPLATES_DIR, self.pub, **CFG)
        self.assertFalse(self.dev._load_error)
        self.dev.get_port = lambda: self.port
        self.dev._monotonic = self.wire.monotonic
        self.jobs = []
        self.stub(bridge_serial.WritebackWorker, "for_port",
                  lambda port: SimpleNamespace(submit=lambda key, job: self.jobs.append((port, key, job))))
        self.dev.setup()
        self.assertFalse(self.wire.frames)

    def poll(self):
        self.wire.sleep(6)
        self.dev.poll_io()

    def queue(self, name, value, retain=False, dup=False):
        msg = SimpleNamespace(payload=value.encode(), retain=retain, dup=dup)
        self.pub._subscriptions[BASE + name + "/on"](None, None, msg)

    def send(self, name, value):
        self.queue(name, value)
        port, key, job = self.jobs.pop()
        self.assertEqual((port, key), ("/dev/COM1:9600", (CFG["id"], name)))
        job()

    def snapshot(self):
        return json.loads(self.cache.read_text())

    def test_pinned_opt_in_and_topics(self):
        for cfg in (dict(wb_dali_gears=False), dict(wb_serial=1), dict(port="/dev/COM2"),
                    dict(stopbits=1), dict(address=147), dict(wb_dali_gears=1)):
            dev, pub = _poller("wb-dali", TEMPLATES_DIR, **dict(CFG, **cfg))
            dev.setup()
            self.assertFalse(dev._gears)
            pub.subscribe_writeback.assert_not_called()
        self.assertEqual(set(self.pub._subscriptions),
                         {BASE + gear + "_" + k + "/on" for gear in dali.GEARS for k in ("power", "level")})
        self.assertEqual(self.pub._ctrl_meta[CFG["id"], "dali_da1_0_level"]["step"], "0.1")
        self.assertEqual(self.pub._ctrl_meta[CFG["id"], "dali_da3_u_code"]["readonly"], "1")

    def test_periodic_complete_observations_no_dapc_no_scan(self):
        for gear, code in zip(dali.GEARS, (10, 13, 12)):
            self.poll()
            state = self.snapshot()
            self.assertTrue(state["ok"])
            self.assertEqual(state["controls"][gear + "_code"], str(code))
            self.assertEqual(state["controls"][gear + "_level"], dali.level_percent(code))
            self.assertEqual(state["controls"][gear + "_power"], "1")
            self.assertAlmostEqual(float(state["controls"][gear + "_observed_at"]), self.wire.time(), 3)
            self.assertNotIn(gear + "_power", state["errors"])
        self.assertEqual(len(self.wire.frames), 20)
        self.assertEqual([n for reg, n in self.wire.frames if reg == 1804],
                         [0xFF96, 0xFD90, 0xFF96, 0xFDA0])
        self.assertFalse(self.wire.commands)
        self.wire.controls[0] = 0
        self.poll()
        self.assertEqual(self.snapshot()["controls"]["dali_da1_0_power"], "0")

    def test_exact_power_restore_and_cache_precedes_first_mqtt_event(self):
        self.poll()
        self.queue("dali_da1_0_power", "0")
        self.assertFalse(self.wire.commands)
        observed = []
        def publish(topic, value, **kwargs):
            if topic == BASE + "dali_da1_0_power":
                observed.append(self.snapshot()["controls"])
        self.pub.pub = publish
        self.jobs.pop()[2]()
        self.send("dali_da1_0_power", "1")
        self.send("dali_da1_0_power", "1")
        self.send("dali_da1_0_level", "45.3")
        self.assertEqual(self.wire.commands, [(1800, 0), (1800, 10), (1800, 115)])
        self.assertEqual([row["dali_da1_0_code"] for row in observed], ["0", "10", "10", "115"])
        self.assertEqual([row["dali_da1_0_level"] for row in observed], ["0", "3.9", "3.9", "45.3"])
        self.assertEqual(self.wire.controls[1], 13)

    def test_addressed_neighbor_and_isolated_gear(self):
        self.poll()
        self.poll()
        self.wire.controls[126] = 0
        self.poll()
        self.send("dali_da1_1_level", "50")
        self.send("dali_da3_u_power", "1")
        self.wire.fault = "fade_once"
        self.send("dali_da3_u_level", "78.7")
        self.assertEqual(self.wire.commands, [(1800, 0x027F), (1804, 0xFC01), (1804, 0xFCC8)])
        self.assertEqual(self.snapshot()["controls"]["dali_da3_u_code"], "200")
        self.assertFalse(self.snapshot()["errors"].get("dali_da3_u_level"))

    def test_reject_retained_duplicates_old_or_unobserved(self):
        self.send("dali_da1_0_level", "50")
        self.poll()
        self.queue("dali_da1_0_power", "0", retain=True)
        self.queue("dali_da1_0_level", "100", dup=True)
        self.assertFalse(self.jobs)
        self.queue("dali_da1_0_power", "0")
        self.wire.sleep(16)
        self.jobs.pop()[2]()
        self.assertFalse(self.wire.commands)

    def test_no_unarmed_write_or_query(self):
        self.stub(dali, "_permission", Mock(side_effect=ValueError("not armed")))
        self.poll()
        self.send("dali_da1_0_level", "10")
        self.assertFalse(self.wire.frames)

    def test_single_and_permit_revocation(self):
        def addressed_only(single):
            if single:
                raise ValueError("DA3 not isolated")
            return self.permit
        self.stub(dali, "_permission", addressed_only)
        for _ in dali.GEARS:
            self.poll()
        self.assertEqual(set(self.dev._gears.confirmed), set(dali.GEARS[:2]))
        self.assertEqual({reg for reg, _ in self.wire.frames}, {1800})
        self.stub(dali, "_permission", Mock(side_effect=ValueError("revoked")))
        self.poll()
        self.assertFalse(self.dev._gears.confirmed)
        for gear in dali.GEARS:
            self.assertEqual(self.snapshot()["errors"][gear + "_code"], "r")

    def test_displaced_slot_rejected_before_next_frame(self):
        self.poll()
        count = len(self.wire.frames)
        reply = dali._Session.reply
        samples = 0
        def replace(session):
            nonlocal samples
            result = reply(session)
            if session.frames == 1:
                samples += 1
                if samples == 2:
                    self.wire.words[4, 1600] = 10
            return result
        with patch.object(dali._Session, "reply", replace):
            self.send("dali_da1_0_power", "0")
        self.assertEqual(len(self.wire.frames), count + 1)
        self.assertFalse(self.wire.commands)

    def test_changed_permit_during_set(self):
        self.poll()
        self.wire.after = lambda _: setattr(self, "permit", (self.permit[0], 2))
        self.send("dali_da1_0_level", "10")
        self.assertFalse(self.wire.commands)

    def test_abort_on_faults_without_command(self):
        for fault in ("lamp", "fade", "frozen", "collision"):
            with self.subTest(fault=fault):
                self.dev._gears.index = 0
                self.poll()
                self.wire.fault = fault
                self.send("dali_da1_0_level", "25")
                self.assertFalse(self.wire.commands)
                self.assertEqual(self.snapshot()["errors"]["dali_da1_0_level"], "w")
                self.wire.fault = ""
        self.dev._gears.index = 2
        self.poll()
        self.wire.fault = "no_single"
        self.send("dali_da3_u_level", "70")
        self.assertFalse(self.wire.commands)

    def test_guard_between_query_and_dapc(self):
        for key, changed in (((2, 1000), 0), ((2, 1010), 1), ((2, 1020), 0), ((4, 271), 99),
                             ((3, 1432), 0), ((3, 1401), 0x2000), ((3, 1800), 1)):
            with self.subTest(key=key):
                self.dev._gears.index = 0
                self.poll()
                before = self.wire.words.get(key, 0)
                self.wire.after = lambda frame: self.wire.words.update({key: changed}) if frame == 0x01A0 else None
                self.send("dali_da1_0_power", "0")
                self.assertFalse(self.wire.commands)
                self.assertEqual(self.snapshot()["errors"]["dali_da1_0_power"], "w")
                self.wire.words[key] = before
                self.wire.after = lambda _: None

    def test_random_identity_and_reserve(self):
        self.poll()
        self.wire.random[0][1] += 1
        self.send("dali_da1_0_level", "100")
        self.assertFalse(self.wire.commands)
        self.wire.random[0][1] -= 1
        self.permit = (self.wire.time() + 19, 1)
        self.dev._gears.index = 0
        self.poll()
        self.send("dali_da1_0_level", "100")
        self.assertFalse(self.wire.commands)

    def test_failure_never_retries_or_confirms_attempt(self):
        for fault in ("lost_ack", "wrong_echo", "echo_only"):
            with self.subTest(fault=fault):
                self.dev._gears.index = 0
                self.wire.controls[0] = 10
                self.poll()
                before = self.snapshot()["controls"]["dali_da1_0_observed_at"]
                self.wire.fault = fault
                self.wire.commands.clear()
                self.send("dali_da1_0_level", "100")
                self.assertEqual(self.wire.commands, [(1800, 254)])
                state = self.snapshot()
                self.assertEqual(state["errors"]["dali_da1_0_level"], "w")
                self.assertEqual(state["controls"]["dali_da1_0_observed_at"], before)
                self.assertEqual(state["controls"]["dali_da1_0_code"], "10")
                self.wire.fault = ""

    def test_poll_cannot_interleave_with_command(self):
        self.poll()
        def during(_):
            count = len(self.wire.reads)
            self.dev.poll_io()
            self.assertEqual(count, len(self.wire.reads))
        self.wire.after = during
        self.send("dali_da1_0_power", "0")
        self.assertEqual(self.wire.commands, [(1800, 0)])


if __name__ == "__main__":
    unittest.main()
