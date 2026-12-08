from __future__ import annotations

import copy
from contextlib import nullcontext
import unittest
import uuid
from types import SimpleNamespace

from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.common import constants as C
from sa02m_alice.home.dali_zones import Zones, ON, LEVEL
from sa02m_alice.home.dispatcher import Dispatcher
from sa02m_alice.home.ledger import Ledger
from dali_home_peer import HomeLighting
from dali_runtime import SimSession
from dali_owner import VerifiedBackend
from sa02m_dali_engine import DaliEngine, NotAdmitted

ROOMS = [{"id":"hall","name":"Прихожая"},{"id":"living","name":"Гостиная"}]
DOC = {"rooms":ROOMS,"devices":[{"id":"legacy_lamp","name":"Лампа",
    "type":"devices.types.light","capabilities":[{"type":ON,"parameters":{"instance":"on"},
    "mqtt":"/devices/mr-test/controls/do_1"}],"properties":[]}]}
SPEC = (("z1",1,7),("z2",2,7))
ZONES = [{"light":"z1","name":"Вход","room_id":"hall","default_on_percent":57},
         {"light":"z2","name":"Гостиная — свет","room_id":"living","default_on_percent":50}]


class Adapter:
    def features(self): return {"snapshot":1,"commands":1}
    def consistent_read(self): return nullcontext()
    def scenarios(self): return None
    def revision(self): return "c"*64
    def catalog(self, kind): return copy.deepcopy(DOC.get(kind,[]))


class Stack(unittest.TestCase):
    def setUp(self):
        self.mono = 5.
        self.wall = 100.
        self.link = True
        self.power = True
        self.requests = []
        self.mqtt = []
        self.s = SimSession([(1,7),(2,7)])
        self.engine = VerifiedBackend(self.s,DaliEngine(self.s,self.s),SPEC)
        self.native = HomeLighting(SimpleNamespace(serial=235123456,lights=SPEC),self.engine,ZONES,
            clock=lambda:self.mono,wall=lambda:self.wall,live=lambda:self.power)
        self.zones = Zones(request=self.transport,clock=lambda:self.wall)
        self.board = DeviceRegistry(copy.deepcopy(DOC), profile=C.PROFILE_CLOUD, clock=lambda:self.wall)
        self.ledger = Ledger(":memory:",clock=lambda:self.wall,monotonic=lambda:self.mono)
        self.addCleanup(self.ledger.close)
        self.dispatcher = Dispatcher("SA-test",self.board,lambda *p:self.mqtt.append(p),self.ledger,Adapter(),
            clock=lambda:self.wall,monotonic=lambda:self.mono,dali_zones=self.zones)

    def transport(self, req, timeout):
        self.requests.append((req,timeout))
        if not self.link:
            raise TimeoutError()
        return self.native(req)

    def devices(self):
        status,result = self.dispatcher.request("GET","/snapshot")
        self.assertEqual(status,200)
        return {r["name"]:r for r in result["devices"]}

    def body(self, value=67, on=False, room="Вход"):
        status, reply = self.dispatcher.request("POST","/lease",body={})
        self.assertEqual(status,200)
        return {"command_id":str(uuid.uuid4()),"lease_id":reply["lease"]["lease_id"],"operation":"device.control",
                "target":{"device_id":self.devices()[room]["id"]},"value":value,
                "capability":{"type":ON if on else LEVEL,"instance":"on" if on else "brightness"}}

    def send(self, body):
        status,r = self.dispatcher.request("POST","/commands",body=body)
        self.assertIn(status,(200,202))
        return r["receipt"]

    def activate(self, light="z1"):
        self.native.qualify(light)
        self.native.arm(self.mono+59)

    def test_cards_reuse_existing_contract_and_keep_native_lamp(self):
        rows = self.devices()
        self.assertEqual(set(rows),{"Лампа","Вход","Гостиная — свет"})
        z=rows["Вход"]
        self.assertEqual((z["room_id"],z["type"],z["kind"],z["online"]),("hall","devices.types.light","light",False))
        self.assertEqual(z["capabilities"][1]["parameters"]["range"],{"min":0,"max":100,"precision":1})
        self.assertEqual(z["capabilities"][1]["parameters"]["unit"],"unit.percent")
        self.assertEqual([a["can_control"] for a in z["capabilities"]],[False,False])
        self.assertEqual(self.dispatcher.request("GET","/devices")[0],200)
        self.assertFalse(self.s.count)

    def test_qualified_only_still_no_write(self):
        self.native.qualify("z1")
        self.assertTrue(self.devices()["Вход"]["online"])
        self.assertEqual(self.send(self.body())["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_true_model_command_receipt_and_other_zone_untouched(self):
        self.activate()
        body=self.body()
        row=self.send(body)
        self.assertEqual((row["status"],row["confirmation"],row["physical_confirmation"]),
                         ("observed","dali_readback",False))
        self.assertEqual(self.devices()["Вход"]["capabilities"][1]["value"],67)
        self.assertIsNone(self.devices()["Гостиная — свет"]["capabilities"][1]["value"])
        self.assertFalse(self.mqtt)
        self.assertEqual(self.s.count,3)
        self.assertEqual(self.send(body),row)
        self.assertEqual(self.s.count,3)

    def test_power_recalls_last_observed_nonzero(self):
        self.activate()
        first=self.devices()["Вход"]["capabilities"][1]["value"]
        self.assertEqual(self.send(self.body(False,on=True))["status"],"observed")
        self.assertEqual(self.devices()["Вход"]["capabilities"][1]["value"],0)
        self.assertEqual(self.send(self.body(True,on=True))["status"],"observed")
        self.assertEqual(self.devices()["Вход"]["capabilities"][1]["value"],first)

    def test_auth_expiration_and_loss_return_no_control(self):
        self.activate()
        body=self.body()
        self.power=False
        self.assertEqual(self.send(body)["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_link_lost_keeps_cached_card_but_cannot_command(self):
        self.activate()
        body=self.body()
        self.link=False
        row=self.devices()["Вход"]
        self.assertFalse(row["online"])
        self.assertEqual(row["capabilities"][1]["quality"],"cached")
        self.assertFalse(row["capabilities"][1]["can_control"])
        self.assertEqual(self.send(body)["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_rejects_invalid_brightness_downstream_no_frame(self):
        self.activate()
        for val in (-1,101,True,9.5,"50"):
            self.assertEqual(self.send(self.body(val))["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_expired_live_projection_cannot_be_rescued_by_mqtt(self):
        self.activate()
        z=self.devices()["Вход"]
        self.wall+=61
        self.mono+=61
        self.dispatcher.note_mqtt(f"/devices/{z['id']}/controls/uptime_s","60")
        self.assertEqual(self.send(self.body())["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_timeout_not_retried_by_board_receipt(self):
        self.activate()
        body=self.body()
        called=[]
        def lose_reply(req, timeout):
            if req["op"]=="set":
                called.append(1)
                self.native(req)
                raise TimeoutError()
            return self.native(req)
        self.zones.request=lose_reply
        first=self.send(body)
        self.assertEqual(first["status"],"outcome_unknown")
        self.assertEqual(self.send(body),first)
        self.assertEqual(called,[1])
        self.assertEqual(self.s.count,3)

    def test_board_refuses_unexpected_receipt_value(self):
        self.activate()
        self.zones.request=lambda r,t: {"status":"observed","observed":2} if r["op"]=="set" else self.native(r)
        self.assertEqual(self.send(self.body(90))["status"],"outcome_unknown")
        self.assertEqual(self.s.count,1)

    def test_disarm_is_checked_again_by_actuator(self):
        self.activate()
        orig=self.engine.set_level_guarded
        def revoke(bus,addr,level,gate):
            self.native.disarmed.set()
            return orig(bus,addr,level,gate)
        self.engine.set_level_guarded=revoke
        self.assertEqual(self.send(self.body())["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_device_ids_change_for_different_gateway_not_rename_or_room(self):
        first=next(iter(self.native.rows))
        second=HomeLighting(SimpleNamespace(serial=235123457,lights=SPEC),self.engine,ZONES)
        self.assertNotEqual(first,next(iter(second.rows)))
        renamed=copy.deepcopy(ZONES)
        renamed[0]["name"]="Другой свет"
        renamed[0]["room_id"]="living"
        same=HomeLighting(SimpleNamespace(serial=235123456,lights=SPEC),self.engine,renamed)
        self.assertEqual(first,next(iter(same.rows)))

    def test_board_lease_does_not_cross_rearm(self):
        self.activate()
        old=self.body()
        self.native.disarm()
        self.native.arm(self.mono+59)
        self.assertEqual(self.send(old)["status"],"rejected")
        self.assertEqual(self.s.count,1)
        self.assertEqual(self.send(self.body())["status"],"observed")
        self.assertEqual(self.s.count,3)

    def test_native_rejects_rearm_between_admission_and_transport(self):
        self.activate()
        body=self.body()
        def rearm_before_delivery(req, timeout):
            if req["op"]=="set":
                self.native.disarm()
                self.native.arm(self.mono+59)
            return self.native(req)
        self.zones.request=rearm_before_delivery
        self.assertEqual(self.send(body)["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_no_arm_tokens_in_public_snapshot(self):
        self.activate()
        import json
        document=json.dumps(self.devices())
        self.assertNotIn("arm_token",document)
        self.assertNotIn(self.native.arm_token,document)
        self.assertNotIn(next(iter(self.zones.tokens.values())),document)

    def test_requalification_does_not_revive_stale_lease(self):
        self.native.qualify("z1")
        self.mono+=40
        self.wall+=40
        self.native.arm(self.mono+59)
        old=self.body()
        self.mono+=21
        self.wall+=21
        self.assertFalse(self.devices()["Вход"]["capabilities"][0]["can_control"])
        self.native.qualify("z1")
        self.assertEqual(self.send(old)["status"],"rejected")
        self.assertEqual(self.s.count,2)
        self.assertEqual(self.send(self.body())["status"],"observed")
        self.assertEqual(self.s.count,4)

    def test_after_queue_capacity_exhaustion_state_remains_readable_not_writable(self):
        self.activate()
        for p in range(7,14):
            self.assertEqual(self.send(self.body(p))["status"],"observed")
        row=self.devices()["Вход"]["capabilities"][1]
        self.assertEqual(row["quality"],"live")
        self.assertFalse(row["can_control"])
        self.assertEqual(self.s.count,15)
        self.assertEqual(self.send(self.body(25))["status"],"rejected")
        self.assertEqual(self.s.count,15)

    def test_queued_command_cannot_start_after_absolute_deadline(self):
        self.activate()
        body=self.body()
        queue=[]
        def stuck(req, timeout):
            if req["op"]=="set":
                queue.append(req)
                raise TimeoutError()
            return self.native(req)
        self.zones.request=stuck
        self.assertEqual(self.send(body)["status"],"outcome_unknown")
        self.mono+=9
        self.wall+=9
        self.assertEqual(self.native(queue[0])["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_deadline_is_rechecked_in_actual_engine(self):
        self.activate()
        orig=self.engine.set_level_guarded
        def delay(bus,addr,level,gate):
            self.mono+=6
            self.wall+=6
            return orig(bus,addr,level,gate)
        self.engine.set_level_guarded=delay
        self.assertEqual(self.send(self.body())["status"],"rejected")
        self.assertEqual(self.s.count,1)

    def test_readiness_not_transferred_across_buses(self):
        self.activate()
        self.assertEqual(self.send(self.body(room="Гостиная — свет"))["status"],"rejected")
        self.assertEqual(self.s.count,1)

if __name__ == "__main__":
    unittest.main()
