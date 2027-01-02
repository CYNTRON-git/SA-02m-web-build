"""Private Home API → Matter projection. Real registry, ledger and command dispatcher."""
import copy
import http.client
import os
import socket
import tempfile
import threading
import json
import struct
import sys
import unittest
import uuid
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import patch

OPT = Path(__file__).resolve().parents[2] / "opt"
for directory in ("sa02m-alice", "sa02m-alice/tests", "sa02m-devices", "sa02m-rules", "sa02m-export"):
    sys.path.insert(0, str(OPT / directory))

import control
import test_home_api as home_fixture
from sa02m_alice.home import matter_export as export
from sa02m_alice.home import server
from sa02m_alice.home.contract import APIError


class RealProjection(unittest.TestCase):
    def setUp(self):
        self.fix = home_fixture.HomeTest()
        self.fix.setUp()
        self.addCleanup(self.fix.tearDown)
        self.doc = copy.deepcopy(home_fixture.DOC)
        self.fix.adapter.consistent_read = nullcontext
        self.fix.adapter.catalog = lambda key: self.doc[key]
        self.api = self.fix.api
        self.raw = self.doc["devices"]
        self.topic = home_fixture.TOPIC
        self.calls = []
        self.snapshot = self.read()
        self.key = self.snapshot["devices"][0]["key"]

    def read(self):
        status, result = export.handle(self.api, {"op":"snapshot"})
        self.assertEqual(status, 200)
        return result

    def request(self, **change):
        lease = self.api.request("POST", "/lease")[1]["lease"]["lease_id"]
        fields = dict(op="write", command_id=str(uuid.uuid4()), lease_id=lease,
                      values={"power":True}, key=self.key, revision=self.snapshot["revision"])
        fields.update(change)
        return fields

    def test_only_safe_fields_leave_registry(self):
        self.assertEqual(self.snapshot["devices"], [
            dict(key=self.key, name="Light", kind="light", online=True, values={"power":False})])
        self.assertRegex(self.key, r"^[a-f0-9]{24}$")
        self.assertNotIn(self.topic, json.dumps(self.snapshot))
        self.assertNotIn("command_id", json.dumps(self.snapshot))

    def test_duplicate_identity_unsupported_and_matter_input_are_excluded(self):
        original = copy.deepcopy(self.raw[0])
        self.raw.append(original)
        self.assertFalse(self.read()["devices"])
        self.raw.pop()
        for source in ("/devices/mt_f0969ff1410138ab_1/controls/power", "/other/state"):
            self.raw[0]["capabilities"][0]["mqtt"] = source
            self.assertFalse(self.read()["devices"])
        self.raw[0] = copy.deepcopy(original)
        self.raw[0]["properties"].append(dict(type="devices.properties.event",
            parameters={"instance":"open"}, mqtt="/devices/mt_f0969ff1410138ab_1/controls/power"))
        self.assertFalse(self.read()["devices"])

    def test_binding_change_invalidates_old_key_rename_does_not(self):
        self.raw[0]["name"] = "Другой свет"
        self.fix.registry.reload(self.doc)
        self.assertEqual(self.read()["devices"][0]["key"], self.key)
        self.raw[0]["capabilities"][0]["mqtt"] = "/devices/other/controls/onoff"
        self.fix.registry.reload(self.doc)
        self.assertNotEqual(self.read()["devices"][0]["key"], self.key)
        with self.assertRaisesRegex(APIError, "binding_changed"):
            export.handle(self.api, self.request())
        self.assertFalse(self.fix.sent)

    def test_missing_readonly_or_ambiguous_source_is_not_controllable(self):
        self.raw[0]["capabilities"][0]["writable"] = False
        self.fix.registry.reload(self.doc)
        self.assertFalse(self.read()["devices"])
        self.raw[0] = copy.deepcopy(home_fixture.DOC["devices"][0])
        self.raw[0]["capabilities"] *= 2
        self.fix.registry.reload(self.doc)
        self.assertFalse(self.read()["devices"])

    def test_stale_retained_or_disconnected_values_do_not_authorize(self):
        self.api.note_mqtt(self.topic, "1", retained=True)
        self.assertFalse(self.read()["devices"][0]["online"])
        self.api.note_mqtt(self.topic, "1")
        self.fix.now += 121
        self.assertEqual(self.read()["devices"][0]["values"], {})
        self.api.note_mqtt(self.topic, "1")
        self.api.broker_available = lambda: False
        with self.assertRaisesRegex(APIError, "device_unavailable"):
            export.handle(self.api, self.request())
        self.assertFalse(self.fix.sent)

    def test_strict_write_contract(self):
        for fields in ({"op":"unknown"}, {"revision":"stale"}, {"key":"f"*24},
                       {"values":{"power":1}}, {"values":{"brightness":75}}, {"values":[]},
                       {"values":{"power":True,"brightness":25}}, {"lease_id":str(uuid.uuid4())},
                       {"command_id":"bad"}, {"unrelated":1}):
            with self.subTest(fields=fields), self.assertRaises(APIError):
                export.handle(self.api, self.request(**fields))
        self.assertFalse(self.fix.sent)

    def test_identical_command_id_is_idempotent(self):
        msg = self.request()
        self.assertEqual(export.handle(self.api, msg)[1]["receipt"]["status"], "published")
        self.assertEqual(export.handle(self.api, msg)[1]["receipt"]["status"], "published")
        self.assertEqual(len(self.fix.sent), 1)
        self.api.note_mqtt(self.topic, "1")
        result = export.handle(self.api, msg)[1]["receipt"]
        self.assertEqual(result["status"], "observed")
        self.assertEqual(result["confirmation"], "mqtt_state")
        self.assertEqual(len(self.fix.sent), 1)

    def test_end_to_end_controller_waits_for_matching_observation(self):
        def call(body, _timeout):
            self.calls.append(body)
            if "op" in body:
                return export.handle(self.api, body)[1]
            if body["path"].startswith("/commands/"):
                self.api.note_mqtt(self.topic,"1")
            return self.api.request(body["method"], body["path"], body["query"], body["body"])[1]

        with patch.object(control.time, "sleep"):
            values = control.command(self.key, {"power":True}, self.snapshot["revision"], call=call)
        self.assertEqual(values, {"power":True})
        self.assertEqual(len(self.fix.sent), 1)
        self.assertEqual(len(self.calls), 4)

    def test_real_unix_http_boundary(self):
        folder = "/private/tmp" if sys.platform == "darwin" else "/tmp"
        with tempfile.TemporaryDirectory(dir=folder, prefix="se-") as temp:
            path = str(Path(temp) / "home.sock")
            with server.Server(path,self.api,session_dir=temp) as listener:
                worker = threading.Thread(target=listener.serve_forever, kwargs={"poll_interval": .01})
                worker.start()
                try:
                    class Connection(http.client.HTTPConnection):
                        def connect(self):
                            self.sock=socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
                            self.sock.settimeout(2)
                            self.sock.connect(path)

                    with patch.object(control,"HomeConnection",Connection):
                        if hasattr(socket,"SO_PEERCRED") and os.getuid()==0:
                            self.assertEqual(control.home({"op":"snapshot"}),self.snapshot)
                            result=control.home(control.control_request("POST","/lease"))
                            self.assertIn("lease_id",result["lease"])
                            def through_socket(body,timeout):
                                if body.get("path","").startswith("/commands/"):
                                    self.api.note_mqtt(self.topic,"1")
                                return control.home(body,timeout)
                            actual = control.command(self.key,{"power":True},self.snapshot["revision"],
                                                     call=through_socket)
                            self.assertEqual(actual,{"power":True})
                            self.assertEqual(len(self.fix.sent),1)
                        else:
                            with self.assertRaises(control.Denied):
                                control.home({"op":"snapshot"})
                    con=Connection("localhost")
                    try:
                        con.request("GET","/internal/home/v1/matter")
                        response=con.getresponse()
                        self.assertEqual(response.status,403)
                        self.assertEqual(json.loads(response.read())["error"],"forbidden")
                    finally:
                        con.close()
                finally:
                    listener.shutdown()
                    worker.join(2)
                    self.assertFalse(worker.is_alive())

    def test_unix_peer_must_be_root(self):
        # Cover both peer credentials even outside a Linux container.
        class Peer:
            uid = 65534

            @classmethod
            def getsockopt(cls, *_args):
                return struct.pack("3i", 41, cls.uid, 0)

        class Header:
            def get(self,*args):
                return None

        handler = object.__new__(server.Handler)
        handler.server = type("TestServer", (), {"dispatcher": self.api})()
        handler.command = "POST"
        handler.connection = Peer()
        handler.headers = Header()
        handler.path = "/internal/home/v1/matter"
        handler._body = lambda: {"op":"snapshot"}
        with patch.object(server.socket, "SO_PEERCRED", 17, create=True):
            with self.assertRaisesRegex(APIError, "forbidden"):
                handler._handle()
            Peer.uid = 0
            self.assertEqual(handler._handle()[1], self.snapshot)
            handler.command = "GET"
            with self.assertRaisesRegex(APIError, "forbidden"):
                handler._handle()


class Sensors(unittest.TestCase):
    def test_supported_devices(self):
        for (category, instance), (kind, low, high) in export.PROPERTIES.items():
            typ = "devices.properties."+category
            raw = [dict(id="device",type="devices.types.sensor",
                        properties=[dict(type=typ,parameters={"instance":instance},
                                         mqtt="/devices/fixture/controls/"+instance)])]
            prop = dict(type=typ,instance=instance,value=high,quality="live")
            live = dict(id="device",type=raw[0]["type"],online=True,name="Комната"*12,properties=[prop])
            snap = dict(online=True,controller_id="fixture",devices=[live])
            with self.subTest(kind=kind):
                (_, row), = export.project(snap, raw).values()
                self.assertLessEqual(len(row["name"].encode()), 32)
                self.assertTrue(row["online"])
                self.assertEqual(row["kind"], kind)
                self.assertEqual(row["values"]["value"], high if not isinstance(high,str) else True)
                for bad in (None, float("nan"), float("inf"), "not-a-value", 99999999):
                    prop["value"] = bad
                    (_, offline), = export.project(snap, raw).values()
                    self.assertFalse(offline["online"])
                    self.assertEqual(offline["values"], {})

    def test_dim_level_requires_writable_and_live(self):
        raw = copy.deepcopy(home_fixture.DOC["devices"])
        raw[0]["capabilities"].append(dict(type=export.LEVEL[0],parameters={"instance":"brightness"},
                                          mqtt="/devices/fixture/controls/brightness"))
        items = [dict(type=k,instance=i,writable=True,can_control=True,quality="live",value=v)
                 for (k,i), v in [(export.POWER,True),(export.LEVEL,57)]]
        snap = dict(online=True,controller_id="sa",devices=[
            dict(id="lamp",type=raw[0]["type"],online=True,name="Свет",capabilities=items)])
        (_, point), = export.project(snap,raw).values()
        self.assertEqual(point["kind"], "dimmer")
        self.assertEqual(point["values"], {"power":True,"brightness":57})
        items[1]["quality"] = "cached"
        (_, point), = export.project(snap,raw).values()
        self.assertFalse(point["online"])
        items[1]["writable"] = False
        (_, point), = export.project(snap,raw).values()
        self.assertEqual(point["kind"], "light")
        self.assertNotIn("brightness", point["values"])
