#!/usr/bin/env python3
"""Offline crash checks. No devices; only private disk files and AF_UNIX."""
import argparse
import contextlib
import errno
import hashlib
import json
import os
import select
import socket
import signal
import stat
import sys
import tempfile
import time
import traceback
import uuid
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

OWNER = "6cad937e149a57c5e41f161e12a98cda011c75e14c2ae552cc16c2f24c41c316"
NATIVE_RUNTIME = "26287e79ee3824df2d84c3c7909c7d8fa0ab8e7a26e855be4fad8edd0d21da6f"
NATIVE_ENGINE = "72f49d574e54f509fab61c568698090c55f79d7b56a4c6ddd89e33f61cbd5e3f"
ZONE_ENGINE = "4ae9ee3062faaaaaff517812ea6045fed2adec5933f26dbc8a266090cfa07189"
ZONE_RUNTIME = "13f0c4db768a6baee6758c66498ad349f25ec244653f4e4a243e3880d4d27fcc"
HOME_PEER = "81ab68bbca0c02ca78a38ad50b1fc1e824930c20c6f7cf3501c0c9acac0630ab"
DISPATCH = "b67d9adab1164713d7ec93474c84b49b3fee0ef9603982ec2ffb289d6a97d5c5"
ZONES = "ea10a0a1fc472fe0c9df38dbb744678ef581a2460d58c8654f4904a1cf28fdf3"
LEDGER = "518e627ff05e6efffc0dd05cabb969407cc1b55a857a5ac7df8f4d5870aea79b"
MARKER = "uncertain-operation.pending"
SPEC = (("only", 1, 7),)
BOARD = SimpleNamespace(serial=235123456, lights=SPEC)
DEFINITIONS = [{"light":"only", "name":"Test fixture", "room_id":"lab", "default_on_percent":57}]
STAGES = ("ledger_accepted", "before_intent", "intent_durable", "after_simulated_dapc",
          "readback_before_clear", "clear_before_receipt", "terminal_receipt_before_reply")


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def verify(path, expected):
    got = hashlib.sha256(path.read_bytes()).hexdigest()
    require(expected == got, f"source digest mismatch: {path.name} {got}")
    return got


class OwnerFS:
    """Replace only the UID/mode ownership predicate for fixture directories."""
    def __getattr__(self, name):
        return getattr(os, name)

    def fstat(self, fd):
        st = os.fstat(fd)
        if not stat.S_ISDIR(st.st_mode):
            return st
        return SimpleNamespace(st_uid=0, st_mode=stat.S_IFDIR | 0o700)


@contextlib.contextmanager
def journal_env(where, route="sim-r1", unit=7, journal_type=None, fixture_fs=None):
    """Use actual kernel create/excl/fsync/unlink; no production journal."""
    journal_type = journal_type or owner.Journal
    with patch.object(owner, "os", fixture_fs or OwnerFS()):
        with journal_type(route, unit, str(where)) as receipt:
            yield receipt


def force_cut(run):
    rd, wr = os.pipe()
    pid = os.fork()
    if pid == 0:
        os.close(rd)
        def checkpoint(evidence):
            message = json.dumps(evidence).encode() + b"\n"
            require(len(message) <= 4096 and os.write(wr, message) == len(message), "cut pipe receipt")
            while True:
                signal.pause()
        try:
            run(checkpoint)
            raise AssertionError("checkpoint never reached")
        except BaseException:
            os.write(wr, json.dumps({"child_error":traceback.format_exc()}).encode()+b"\n")
        finally:
            os._exit(14)
    require(pid > 0, "positive owned child PID")
    os.close(wr)
    try:
        with os.fdopen(rd,"rb") as source:
            require(bool(select.select([source],[],[],8)[0]), "private child timeout")
            raw = source.readline(12000)
            evidence = json.loads(raw)
            require("child_error" not in evidence, evidence.get("child_error"))
    finally:
        try:
            os.kill(pid, signal.SIGKILL)
        except ProcessLookupError:
            pass
        _, status = os.waitpid(pid,0)
    require(os.WIFSIGNALED(status) and os.WTERMSIG(status) == signal.SIGKILL,
            "cut was not a real SIGKILL")
    return evidence


def make_fenced_context(where, trigger):
    state = {"armed_command":False, "session":None}
    class Journal(owner.Journal):
        def begin(self, epoch):
            first = self.inode is None and state["armed_command"]
            if first:
                trigger("before_intent")
            super().begin(epoch)
            if first:
                trigger("intent_durable")

        def complete(self):
            if state["armed_command"]:
                trigger("readback_before_clear")
            super().complete()
            if state["armed_command"]:
                trigger("clear_before_receipt")

    class Fixture(runtime.SimSession):
        def read_holding(self,r,n):
            previous = self.levels[(1,7)]
            response = super().read_holding(r,n)
            if state["armed_command"] and self.levels[(1,7)] != previous:
                trigger("after_simulated_dapc")
            return response

    f = Fixture([(1,7)])
    state["session"] = f
    return state, Journal, f


def clean_session(j, shadow_level):
    session = runtime.SimSession([(1,7)])
    session.levels[(1,7)] = shadow_level
    session._mark = j
    return session


def verified(session):
    return owner.VerifiedBackend(session, runtime.DaliEngine(session,session), SPEC)


def check_restart_marker(where, expected, *, empty=False):
    marker = where / MARKER
    require(marker.exists() is expected, "marker presence")
    if expected:
        if empty:
            require(marker.read_bytes()==b"", "expected durable inode with no payload")
        else:
            raw = json.loads(marker.read_text())
            require(set(raw)=={"route","gateway_serial","generation"}
                    and type(raw["generation"]) is str, "bad marker payload")
        for route,unit in (("same",7),("changed-route-and-unit",23)):
            try:
                with journal_env(where, route, unit):
                    raise AssertionError("uncertain previous operation was allowed after restart")
            except owner.Denied as exc:
                require("previous operation unresolved" in str(exc), "wrong journal refusal")
    return marker.name if expected else None


def cut_plain(where, stage):
    def child(checkpoint):
        def trigger(now):
            if now == stage:
                checkpoint({"level": f.levels[(1,7)], "frames": f.count})
        state, JT, f = make_fenced_context(where, trigger)
        with journal_env(where,journal_type=JT) as j:
            f._mark = j
            b = verified(f)
            require(b.requalify(1,7)==23, "initial native observation")
            state["armed_command"] = True
            b.set_level_guarded(1,7,155,lambda:True)
    result = force_cut(child)
    pending = stage in ("intent_durable","after_simulated_dapc","readback_before_clear")
    check_restart_marker(where,pending)
    before_effect = stage in ("before_intent","intent_durable")
    require(result["level"] == (23 if before_effect else 155), "unexpected fixture level")
    if not pending:
        with journal_env(where, "alternate",23) as j:
            restarted = clean_session(j, result["level"])
            require(restarted.count == 0, "new process auto-submitted")
            try:
                verified(restarted).set_level_guarded(1,7,155,lambda:True)
            except runtime.DaliError:
                pass
            else:
                raise AssertionError("new native process wrote before requalification")
            require(restarted.count == 0, "new native process emitted a frame")
    return {"phase":stage,"marker_survives":pending,"model_level_at_cut":result["level"],
            "frames_before_cut":result["frames"],"frames_on_restart":0}


class Adapter:
    def features(self): return {"snapshot":1,"commands":1}
    def consistent_read(self): return contextlib.nullcontext()
    def scenarios(self): return None
    def revision(self): return "a"*64
    def catalog(self, kind): return []


def dispatcher(ledger, zones):
    def forbidden(*_):
        raise AssertionError("DALI was routed through a general MQTT publish")
    registry = DeviceRegistry({"devices":[],"rooms":[]},profile=C.PROFILE_CLOUD)
    return Dispatcher("sa-lab", registry, forbidden, ledger, Adapter(), dali_zones=zones)


def cards(d):
    code, response = d.request("GET","/snapshot")
    require(code==200, "snapshot failed")
    return response["devices"]


def get_lease(d):
    code,out = d.request("POST","/lease",body={})
    require(code == 200 and out["lease"]["boot_id"] == d.boot_id, "lease")
    return out["lease"]["lease_id"]


def lighting_for(session):
    return home_peer.HomeLighting(BOARD, verified(session), DEFINITIONS,
                                  live=lambda: session.active)


def checked_card(d, online, control, quality):
    rows = cards(d)
    require(len(rows) == 1, "expected exactly one synthetic DALI card")
    r = rows[0]
    require(r["online"] is online, "zone online")
    for cap in r["capabilities"]:
        require(cap["can_control"] is control and cap["quality"]==quality, "quality/can_control")
        require("arm_token" not in cap and "arm_token" not in r, "private grant leaked")
    return r


def cut_home(where, stage):
    db = where / "home.db"
    def child(checkpoint):
        def trigger(now):
            if now == stage:
                checkpoint({"request":body, "boot":d.boot_id, "native_token":token,
                            "ledger_status":ledger.get(body["command_id"])["status"],
                            "level":f.levels[(1,7)], "frames":f.count})
        state, JT, f = make_fenced_context(where,trigger)
        class CutLedger(Ledger):
            def update(self,cid,status,**fields):
                if status=="dispatch_started":
                    trigger("ledger_accepted")
                return super().update(cid,status,**fields)
        ledger = CutLedger(db)
        with journal_env(where,journal_type=JT) as j:
            f._mark = j
            peer = lighting_for(f)
            zones = ZoneProjection(lambda req,_:peer(req))
            d = dispatcher(ledger,zones)
            require(peer.qualify("only") == 23 and peer.arm(time.monotonic()+15),"fixture arm")
            card = checked_card(d,True,True,"live")
            ident = card["id"]
            body = {"command_id": str(uuid.uuid4()), "lease_id": get_lease(d),
                    "operation": "device.control", "target":{"device_id":ident}, "value":61,
                    "capability":{"type":LEVEL, "instance":"brightness"}}
            token = zones.tokens[ident]
            require(token not in json.dumps(cards(d)), "arm token is publicly visible")
            state["armed_command"] = True
            status, out = d.request("POST","/commands",body=body)
            require(status==202 and out["receipt"]["status"]=="observed","observed before simulated lost response")
            trigger("terminal_receipt_before_reply")

    ev = force_cut(child)
    pending = stage in ("intent_durable","after_simulated_dapc","readback_before_clear")
    check_restart_marker(where,pending)
    expected_status = ("observed" if stage=="terminal_receipt_before_reply" else "outcome_unknown")
    expected_at_cut = ("accepted" if stage=="ledger_accepted" else "observed"
                       if stage=="terminal_receipt_before_reply" else "dispatch_started")
    require(ev["ledger_status"]==expected_at_cut,"durable status at injected cut")
    fresh = Ledger(db)
    try:
        row = fresh.get(ev["request"]["command_id"])
        require(row["status"]==expected_status and row["physical_confirmation"] is False,
                "recovery receipt or physical confirmation")
        if expected_status=="outcome_unknown":
            require(row["confirmation"]=="daemon_restarted","unconfirmed receipt was upgraded")
        link = [None]
        calls = []
        def transport(req, _):
            calls.append(req["op"])
            if link[0] is None:
                raise ConnectionRefusedError(errno.ECONNREFUSED,"fixture offline")
            return link[0](req)
        d = dispatcher(fresh,ZoneProjection(transport))
        require(d.boot_id != ev["boot"] and cards(d)==[],
                "old boot ID or phantom qualified DALI device after restart")
        body = ev["request"]
        code,replay = d.request("POST","/commands",body=body)
        require(code==200 and replay["receipt"]==row, "same request did not return durable receipt")
        require(d.request("POST","/commands",body={**body,"value":62})[0]==409, "mutated replay")
        code, reply = d.request("POST","/commands",body={**body,"command_id":str(uuid.uuid4())})
        require(code==409 and reply["error"]=="lease_expired","old lease survived restart")
        require("set" not in calls, "old receipt/lease redispatched")
        if not pending:
            with journal_env(where,"alternate-route",23) as j:
                session = clean_session(j, ev["level"])
                peer = lighting_for(session)
                link[0] = peer
                checked_card(d,False,False,"unknown")
                unarmed = {**body,"command_id":str(uuid.uuid4()),"lease_id":get_lease(d)}
                code, reply = d.request("POST","/commands",body=unarmed)
                require(code==202 and reply["receipt"]["status"]=="rejected",
                        "unqualified fresh Board lease could actuate")
                require(session.count==0,"startup wrote before explicit qualification")
                require(peer.qualify("only")==ev["level"] and session.count==1,
                        "manual new-epoch addressed query")
                checked_card(d,True,False,"live")
                require(peer.arm(time.monotonic()+10), "explicit new arm")
                current = checked_card(d,True,True,"live")
                require(ev["native_token"]!=d.dali_zones.tokens[current["id"]],"native authority was reused")
                stale_request={"op":"set","id":current["id"],"instance":"brightness","value":61,
                               "command_id":str(uuid.uuid4()),"arm_token":ev["native_token"],
                               "expires_mono":time.monotonic()+2}
                require(peer(stale_request)=={"status":"rejected"} and session.count==1,
                        "old native grant caused a replay")
        return {"phase":stage,"marker_survives":pending,"durable_at_cut":expected_at_cut,
                "receipt_after_restart":expected_status,"model_level_at_cut":ev["level"],
                "frames_before_cut":ev["frames"],"frames_on_startup":0,
                "old_board_lease_rejected":True,"old_native_grant_replayed":False}
    finally:
        fresh.close()


def stale_peer(where):
    try:
        # Capability probe only: never attempts networking outside the fixture.
        with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM):
            pass
    except PermissionError as exc:
        if exc.errno not in (errno.EPERM, errno.EACCES):
            raise
        return {"stage":"unix_peer_sigkill","status":"NOT_RUN","errno":exc.errno,
                "reason":"runner forbids creating a named AF_UNIX socket"}
    filename = where / "s"
    class SimHomeOS:
        def __getattr__(self,name): return getattr(os,name)
        def geteuid(self): return 0
        def lstat(self,path):
            if str(path)=="/run":
                return SimpleNamespace(st_mode=os.lstat(filename.parent).st_mode,st_uid=0)
            return os.lstat(path)
    class SimBoardOS:
        def __getattr__(self,name): return getattr(os,name)
        def lstat(self,path):
            rr=os.lstat(path)
            if str(path)==str(filename):
                return SimpleNamespace(st_uid=0,st_mode=rr.st_mode)
            return rr
    # Real AF_UNIX socket, existing path check and SIGKILL. Only the fixture UID check
    # is substituted; no path under /run is created, replaced or cleaned.
    def child(checkpoint):
        session=runtime.SimSession([(1,7)])
        with patch.object(home_peer,"PATH",str(filename)), patch.object(home_peer,"os",SimHomeOS()):
            with home_peer.local_peer(lighting_for(session)):
                checkpoint({"inode":os.lstat(filename).st_ino})
    cut=force_cut(child)
    st=os.lstat(filename)
    require(stat.S_ISSOCK(st.st_mode) and stat.S_IMODE(st.st_mode)==0o600 and st.st_ino==cut["inode"],
            "stale socket not preserved after daemon SIGKILL")
    with patch.object(zone_module,"SOCKET",str(filename)), patch.object(zone_module,"os",SimBoardOS()):
        try:
            ZoneProjection.fetch({"op":"snapshot"}, .2)
            raise AssertionError("dead listener succeeded")
        except OSError as exc:
            require(exc.errno==errno.ECONNREFUSED, "fixture socket did not fail as refused")
    with patch.object(home_peer,"PATH",str(filename)), patch.object(home_peer,"os",SimHomeOS()):
        try:
            with home_peer.local_peer(lighting_for(runtime.SimSession([(1,7)]))):
                raise AssertionError("stale path was automatically replaced")
        except OSError as exc:
            require(exc.errno==errno.EADDRINUSE,"stale path did not block restart")
    require(os.lstat(filename).st_ino==cut["inode"],"stale path was silently deleted")
    return {"stage":"unix_peer_sigkill","socket_inode_unchanged":True,"old_path_connect_refused":True,
            "safe_refusal_to_bind_over_stale_path":True,"assumes_production_root_uid":False}


def journal_mid_fsync_cuts(where, stage):
    def child(checkpoint):
        progress = {"action":None}
        def emit(location):
            if stage==location:
                checkpoint({"location":location})
        class MidpointFS(OwnerFS):
            def write(self,fd,data):
                if progress["action"]=="begin":
                    emit("created_before_marker_data")
                return os.write(fd,data)
            def fsync(self,fd):
                if stat.S_ISDIR(os.fstat(fd).st_mode):
                    if progress["action"]=="begin":
                        emit("file_synced_before_directory")
                    if progress["action"]=="complete":
                        emit("unlink_before_directory_sync")
                return os.fsync(fd)
        with journal_env(where,fixture_fs=MidpointFS()) as j:
            progress["action"]="begin"
            j.begin(runtime.Epoch("fake",235123456,"e-born"))
            progress["action"]="complete"
            j.complete()
    force_cut(child)
    exists=stage!="unlink_before_directory_sync"
    check_restart_marker(where,exists,empty=stage=="created_before_marker_data")
    return {"phase":stage,"marker_survives_process_death":exists,
            "no_power_loss_claim":True}


def gateway_only_cycle(where):
    # This is deliberately separate from a complete SA restart: the native process
    # and coordinator still own the descriptor while the modeled gateway loses power.
    class Gateway(runtime.SimSession):
        def __init__(self):
            super().__init__([(1,7)])
            self._targets={(1,7)}
            self._uptime=None
            self.b=BOARD
            self.wire=self
            self.uptime_s=27
        def words(self,fc,address,n):
            if (fc,address,n)==(4,104,2):
                return [0,self.uptime_s]   # Wire uses high word first
            if (fc,address,n)==(3,1800,2):
                return [0,0]
            raise AssertionError("unexpected wire access")
        def attest(self):
            return owner.BoardSession.attest(self)
    db=Ledger(where/"home.db")
    try:
        g=Gateway()
        with patch.object(owner,"verify_identity",lambda *_:None):
            peer=lighting_for(g)
            d=dispatcher(db,ZoneProjection(lambda req,_:peer(req)))
            peer.qualify("only")
            require(peer.arm(time.monotonic()+15),"fixture arm")
            card=checked_card(d,True,True,"live")
            g.uptime_s=0
            checked_card(d,True,True,"live")
            body={"command_id":str(uuid.uuid4()),"lease_id":get_lease(d),
                  "operation":"device.control","target":{"device_id":card["id"]},
                  "capability":{"type":LEVEL,"instance":"brightness"},"value":61}
            code,out=d.request("POST","/commands",body=body)
            require(code==202 and out["receipt"]["status"]=="outcome_unknown","reset did not block write")
            require(g.count==1 and not g.active,"actuated after modeled peripheral resets")
            checked_card(d,False,False,"cached")
    finally:
        db.close()
    return {"stage":"isolated_gateway_restart_not_SA_restart",
            "expected_safety_no_output":True,"no_frame_after_lost_uptime":True,
            "known_limitation":"old live/can_control remains until next guarded I/O or freshness TTL"}


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--native",type=Path,required=True, help="exact pristine native OR zones Native staged tree")
    parser.add_argument("--board",type=Path, help="exact staged Board with zones (omit for native-only)")
    args=parser.parse_args()
    module=args.native/"integration/opt/sa02m-dali"
    engine=args.native/"engine"
    sources = {"dali_owner.py":verify(module/"dali_owner.py",OWNER),
               "sa02m_dali_engine.py":verify(engine/"sa02m_dali_engine.py",ZONE_ENGINE if args.board else NATIVE_ENGINE),
               "dali_runtime.py":verify(module/"dali_runtime.py",ZONE_RUNTIME if args.board else NATIVE_RUNTIME)}
    if args.board:
        home=args.board/"opt/sa02m-alice/sa02m_alice/home"
        for name,path,digest in (("dali_home_peer.py",module,HOME_PEER),
                                 ("dali_zones.py",home,ZONES),
                                 ("dispatcher.py",home,DISPATCH),("ledger.py",home,LEDGER)):
            sources[name]=verify(path/name,digest)
        sys.path.insert(0,str(home.parent.parent))
    sys.path[0:0]=[str(module),str(engine)]
    global owner,runtime
    import dali_runtime as runtime
    import dali_owner as owner
    if args.board:
        global home_peer, zone_module, ZoneProjection, Dispatcher, Ledger, LEVEL, C, DeviceRegistry
        import dali_home_peer as home_peer
        from sa02m_alice.home import dali_zones as zone_module
        from sa02m_alice.home.dali_zones import Zones as ZoneProjection, LEVEL
        from sa02m_alice.home.dispatcher import Dispatcher
        from sa02m_alice.home.ledger import Ledger
        from sa02m_alice.common import constants as C
        from sa02m_alice.client.device_registry import DeviceRegistry
    mode="zones" if args.board else "native"
    checks=[]
    # Only use a private sibling work dir; the pathname is short enough for AF_UNIX.
    work_base=Path(__file__).resolve().parent
    stages=STAGES if args.board else STAGES[1:-1]
    for phase in stages:
        with tempfile.TemporaryDirectory(prefix="sigkill-",dir=work_base) as work:
            fn=cut_home if args.board else cut_plain
            checks.append(fn(Path(work),phase))
    if args.board:
        with tempfile.TemporaryDirectory(prefix="unix-",dir=work_base) as work:
            checks.append(stale_peer(Path(work)))
        with tempfile.TemporaryDirectory(prefix="gateway-",dir=work_base) as work:
            checks.append(gateway_only_cycle(Path(work)))
    else:
        for phase in ("created_before_marker_data","file_synced_before_directory","unlink_before_directory_sync"):
            with tempfile.TemporaryDirectory(prefix="sync-",dir=work_base) as work:
                checks.append(journal_mid_fsync_cuts(Path(work),phase))
    print(json.dumps({"result":"PROCESS_CRASH_FIXTURES_PASS","mode":mode,"sources":sources,
                      "linux_sigkill":True,"physical_pass":False,"actual_board_reboot":False,
                      "passed_or_observed":sum(r.get("status")!="NOT_RUN" for r in checks),
                      "not_run":sum(r.get("status")=="NOT_RUN" for r in checks),
                      "mocked":["fixture root ownership predicate","DALI hardware/RTU",
                                "Board-to-peer RPC for dispatch matrix"],
                      "verified":checks},ensure_ascii=False,indent=2))


if __name__=="__main__":
    main()
