"""Offline Home/owner health checks. No serial device opens or net connections."""
import contextlib
import os
import pty
import select
import struct
import threading
import time
import unittest
import uuid

import dali_owner as own
import dali_runtime as runtime
from dali_home_peer import HomeLighting
from sa02m_dali_engine import DaliEngine


BOARD = own.Board("/dev/COM2", 7, 19200, "N", 1, "WB-DALI", 235123456,
                  "1.3.0", "dali3G", (("entry", 1, 7), ("hall", 3, 10)), 60)
DEFINITIONS = [
    {"light":"entry", "name":"Entry", "room_id":"r1", "default_on_percent":10},
    {"light":"hall", "name":"Hall", "room_id":"r2", "default_on_percent":90},
]
GATEWAY_HEALTH_REQUESTS = [(4,104,2),(4,270,2),(2,1020,3),(2,1010,3),(4,104,2)]


def as_words(x):
    return [x >> 16, x & 0xFFFF]


class WireModel:
    """Synthetic register bank; live/health reads go through the real owner logic."""
    def __init__(self):
        self.uptime = 42
        self.serial = BOARD.serial
        self.power = [1,1,1]
        self.thermal = [0,0,0]
        self.bank3_only = False
        self.reset_after_thermal_read = False
        self.health = []

    def words(self, fc, reg, n, *, deadline=None):
        if deadline is not None:
            self.health.append((fc,reg,n,deadline))
        if (fc,reg,n) == (4,104,2):
            return as_words(self.uptime)
        if reg in (1800,1802,1804) and fc == 3 and n == 2:
            return [0,0]
        if fc in (3,4) and reg in (200,250,270,290):
            if self.bank3_only and fc == 4:
                raise own.RegisterException(4,2)
            if reg == 270 and n == 2:
                return as_words(self.serial)
            text = {200:BOARD.model,250:BOARD.firmware,290:BOARD.signature}[reg]
            return [*text.encode(), *([0] * (n - len(text)))]
        if fc == 4 and 1050 <= reg < 1053:
            return [65534]*n
        raise AssertionError((fc,reg,n))

    def bits(self, reg, n, *, deadline=None):
        self.health.append((2,reg,n,deadline))
        if 1020 <= reg < 1023:
            return self.power[reg-1020:reg-1020+n]
        if not 1010 <= reg < 1013:
            raise AssertionError((reg,n))
        if self.reset_after_thermal_read:
            self.uptime = 0
        return self.thermal[reg-1010:reg-1010+n]


class InertOwner(own.BoardSession, runtime.SimSession):
    """Real BoardSession attestation, kept on an in-memory Gateway and fake lease."""
    def __init__(self):
        own.BoardSession.__init__(self, BOARD)
        runtime.SimSession.__init__(self, [(1,7),(3,10)])
        self.gw = self.wire = WireModel()
        self.fixture_lock = object()
    check = runtime.SimSession.check
    invalidate = runtime.SimSession.invalidate
    read_discrete = runtime.SimSession.read_discrete
    read_input = runtime.SimSession.read_input
    read_holding = runtime.SimSession.read_holding
    write_holding = runtime.SimSession.write_holding


class HomeFixture:
    def __init__(self):
        self.s = InertOwner()
        self.engine = DaliEngine(self.s,self.s)
        self.backend = own.VerifiedBackend(self.s,self.engine,BOARD.lights)
        self.mono = 100.0
        self.wall = 1000.0
        self.peer = HomeLighting(BOARD,self.backend,DEFINITIONS,clock=lambda:self.mono,
                                 wall=lambda:self.wall,live=lambda:self.s.active)

    def warm(self,*names):
        for name in names:
            self.peer.qualify(name)
        assert self.peer.arm(self.mono+30)

    def snap(self):
        return {r["name"]:r for r in self.peer({"op":"snapshot"})["zones"]}

    def send(self,row,value=20):
        return self.peer({"op":"set","id":row["id"],"instance":"brightness","value":value,
                          "command_id":str(uuid.uuid4()),"arm_token":row["arm_token"],
                          "expires_mono":self.mono+2})


class HomeHealthTests(unittest.TestCase):
    def assert_card(self,row,quality,control):
        self.assertEqual((row["quality"],row["can_control"]),(quality,control))
        self.assertIsNotNone(row["arm_token"]) if control else self.assertIsNone(row["arm_token"])

    def test_gateway_only_restart_has_no_stale_permission(self):
        # Same exact test fails RED against the source before the patch.
        h = HomeFixture()
        h.warm("entry","hall")
        before = h.snap()
        self.assert_card(before["Entry"],"live",True)
        self.assert_card(before["Hall"],"live",True)
        h.s.gw.uptime = 0  # WB alone restarted; SA owner and its local lease remain.
        saved_epoch, n = h.s.check(), h.s.count
        after = h.snap()
        self.assert_card(after["Entry"],"cached",False)
        self.assert_card(after["Hall"],"cached",False)
        self.assertEqual(h.s.count,n)
        self.assertEqual(h.s.check(),saved_epoch)
        self.assertEqual((after["Entry"]["level"],after["Entry"]["observed_at"]),(23,1000.0))
        self.assertEqual(h.send(before["Entry"]),{"status":"rejected"})
        h.s.gw.uptime = 42  # Does not auto-restore the old grant.
        self.assertFalse(h.peer.arm(h.mono+20))
        with self.assertRaises(own.Denied):
            h.peer.qualify("entry")
        self.assertEqual(h.s.count,n)
        self.assertIsNone(h.s._mark.inode)

    def test_bracketed_health_is_same_owner_read_only_and_not_a_new_level(self):
        h = HomeFixture()
        self.assert_card(h.snap()["Entry"],"unknown",False)
        self.assertEqual(h.s.gw.health,[])
        h.warm("entry","hall")
        n,lease = h.s.count,h.s.fixture_lock
        h.wall += 5
        raw = h.snap()
        self.assert_card(raw["Entry"],"live",True)
        self.assert_card(raw["Hall"],"live",True)
        self.assertEqual([x[:3] for x in h.s.gw.health],GATEWAY_HEALTH_REQUESTS)
        self.assertEqual(len({x[3] for x in h.s.gw.health}),1)
        self.assertEqual((raw["Entry"]["level"],raw["Entry"]["observed_at"]),(23,1000.0))
        self.assertEqual(h.s.count,n)
        self.assertIs(h.s.fixture_lock,lease)
        self.assertIsNone(h.s._mark.inode)
        self.assertEqual(h.send(raw["Entry"]),{"status":"observed","observed":51})
        self.assertEqual(h.s.count,n+2)

    def test_uptime_bracket_catches_reset_in_middle(self):
        h = HomeFixture()
        h.warm("entry","hall")
        h.s.gw.reset_after_thermal_read = True
        self.assert_card(h.snap()["Entry"],"cached",False)
        self.assertEqual([x[:3] for x in h.s.gw.health],GATEWAY_HEALTH_REQUESTS)
        self.assertEqual(h.s.count,2)

    def test_discontinuous_uptime_even_above_startup_floor_is_rejected(self):
        for uptime in (18, 123456):
            with self.subTest(uptime=uptime):
                h = HomeFixture()
                h.warm("entry")
                h.s.gw.uptime = uptime
                self.assert_card(h.snap()["Entry"],"cached",False)
                self.assertEqual([x[:3] for x in h.s.gw.health],[(4,104,2)])
                self.assertEqual(h.s.count,1)

    def test_wrong_serial_fences_even_with_plausible_uptime(self):
        h = HomeFixture()
        h.warm("entry")
        h.s.gw.serial += 1
        self.assert_card(h.snap()["Entry"],"cached",False)
        self.assertEqual([x[:3] for x in h.s.gw.health],[(4,104,2),(4,270,2)])
        self.assertEqual(h.s.count,1)
        self.assertTrue(h.s.active)

    def test_only_previously_coherent_register_bank_is_used(self):
        h = HomeFixture()
        h.s.gw.bank3_only = True
        h.warm("entry")
        self.assert_card(h.snap()["Entry"],"live",True)
        self.assertEqual(h.s.gw.health[1][:3],(3,270,2))
        one_read = next(iter(h.s.gw.health))
        self.assertEqual(one_read[0],4)  # uptime remains FC04.
        # If the admitted bank later changes, there is no opportunistic
        # retry using the other bank to stretch authority.
        words=h.s.gw.words
        def missing(fc,r,n,**kw):
            if (fc,r)==(3,270) and kw.get("deadline") is not None:
                raise own.RegisterException(fc,2)
            return words(fc,r,n,**kw)
        h.s.gw.words=missing
        self.assert_card(h.snap()["Entry"],"cached",False)
        self.assertEqual(h.s.count,1)

    def test_power_or_thermal_fault_revokes_only_observed_bus_until_new_epoch(self):
        for attr,value in (("power",0),("thermal",1)):
            with self.subTest(attr=attr):
                h=HomeFixture()
                h.warm("entry","hall")
                before = h.snap()
                getattr(h.s.gw,attr)[2]=value
                after = h.snap()
                self.assert_card(after["Entry"],"live",True)
                self.assert_card(after["Hall"],"cached",False)
                getattr(h.s.gw,attr)[2]=1 if attr=="power" else 0
                self.assert_card(h.snap()["Hall"],"cached",False)
                with self.assertRaises(own.Denied):
                    h.peer.qualify("hall")
                self.assertEqual(h.send(before["Hall"]),{"status":"rejected"})
                self.assertEqual(h.s.count,2)
                self.assertEqual(h.send(after["Entry"])["status"],"observed")

    def test_malformed_power_denies_whole_batch_until_new_lease(self):
        for power in ([1,1], [1,1,2], [1,1,65534], [1,1,"1"], [1,1,True]):
            with self.subTest(power=power):
                h=HomeFixture()
                h.warm("entry","hall")
                h.s.gw.power=power
                cards=h.snap()
                self.assertTrue(h.s._home_fenced)
                self.assert_card(cards["Entry"],"cached",False)
                self.assert_card(cards["Hall"],"cached",False)
                h.s.gw.power=[1,1,1]
                self.assertEqual(h.snap(),cards)
                self.assertEqual(h.s.count,2)

    def test_busy_owner_yields_no_read_or_grant_without_revoking_current_sample(self):
        h=HomeFixture()
        h.warm("entry")
        old=h.snap()["Entry"]["arm_token"]
        h.s.gw.health.clear()
        peer_backend=own.VerifiedBackend(h.s,h.engine,BOARD.lights)
        self.assertIs(peer_backend.work,h.backend.work)
        with peer_backend.work:
            self.assert_card(h.snap()["Entry"],"cached",False)
            self.assertEqual(h.s.gw.health,[])
        self.assertEqual(h.snap()["Entry"]["arm_token"],old)
        self.assertEqual(h.s.count,1)

    def test_stale_level_cannot_trigger_automatic_health_or_a_dali_query(self):
        h=HomeFixture()
        h.warm("entry")
        h.mono += 61
        self.assert_card(h.snap()["Entry"],"cached",False)
        self.assertEqual(h.s.gw.health,[])
        self.assertEqual(h.s.count,1)

    def test_wrap_gate_remains_after_a_confirmed_health_read(self):
        h=HomeFixture()
        h.s.pointers[0]=14
        h.warm("entry")
        card=h.snap()["Entry"]
        self.assert_card(card,"live",False)
        self.assertEqual(h.s.pointers[0],15)
        self.assertEqual(h.send(card),{"status":"rejected"})
        self.assertEqual(h.s.count,1)


@contextlib.contextmanager
def virtual_serial(s, *, missing=False, corrupt_register=None):
    """Real Wire/CRC on anonymous PTY; only replies from this test thread."""
    master,slave=pty.openpty()
    own.configure_uart(slave,BOARD)
    os.set_blocking(slave,False)
    stop=threading.Event()
    calls, faults=[],[]
    def emulate():
        data=b""
        try:
            while not stop.is_set():
                if not select.select([master],[],[],.028)[0]:
                    continue
                data += os.read(master,512)
                while len(data)>=8:
                    chunk,data=data[:8],data[8:]
                    if own.crc16ad(chunk[:-2])!=chunk:
                        raise AssertionError("request CRC")
                    unit,fc,reg,n=struct.unpack(">BBHH",chunk[:-2])
                    calls.append((fc,reg,n))
                    if unit!=BOARD.unit or (fc,reg,n) not in GATEWAY_HEALTH_REQUESTS:
                        raise AssertionError(f"unlisted operation: {unit,fc,reg,n}")
                    if missing:
                        continue
                    if fc==2:
                        bits = 7 if reg == 1020 else 0
                        payload=bytes((1,bits | 128 if reg == corrupt_register else bits))
                    else:
                        words={104:as_words(42),270:as_words(BOARD.serial)}[reg]
                        payload=bytes((2*n,))+struct.pack(f">{n}H",*words)
                    os.write(master,own.crc16ad(bytes((unit,fc))+payload))
        except BaseException as exc:
            faults.append(exc)
    thread=threading.Thread(target=emulate,daemon=True)
    thread.start()
    original=s.wire
    s.wire=own.Wire(slave,BOARD,s.check)
    try:
        yield calls
    finally:
        s.wire=original
        stop.set()
        thread.join(timeout=1)
        os.close(slave)
        os.close(master)
        if faults:
            raise faults[0]
        if thread.is_alive():
            raise AssertionError("PTY fixture was not stopped")


class RealWireSnapshotTests(unittest.TestCase):
    def test_real_pty_five_read_only_frames_single_snapshot(self):
        h=HomeFixture()
        h.warm("entry","hall")
        with virtual_serial(h.s) as calls:
            r=h.snap()
            self.assertTrue(r["Entry"]["can_control"] and r["Hall"]["can_control"])
            self.assertEqual(calls,GATEWAY_HEALTH_REQUESTS)
        self.assertEqual(h.s.count,2) # Both explicit baseline fixture qualifications only.

    def test_read_budget_fail_closed_no_retry_or_port_release_on_silence(self):
        h=HomeFixture()
        h.warm("entry","hall")
        epoch=h.s.check()
        with virtual_serial(h.s,missing=True) as calls:
            start=time.monotonic()
            first=h.snap()
            duration=time.monotonic()-start
            self.assertGreaterEqual(duration,.21)
            self.assertLess(duration,.49)
            self.assertEqual((first["Entry"]["quality"],first["Entry"]["can_control"]),("cached",False))
            self.assertEqual(h.s.check(),epoch)
            self.assertEqual(h.snap(),first)
            self.assertEqual(calls,[(4,104,2)])
        self.assertTrue(h.s._home_fenced)
        self.assertEqual(h.s.count,2)

    def test_bad_health_reserved_bits_fail_no_queue_or_retry(self):
        for reg, count in ((1020,3),(1010,4)):
            with self.subTest(reg=reg):
                h=HomeFixture()
                h.warm("entry","hall")
                with virtual_serial(h.s,corrupt_register=reg) as calls:
                    self.assertFalse(h.snap()["Entry"]["can_control"])
                    self.assertFalse(h.snap()["Hall"]["can_control"])
                    self.assertEqual(calls,GATEWAY_HEALTH_REQUESTS[:count])
                self.assertEqual(h.s.count,2)


if __name__=="__main__":
    unittest.main()
