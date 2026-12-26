"""Synthetic-only tests for the entrypoint and Linux transport on the bc1d3810 coordinator.
No IP connection, UART, external MQTT or systemd. The optional Mosquitto fixture
must be a local, TLS-capable 2.x binary (so hashed passwords are supported).
"""
import base64
import contextlib
import collections
import dataclasses
import hashlib
import json
import multiprocessing
import os
from pathlib import Path
import pty
import queue
import secrets
import select
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

BASE = Path(__file__).resolve().parents[1]
for entry in (BASE / "opt/sa02m-dali", BASE.parent / "engine", BASE.parent / "mqtt"):
    if entry.exists(): sys.path.insert(0,str(entry))
import dali_owner as d
import dali_runtime as runtime
from dali_broker import checked_hashes, make_acl, DRIVER, OPERATOR, VIEWER
from sa02m_dali_engine import DaliEngine, DaliError

COORD = os.environ.get("SA02M_COORDINATOR_SRC")
BROKER = os.environ.get("SA02M_TEST_MOSQUITTO_TLS")
if COORD: sys.path.insert(0,COORD)


def board(**patch):
    cfg = dict(port="/dev/COM2",unit=31,baud=115200,parity="N",stopbits=1,
               model="WB-DALI",serial=0xE16AB01F,firmware="1.2.3",signature="dali3G",
               lease_seconds=60,lights=[{"id":"sim_light","bus":1,"address":7}])
    return d.Board.parse(dict(cfg,**patch))


def values(board,reg):
    if reg == 270: return [board.serial >> 16,board.serial & 65535]
    if reg == 104: return [0,1234]
    text, n = {200:(board.model,20),250:(board.firmware,16),290:(board.signature,12)}[reg]
    return [ord(c) for c in text] + [0]*(n-len(text))


class Proofs(unittest.TestCase):
    def test_strict_scope(self):
        for kwargs in ({"port":"/dev/ttyS1"},{"port":"tcp://localhost"},{"unit":0},{"serial":True},
                       {"serial":0xffffffff},{"serial":-1},{"model":"WB-DALI3"},{"signature":"other"},
                       {"parity":"X"},{"stopbits":True},{"firmware":"latest"},{"baud":1201},
                       {"lights":[{"id":"availability","bus":1,"address":0}]},
                       {"lights":[{"id":"a","bus":True,"address":7}]},
                       {"lights":[{"id":"a","bus":1,"address":7},{"id":"b","bus":1,"address":7}]}):
            with self.subTest(kwargs=kwargs), self.assertRaises(d.Denied): board(**kwargs)

    def test_complete_bank_and_contradictions(self):
        b=board()
        for supported in ({3}, {4}, {3,4}):
            def response(fc,r,n):
                if fc not in supported: raise d.RegisterException(fc,2)
                return values(b,r)
            wire=mock.Mock(); wire.words.side_effect=response
            d.verify_identity(wire,b)
            self.assertEqual(len(wire.words.call_args_list),8)
        bads = {"split","timeout","wrong","swap","busy","nonascii","tail","fw","sig"}
        for case in bads:
            def bad(fc,r,n):
                v=values(b,r)
                if case=="split" and ((fc==3 and r==200) or (fc==4 and r==270)): raise d.RegisterException(fc,2)
                if fc==4 and r==270:
                    if case=="timeout": raise TimeoutError()
                    if case=="busy": raise d.RegisterException(fc,6)
                    if case=="swap": return list(reversed(v))
                    if case=="wrong": return [v[0],v[1]+1]
                if fc==3 and r==200 and case=="nonascii": return [0x100|v[0]]+v[1:]
                if fc==3 and r==200 and case=="tail": return v[:-1]+[ord("x")]
                if case=="fw" and fc==3 and r==250: return [ord("0")]+v[1:]
                if case=="sig" and fc==3 and r==290: return [ord("x")]+v[1:]
                return v
            wire=mock.Mock(); wire.words.side_effect=bad
            with self.subTest(case=case), self.assertRaises((d.Denied,TimeoutError,d.RegisterException)):
                d.verify_identity(wire,b)

    def test_sim_cli_and_invalid_no_ports(self):
        result=subprocess.run([sys.executable,str(BASE/"opt/sa02m-dali/dali_runtime.py"),
            "simulate","--bus","3","--address","63","--level","254"],
            env=child_env(),capture_output=True,check=True)
        self.assertEqual(json.loads(result.stdout),dict(mode="SIMULATION",physical=False,bus=3,address=63,
                   observed_before=23,requested=254,observed_after=254,fc16_frames=3))
        with mock.patch.object(d,"_board_coordinator",side_effect=AssertionError), self.assertRaises(d.Denied):
            runtime.simulate(type("A",(),dict(bus=True,address=0,level=5))())

    def test_disabled_has_no_side_effects(self):
        args=type("A",(),dict(config="/etc/sa02m/dali-bench.json"))
        with mock.patch.object(runtime,"root_file",return_value='{"enabled":false}'), \
             mock.patch.object(runtime,"BoardSession",side_effect=AssertionError), \
             mock.patch("dali_broker.PrivateBroker",side_effect=AssertionError):
            self.assertEqual(runtime.board_bench(args),0)

    def test_slow_command_refused_before_any_lease(self):
        b=dict(port="/dev/COM1",model="WB-DALI",unit=31,baud=1200,parity="N",stopbits=2,
               firmware="1.2.3",signature="dali3G",serial=42,lease_seconds=60,
               lights=[{"id":"sim_light","bus":1,"address":7}])
        cfg=dict(enabled=True,board=b,mqtt={"driver_password":"not-a-real-credential"},allow_level=True)
        args=type("A",(),dict(config="pilot",take_isolated_port=True,allow_level=True))
        with mock.patch.object(runtime,"root_file",side_effect=[json.dumps(cfg),"unused"]), \
             mock.patch("os.geteuid",return_value=0), mock.patch.object(sys.stdin,"isatty",return_value=True), \
             mock.patch.object(runtime,"BoardSession",side_effect=AssertionError), \
             mock.patch("dali_broker.PrivateBroker",side_effect=AssertionError), self.assertRaisesRegex(d.Denied,"9600"):
            runtime.board_bench(args)

    def test_owner_limits_health_reads_to_mapped_discretes(self):
        b=board(firmware="1.3.0",lights=[dict(id="light",bus=3,address=7)])
        session=d.BoardSession(b)
        session.check=lambda: None
        session.wire=mock.Mock()
        session.wire.bit.side_effect=[[1],[0]]
        self.assertEqual(session.read_discrete(1022,1),[1])
        self.assertEqual(session.read_discrete(1012,1),[0])
        self.assertEqual(session.wire.method_calls,[mock.call.bit(1022),mock.call.bit(1012)])
        session.wire.reset_mock()
        for fn,addr,n in ((session.read_discrete,1020,1),(session.read_discrete,1011,1),
                          (session.read_discrete,1022,2),(session.read_discrete,1032,1),
                          (session.read_input,1052,1),(session.read_input,1022,1)):
            with self.subTest(fn=fn,addr=addr,n=n):
                session._active=True
                with self.assertRaises(d.Denied):
                    fn(addr,n)
                self.assertFalse(session._active)
                self.assertEqual(session.wire.method_calls,[])

    def test_standalone_slot_uses_contiguous_offsets_and_never_resets(self):
        for bus in (1,2,3):
            b=board(lights=[dict(id="light",bus=bus,address=7)])
            session=d.BoardSession(b)
            session.check=lambda: None
            session._active=True
            session.wire=mock.Mock()
            seen=[]
            def words(fc,addr,n):
                seen.append((fc,addr,n))
                return [0x0e32,0x2000] if addr==1800+2*(bus-1) else values(b,addr)
            session.wire.words.side_effect=words
            with self.subTest(bus=bus),self.assertRaisesRegex(d.Denied,"single-send"):
                session.attest()
            self.assertFalse(session._active)
            self.assertEqual(seen[-1],(3,1800+2*(bus-1),2))
            session.wire.submit.assert_not_called()

    def test_journal_persists_uncompleted_operation_and_fsync(self):
        with tempfile.TemporaryDirectory() as name:
            j=d.Journal("1-2",31); j.fd=os.open(name,os.O_DIRECTORY)
            e=runtime.Epoch("fake",9,"gen")
            try:
                j.begin(e); j.begin(e)
                p=Path(name,j.name)
                self.assertEqual(json.loads(p.read_bytes()),dataclasses.asdict(e))
                other=d.Journal("9-11",187); other.fd=j.fd
                with self.assertRaises(FileExistsError): other.begin(e)
                j.complete()
                self.assertFalse(p.exists())
                other.begin(e)
                self.assertTrue(p.exists())
            finally: os.close(j.fd)

    def test_auth_validation_and_acl(self):
        creds = {name:secrets.token_urlsafe(24) for name in (DRIVER,OPERATOR,VIEWER)}
        text=passwd(creds); self.assertEqual(checked_hashes(text),text)
        for t in (text+"dali_other:unsafe\n", text.rsplit("\n",2)[0]+"\n",text+text,text.replace("$7$","$6$")):
            with self.assertRaises(d.Denied): checked_hashes(t)
        acl=make_acl(["lamp"])
        self.assertNotIn("topic write",acl.split("user dali_viewer\n")[-1])
        self.assertNotIn("topic write /devices/lamp/#",acl.split("user dali_operator\n")[-1])
        with self.assertRaises(d.Denied): make_acl(["a/#"])


def child_env():
    env=os.environ.copy()
    env["PYTHONDONTWRITEBYTECODE"]="1"
    env["PYTHONPATH"]=os.pathsep.join(map(str,[BASE/"opt/sa02m-dali", BASE.parent/"engine",
                                               BASE.parent/"mqtt", env.get("PYTHONPATH","")]))
    return env


def passwd(creds):
    lines=[]
    for name,pw in creds.items():
        salt=secrets.token_bytes(12)
        hashed=hashlib.pbkdf2_hmac("sha512",pw.encode(),salt,20000)
        b64=lambda v:base64.b64encode(v).decode("ascii")
        lines.append(":".join((name, "$".join(("", "7", "20000", b64(salt), b64(hashed))))))
    return "\n".join(lines)+"\n"


class WireTests(unittest.TestCase):
    def drive(self,op,reply,guard=None):
        b=board(baud=19200)
        master,slave=pty.openpty()
        try:
            d.configure_uart(slave,b)
            calls=[]
            def run():
                if select.select([master],[],[],1)[0]:
                    data=os.read(master,256)
                    calls.append(data)
                    for delay,packet in reply(data):
                        if delay: time.sleep(delay)
                        os.write(master,packet)
            th=threading.Thread(target=run); th.start()
            wire=d.Wire(slave,b,lambda:None)
            try: return op(wire),calls
            finally: th.join(1)
        finally: os.close(slave);os.close(master)

    def test_crc_and_no_blind_echo(self):
        self.assertEqual(d.crc16ad(bytes.fromhex("01030000000a")).hex(),"01030000000ac5cd")
        def op(w): return w.submit(1400,[0x0e42,0x2000],lambda:None)
        good=lambda req:d.crc16ad(req[:6])
        val,calls=self.drive(op,lambda req:[(0,good(req))])
        self.assertIsNone(val); self.assertEqual(len(calls),1)
        for ctor in (lambda r:r,lambda r:good(r)+b"x", lambda r:good(r)[:-1]+bytes([good(r)[-1]^1]),
                     lambda r:d.crc16ad(bytes([32])+r[1:6]),
                     lambda r:d.crc16ad(r[:5]+bytes([3]))):
            with self.subTest(),self.assertRaises(d.Denied):
                self.drive(op,lambda req:[(0,ctor(req))])
        # Two separated fragments are not one RTU reply even if the combined CRC is good.
        with self.assertRaises(d.Denied):
            self.drive(op,lambda req:[(0,good(req)[:3]),(.03,good(req)[3:])])

    def test_typed_exception_only_from_crc_checked_same_unit_fc(self):
        for exc in (1,2,6):
            with self.assertRaises(d.RegisterException) as got:
                self.drive(lambda w:w.words(4,200,20),
                           lambda req:[(0,d.crc16ad(bytes([31,0x84,exc])))])
            self.assertEqual((got.exception.fc,got.exception.code),(4,exc))
        with self.assertRaises(d.Denied):
            self.drive(lambda w:w.words(4,200,20),lambda r:[(0,b"\x1f\x84\x02\x00\x00")])

    def test_command_cancelled_at_send_edge_leaves_pty_silent(self):
        b=board(); master,slave=pty.openpty()
        try:
            d.configure_uart(slave,b)
            w=d.Wire(slave,b,lambda:None)
            def revoked(): raise d.Denied("revoked")
            with self.assertRaisesRegex(d.Denied,"revoked"):
                w.submit(1400,[0x0e32,0x2000],revoked)
            self.assertFalse(select.select([master],[],[],.03)[0])
        finally: os.close(slave);os.close(master)


class MemoryJournal:
    inode=None
    def __enter__(self): return self
    def __exit__(self,*_): pass
    def begin(self,_): self.inode=1
    def complete(self): self.inode=None


class VirtualSlave(threading.Thread):
    """RTU responder on the PTY master. Separate test-only mini register model."""
    def __init__(self,master,profile):
        super().__init__(daemon=True)
        self.master,self.profile=master,profile
        self.stop=threading.Event()
        self.pending=None
        self.single=[0,0]
        self.ans=[0]*16
        self.p,self.level=0,55
        self.frames=[]
        self.uptime=None
        self.requests=[]
    def run(self):
        buf=b""
        while not self.stop.is_set():
            if not select.select([self.master],[],[],.03)[0]:continue
            try: raw=os.read(self.master,256)
            except OSError:
                time.sleep(.005);continue # waiting for exact test owner to open
            buf+=raw
            if len(buf)<7:continue
            size=13 if buf[1]==16 else 8
            if len(buf)<size:continue
            req,buf=buf[:size],buf[size:]
            if d.crc16ad(req[:-2])!=req or req[0]!=self.profile.unit: continue
            fc,a,n=struct.unpack(">BHH",req[1:6])
            self.requests.append((fc,a,n))
            if fc==16:
                lo,hi=struct.unpack(">HH",req[7:11])
                self.frames.append((a,lo,hi))
                self.pending=(lo,hi); self.ans[self.p]=0; pdu=req[:6]
            elif fc==2 and a==1010: pdu=bytes([self.profile.unit,2,1,0])
            elif fc==2 and a==1020: pdu=bytes([self.profile.unit,2,1,1])
            else:
                if a == 104 and self.uptime is not None: vs=[0,self.uptime]
                elif a in (104,200,250,270,290): vs=values(self.profile,a)
                elif fc==3 and a in (1800,1802,1804):vs=self.single
                elif fc==4 and a==1050:vs=[65534]
                elif fc==3 and a==1432:vs=[self.p]
                elif fc==4 and 1500<=a<1516:vs=[self.ans[a-1500]]
                elif fc==3 and a==1400:
                    vs=[0]*32
                    if self.pending:
                        lo,hi=self.pending
                        vs[2*self.p:2*self.p+2]=[lo,hi]
                        if lo & 0x100:self.ans[self.p]=0x100|self.level
                        else:self.level=lo&255;self.ans[self.p]=0x200
                        self.p=(self.p+1)%16;self.pending=None
                else: continue
                pdu=bytes([self.profile.unit,fc,n*2])+struct.pack(f">{n}H",*vs)
            os.write(self.master,d.crc16ad(pdu))


@unittest.skipUnless(COORD,"set SA02M_COORDINATOR_SRC to exact SA coordinator source")
class SAOwnership(unittest.TestCase):
    def test_broker_handle_over_unnamed_socketpair_and_pty(self):
        # A fresh anonymous socketpair for each client instead of a named listener.
        # The real exact SA handle/client still exchange JSON + SCM_RIGHTS + flock.
        self._exercise(True)

    @unittest.skipUnless(os.environ.get("SA02M_TEST_NAMED_UNIX")=="1","named Unix listener not requested")
    def test_real_broker_rights_pty_alias_reader_and_revoke(self):
        self._exercise(False)

    def test_home_snapshot_reboot_keeps_real_coordinator_lease_and_no_dali_frames(self):
        self._exercise(True, home_health=True)

    def _exercise(self, anonymous, *, home_health=False):
        from sa02m_ports.broker import Broker,serve
        from sa02m_ports import broker,locks,client
        from sa02m_ports.client import Lease,PollLock,PortError,device_key
        class NoUnits:
            canonical=lambda self,x:x
            installed=lambda self,x:True
            active=lambda self,x:False
            mqtt_pause=lambda self,p:None
        class PTYBroker(Broker):
            def validate_config(self): pass # isolated fixture, never a production entrypoint
        with tempfile.TemporaryDirectory() as td, \
             mock.patch.object(locks,"OWNER_UID",os.getuid()), mock.patch.object(locks,"OWNER_GID",os.getgid()), \
             mock.patch.object(broker,"OCCUPANT_SCAN_ROOT",os.getpid()), \
             mock.patch.object(d,"_COORDINATOR_UID",os.getuid()):
            root=Path(td); master,slave=pty.openpty(); port=os.ttyname(slave); os.close(slave)
            alias=str(root/"same-port");os.symlink(port,alias)
            run=str(root/"run"); path=run+"/control.sock"
            o=PTYBroker({"ports":{port:[],alias:[]}},str(root/"state"),run,NoUnits())
            p=None; ctx=contextlib.ExitStack()
            if anonymous:
                def private_socketpair(_path, **kw):
                    a,b=socket.socketpair()
                    threading.Thread(target=broker.handle,args=(o,b,{os.getuid()}),daemon=True).start()
                    a.settimeout(4)
                    return a
                ctx.enter_context(mock.patch.object(client,"connect",side_effect=private_socketpair))
            else:
                p=multiprocessing.get_context("fork").Process(target=serve,
                      args=(o,path,{os.getuid()},os.getgid(),{os.getuid()}),daemon=True);p.start()
            sim=None
            try:
                if not anonymous:
                    for _ in range(100):
                        if Path(path).exists(): break
                        time.sleep(.02)
                profile=dataclasses.replace(board(),port=port)
                sim=VirtualSlave(master,profile);sim.start()
                coordinator=lambda:(lambda pt,**kw:Lease(pt,socket_path=path,**kw),
                                    run+"/locks",device_key,locks.verify_descriptor)
                session=d.BoardSession(profile,coordinator=coordinator,ledger=MemoryJournal())
                with session as own:
                    # No other cooperative or ordinary (non-root) alias owner can open.
                    for candidate in (port,alias):
                        with self.assertRaises(PortError): Lease(candidate,"operation",path).__enter__()
                        with self.assertRaises(PortError): PollLock(candidate,path,run+"/locks").acquire()
                    if os.getuid()!=0:
                        with self.assertRaises(OSError): os.open(alias,os.O_RDWR|os.O_NOCTTY)
                    eng=d.VerifiedBackend(own,DaliEngine(own,own,timeout=8),profile.lights)
                    self.assertEqual(eng.requalify(1,7),55)
                    self.assertEqual(eng.set_level_guarded(1,7,90,lambda:True),90)
                    self.assertEqual(sim.frames,[(1400,0x0fa0,0x2000),(1402,0x0e5a,0x2000),(1404,0x0fa0,0x2000)])
                    self.assertIsNone(own._mark.inode)
                    before=len(sim.frames)
                    with self.assertRaises(DaliError):eng.set_level_guarded(1,7,110,lambda:False)
                    self.assertEqual(len(sim.frames),before)
                    if home_health:
                        from dali_home_peer import HomeLighting
                        label=profile.lights[0][0]
                        zones=[{"light":label,"name":"Fixture","room_id":"r","default_on_percent":50}]
                        h=HomeLighting(profile,eng,zones,live=lambda: bool(own.check()))
                        self.assertEqual(h.qualify(label),90)
                        self.assertTrue(h.arm(time.monotonic()+15))
                        boot_epoch=own.check()
                        lock_identity=own._lock_id
                        since,len_dali=len(sim.requests),len(sim.frames)
                        row=h({"op":"snapshot"})["zones"][0]
                        self.assertEqual((row["quality"],row["can_control"]),("live",True))
                        self.assertEqual(sim.requests[since:],[(4,104,2),(4,270,2),(2,1020,1),(2,1010,1),(4,104,2)])
                        sim.uptime=0   # The WB changes power epoch; SA and PTY owner do not.
                        since=len(sim.requests)
                        row=h({"op":"snapshot"})["zones"][0]
                        self.assertEqual((row["quality"],row["can_control"],row["level"]),("cached",False,90))
                        self.assertEqual(sim.requests[since:],[(4,104,2)])
                        self.assertEqual(len(sim.frames),len_dali)
                        self.assertIsNone(own._mark.inode)
                        self.assertEqual((own.check(),own._lock_id),(boot_epoch,lock_identity))
                        with self.assertRaises(PortError): Lease(alias,"operation",path).__enter__()
                        with self.assertRaises(PortError): PollLock(alias,path,run+"/locks").acquire()
                        with self.assertRaises(d.Denied): eng.requalify(1,7)
                        self.assertEqual(len(sim.frames),len_dali)
                    else:
                        # Wrong model after a successful operation: then-LIVE backend cannot act.
                        sim.profile=dataclasses.replace(profile,serial=0x11223344)
                        with self.assertRaises(d.Denied): eng.set_level_guarded(1,7,111,lambda:True)
                        self.assertEqual(len(sim.frames),before)
                self.assertIsNone(session.fd)
                with self.assertRaises(d.Denied): session.check()
                with PollLock(alias,path,run+"/locks"):pass
                with self.assertRaises(d.Denied): session.__enter__()
            finally:
                if sim: sim.stop.set();sim.join(1)
                ctx.close()
                if p:
                    p.terminate();p.join(2)
                os.close(master)




@unittest.skipUnless(os.environ.get("SA02M_TEST_NAMED_UNIX")=="1" and BROKER,
                     "requires named AF_UNIX + local TLS-capable Mosquitto binary")
class NativeMQTTEntry(unittest.TestCase):
    def test_spawned_private_broker_to_worker_engine_and_separate_readback(self):
        import paho.mqtt.client as mqtt
        from dali_broker import PrivateBroker, publish_session
        lights=(("sim_light",1,7),)
        cred={role:secrets.token_urlsafe(27) for role in (DRIVER,OPERATOR,VIEWER)}
        s=runtime.SimSession([(1,7)])
        be=d.VerifiedBackend(s,DaliEngine(s,s),lights)
        with PrivateBroker(["sim_light"],passwd(cred),physical=False,fixture_executable=BROKER) as sidecar:
            with publish_session(be,lights,sidecar,cred[DRIVER],True,s.invalidate) as bridge:
                self.assertEqual(s.count,0)
                self.assertEqual(be.requalify(1,7),23)
                self.assertTrue(bridge.arm())
                q=queue.Queue(); started=threading.Event()
                client=mqtt.Client(mqtt.CallbackAPIVersion.VERSION2,client_id="isolated_op_"+secrets.token_hex(4),
                                   protocol=mqtt.MQTTv5,transport="unix",reconnect_on_failure=False)
                client.username_pw_set(OPERATOR,cred[OPERATOR])
                client.on_socket_open=lambda _,__,sock:sidecar.attest_peer(sock)
                root="/cyntron/dali/v1/sa02m/sim_light/"
                client.on_connect=lambda c,u,f,r,p:c.subscribe(root+"reply",0)
                client.on_subscribe=lambda c,u,m,r,p: started.set()
                client.on_message=lambda c,u,m:q.put(json.loads(m.payload))
                client.connect(sidecar.path,keepalive=10,clean_start=True)
                client.loop_start()
                try:
                    self.assertTrue(started.wait(3))
                    msg={"id":"runtime_peer1","level":84}
                    def send(verb,payload):
                        client.publish(root+verb,json.dumps(payload),qos=0,retain=False).wait_for_publish(2)
                    send("prepare",msg)
                    challenge=q.get(timeout=3)
                    self.assertEqual(challenge["status"],"challenge")
                    req=dict(msg,epoch=challenge["epoch"],nonce=challenge["nonce"])
                    send("commit",req)
                    self.assertEqual(q.get(timeout=3)["status"],"accepted")
                    result=q.get(timeout=4)
                    self.assertEqual(result["status"],"confirmed")
                    self.assertEqual(s.levels[(1,7)],84)
                    self.assertEqual(s.count,3)
                    send("commit",req)
                    self.assertEqual(q.get(timeout=2)["status"],"invalid_grant")
                    self.assertEqual(s.count,3)
                finally:
                    client.disconnect();client.loop_stop()


if __name__=="__main__":
    unittest.main()

