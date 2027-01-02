"""MultiPAN endpoint separation, reversible commissioning and PTY transport."""
from contextlib import ExitStack, nullcontext
import json
import os
from pathlib import Path
import select
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

sys.path.insert(0,str(Path(__file__).resolve().parents[2]/"opt/sa02m-radio"))
import discovery
import network
import multipan as mp
import multipan_host as host
import multipanctl as ctl

UID = "a"*16
DEVICE = "/dev/serial/by-id/usb-SONOFF_Dongle_Plus_MG24_ABC-if00-port0"
CFG = dict(id=UID, serial=DEVICE, baud=115200, flow=False, lan="br-sa", mode="multipan")
RADIO = dict(id=UID, variant="sonoff", protocol="thread", port="ttyUSB0", generation="28",
             persistent=True, stack="otrcp", issue="", resource="physical", name="SONOFF Dongle Plus MG24")
ZB = dict(RADIO, protocol="zigbee", stack="ember", id="b"*16)
PROOF = dict(id=UID, serial=DEVICE, pty="/dev/pts/6", generation="28", pid=899)
PANEL = dict(ok=True, protocols={"thread":{"selected":""}}, selected="", radios=[RADIO])


class Selection(unittest.TestCase):
    def test_hidden_until_ready(self):
        rows = [RADIO,ZB]
        with patch.object(mp,"document",return_value=CFG), patch.object(mp,"proof",side_effect=OSError):
            self.assertIs(mp.project(rows)[0],RADIO)
            zb = mp.project(rows)[1]
            self.assertTrue(zb["multipan"])
            self.assertEqual(zb["issue"],"busy")
            self.assertNotEqual(zb["id"],ZB["id"])
            self.assertNotEqual(zb["resource"],RADIO["resource"])
        with patch.object(mp,"document",return_value=CFG), patch.object(mp,"proof",return_value=PROOF):
            projected = mp.project(rows)
            self.assertEqual(projected[1]["issue"],"")
            self.assertEqual(mp.virtual_port(projected[1],projected),PROOF["pty"])
            self.assertIs(mp.project([dict(RADIO,issue="ambiguous"),ZB])[1],ZB)
            self.assertIs(mp.project([dict(RADIO,variant="nordic"),ZB])[1],ZB)
            with self.assertRaises(network.Refusal):
                mp.virtual_port(dict(projected[1],generation="29"),projected)
        self.assertNotIn("multipan",ZB)

    def test_direct_unchanged(self):
        rows = [RADIO,ZB]
        with patch.object(mp,"document",return_value={}):
            self.assertIs(mp.project(rows),rows)

    def test_peer_binding(self):
        with patch.object(mp,"document",return_value=CFG), patch.object(mp,"proof",return_value=PROOF), \
                patch.object(discovery,"scan",return_value=[RADIO]), patch.object(network,"stable_port",return_value=DEVICE):
            self.assertTrue(mp.verify_peer(899,[mp.AGENT,mp.OT_URL],DEVICE))
            self.assertFalse(mp.verify_peer(899,[mp.AGENT,mp.ZB_URL],DEVICE))
            self.assertFalse(mp.verify_peer(899,[mp.AGENT,mp.OT_URL,mp.OT_URL],DEVICE))
            self.assertFalse(mp.verify_peer(898,[mp.AGENT,mp.OT_URL],DEVICE))
            self.assertFalse(mp.verify_peer(899,["/other/otbr-agent",mp.OT_URL],DEVICE))
            self.assertFalse(mp.verify_peer(899,[mp.AGENT,mp.OT_URL],DEVICE+"x"))

    def test_stale_generation_not_ready(self):
        with patch.object(mp,"document",return_value=CFG), patch.object(mp,"proof",return_value=PROOF):
            self.assertEqual(mp.project([dict(RADIO,generation="29"),ZB])[1]["issue"],"busy")

    def test_bad_profiles(self):
        for edit in [dict(mode="zigbee"), dict(baud=True), dict(baud=230400), dict(flow=True),
                     dict(serial=DEVICE+"?iid=1"), dict(lan="lo"), dict(id="1"),dict(other=1)]:
            with self.subTest(edit=edit), self.assertRaises(ValueError):
                mp.validate(dict(CFG,**edit))
        self.assertEqual(mp.validate(CFG),CFG)

    def test_bridge_ownership_and_ipv6(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            bridge = root/"br-sa"
            (bridge/"bridge").mkdir(parents=True)
            (bridge/"brif").mkdir()
            (bridge/"ifalias").write_text("sa02m-bridge-v1")
            for p in ("eth0","eth1"):
                (root/p).mkdir()
                (root/p/"master").symlink_to(bridge)
                (bridge/"brif"/p).symlink_to(root/p)
            table = root/"if_inet6"
            table.write_text("fe800000000000000102030405060708 02 40 20 80 br-sa\n")
            mp.validate_lan("br-sa",root,table)
            with self.assertRaises(ValueError):
                mp.validate_lan("eth0",root,table)
            (bridge/"ifalias").write_text("foreign")
            with self.assertRaises(ValueError):
                mp.validate_lan("br-sa",root,table)
            (bridge/"ifalias").write_text("sa02m-bridge-v1")
            table.write_text("fe800000000000000102030405060708 02 40 20 c0 br-sa\n")
            with self.assertRaises(ValueError):
                mp.validate_lan("br-sa",root,table)


class Commission(unittest.TestCase):
    def setUp(self):
        self.stack = ExitStack()
        self.addCleanup(self.stack.close)
        def stub(module,key,value):
            return self.stack.enter_context(patch.object(module,key,return_value=value))
        stub(ctl,"guard",nullcontext())
        self.active = stub(ctl,"active",False)
        self.current = stub(ctl,"current",None)
        self.commit = stub(ctl,"commit",None)
        self.panel = stub(ctl,"panel",PANEL)
        stub(ctl,"validate_lan",None)
        self.deps = stub(ctl,"dependencies",(True,True))
        stub(ctl.grp,"getgrnam",Mock(gr_gid=123))
        stub(discovery,"scan",[RADIO,ZB])
        stub(network,"stable_port",DEVICE)
        self.req = dict(action="configure",generation="28",**CFG)
        del self.req["serial"]

    def submit(self,**edit):
        return ctl.invoke(json.dumps(dict(self.req,**edit)).encode())

    def test_configure(self):
        self.assertTrue(self.submit()["ok"])
        self.commit.assert_called_once_with(CFG,123)

    def test_busy(self):
        self.active.return_value=True
        self.assertEqual(self.submit()["error"],"busy")
        self.active.return_value=False
        self.panel.return_value=dict(PANEL,selected=ZB["id"])
        self.assertEqual(self.submit()["error"],"busy")
        self.panel.return_value=dict(PANEL,selected=mp.virtual_id(UID))
        self.assertEqual(self.submit()["error"],"busy")
        self.commit.assert_not_called()

    def test_remove(self):
        self.current.return_value=CFG
        self.assertTrue(ctl.command(dict(action="remove",id=UID))["ok"])
        self.commit.assert_called_once_with(None,None)

    def test_guards(self):
        self.assertFalse(ctl.invoke(b'{"action":"remove","action":"status"}')["ok"])
        self.assertEqual(self.submit(generation="29")["error"],"identity")
        self.assertEqual(self.submit(serial=DEVICE)["error"],"invalid")
        self.assertEqual(self.submit(flow=True)["error"],"invalid")
        self.deps.return_value=True,False
        self.assertEqual(self.submit()["error"],"dependencies")
        self.current.return_value=dict(CFG,id="c"*16)
        self.assertEqual(self.submit()["error"],"conflict")
        self.commit.assert_not_called()


class Supervision(unittest.TestCase):
    def test_raw_relay(self):
        with ExitStack() as stack:
            relay = host.Relay(stack,os.getegid())
            ports=[stack.enter_context(open(p,"r+b",buffering=0)) for p in relay.names]
            for i in range(24):
                blob = bytes(range(256)) + bytes([i])
                ports[i%2].write(blob)
                relay.pump(.2)
                relay.pump(.2)
                self.assertTrue(select.select([ports[1-i%2]], [], [], .5)[0])
                self.assertEqual(ports[1-i%2].read(len(blob)),blob)

    def test_configuration(self):
        commands=host.programs("br-sa","/dev/pts/1")
        self.assertIn(mp.ZB_URL,commands[2][0])
        self.assertIn(mp.OT_URL,commands[3][0])
        self.assertIn("br-sa",commands[3][0])
        self.assertIn("--auto-attach=0",commands[3][0])
        template="{{ .device }} {{ .baudrate }} {{ .flow_control }} {{ .cpcd_trace }}"
        self.assertEqual(host.config(template,CFG),DEVICE+" 115200 false false")
        with self.assertRaises(ValueError):
            host.config(template+" {{ .path }}",CFG)

    def test_dead_and_timed_out(self):
        exited=Mock()
        exited.poll.return_value=1
        with self.assertRaises(ValueError):
            host.wait_socket(None,[exited],Mock(),Mock())
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                host.wait_socket(Path(folder)/"missing",[],Mock(),Mock(),timeout=0)
            self.assertFalse(host.verified(Path(folder)))


class LocalOwnership(unittest.TestCase):
    def test_atomic_marker_and_mode(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            marker=host.publish_tunnel(11,os.getegid(),root)
            self.assertEqual(marker.read_text(),"11")
            self.assertEqual(marker.stat().st_mode&0o777,0o640)
            self.assertEqual(marker.stat().st_gid,os.getegid())
            inode=marker.stat().st_ino
            with patch.object(Path,"replace",side_effect=OSError),self.assertRaises(OSError):
                host.publish_tunnel(12,os.getegid(),root)
            self.assertEqual(list(root.iterdir()),[marker])
            self.assertEqual(marker.stat().st_ino,inode)
            self.assertEqual(marker.read_text(),"11")

    def test_tunnel_requires_live_owner_and_unmodified_index(self):
        process=Mock(pid=212)
        process.poll.return_value=None
        for index,owned in (([9,14],True),([9,9],False)):
            with patch.object(host.socket,"if_nametoindex",side_effect=index), \
                    patch.object(host,"owns_tun",return_value=owned), \
                    patch.object(host.os,"open") as opening,self.assertRaises(ValueError):
                host.tunnel_ipv6(process)
            opening.assert_not_called()
        with self.assertRaises(ValueError):
            host.tunnel_ipv6(process,"eth0")

    def test_cleanup_rejects_unrelated_paths(self):
        for doc in ({"/run/foreign":[1,2]}, {str(host.OT_SOCKET):[-1,3]}, {str(host.OT_SOCKET):[True,1]}):
            with patch.object(host,"document",return_value=doc),patch.object(host,"cleanup_sockets") as drop, \
                    self.assertRaises(ValueError):
                host.cleanup_after_kill()
            drop.assert_not_called()

    def test_cleanup_never_removes_listener_or_replacement(self):
        import stat
        info=Mock(st_dev=9,st_ino=33,st_uid=0,st_mode=stat.S_IFSOCK)
        active="0: 2 0 00010000 0001 01 76 /run/openthread-wpan0.sock"
        for inode,data,remove in ((33,active,False),(34,"",False),(33,"",True)):
            with patch.object(Path,"lstat",return_value=info),patch.object(Path,"read_text",return_value=data), \
                    patch.object(Path,"unlink") as delete:
                host.cleanup_sockets({host.OT_SOCKET:(9,inode)})
                self.assertEqual(delete.called,remove)

    def test_listener_match_ignores_simultaneous_client(self):
        import stat
        path=host.MDNS_SOCKET
        info=Mock(st_dev=9,st_ino=33,st_uid=0,st_mode=stat.S_IFSOCK)
        details=f"0: 2 0 00010000 0001 01 76 {path}\n0: 2 0 00000000 0001 03 77 {path}"
        with patch.object(Path,"lstat",return_value=info),patch.object(Path,"read_text",return_value=details), \
                patch.object(Path,"iterdir",return_value=[Path("/proc/500/fd/1")]), \
                patch.object(os,"readlink",return_value="socket:[76]"):
            self.assertEqual(host.owned_socket(path,500),(9,33))
            with patch.object(os,"readlink",return_value="socket:[77]"),self.assertRaises(ValueError):
                host.owned_socket(path,501)
