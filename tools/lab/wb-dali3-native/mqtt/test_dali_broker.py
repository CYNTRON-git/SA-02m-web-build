"""Actual loopback Mosquitto with three ACL roles + inert backend, never a serial port."""
import json
import threading
import time
import unittest

from acl_broker import IsolatedBroker, broker_binary
from dali_mqtt import DaliMqttService, Light, PahoBridge
from test_dali_mqtt import InertBackend, NativeError, encode

try:
    import paho.mqtt.client as mqtt
except ImportError:
    mqtt = None


class Observer:
    def __init__(self, client, port, topics):
        self.c, self.messages = client, []
        self.cv, self.up = threading.Condition(), threading.Event()
        self.acks = {}
        client.on_publish = self._publish_ack
        client.on_connect = lambda c, u, f, r, p: c.subscribe([(t, 0) for t in topics]) if not r.is_failure else None
        client.on_subscribe = lambda *_args: self.up.set()
        client.on_message = self._message
        client.connect("127.0.0.1", port, clean_start=True)
        client.loop_start()
        if not self.up.wait(3.0):
            self.close()
            raise RuntimeError("operator/observer broker subscription failed")

    def _publish_ack(self, c, u, mid, reason, properties):
        with self.cv:
            self.acks[mid] = reason.value
            self.cv.notify_all()

    def _message(self, c, u, msg):
        with self.cv:
            self.messages.append((msg.topic, msg.payload, msg.retain))
            self.cv.notify_all()

    def mark(self):
        with self.cv:
            return len(self.messages)

    def has(self, topic, pred, mark=0, wait=3):
        with self.cv:
            end = time.monotonic() + wait
            while True:
                for t,p,r in self.messages[mark:]:
                    if t == topic and pred(p):
                        return p, r
                left = end-time.monotonic()
                if left<=0:
                    return None
                self.cv.wait(left)

    def publish(self, topic, data, *, retain=False):
        if not isinstance(data,(bytes,str)):
            data=encode(data)
        # Wait for the publisher-side protocol acknowledgement, *not* driver action.
        result=self.c.publish(topic,data,qos=1,retain=retain)
        result.wait_for_publish(2)
        if not result.is_published():
            raise RuntimeError("test publish not accepted by local network client")
        with self.cv:
            if not self.cv.wait_for(lambda: result.mid in self.acks, timeout=1):
                raise RuntimeError("test publisher did not receive a broker PUBACK")
            return self.acks.pop(result.mid)

    def close(self):
        self.c.disconnect()
        self.c.loop_stop()


@unittest.skipUnless(mqtt and broker_binary(), "explicit MQTT5/Paho2 and Mosquitto stand required")
class BrokerChecks(unittest.TestCase):
    def setUp(self):
        self.env=IsolatedBroker(["work_light"])
        self.env.__enter__(); self.addCleanup(self.env.__exit__,None,None,None)
        self.b=InertBackend()
        self.s=DaliMqttService(self.b,[Light("work_light",1,0)],enable_commands=True,trusted_error_type=NativeError)
        self.prefix=self.s.topic("work_light","")
        self.base="/devices/work_light/controls/level"
        self.op=Observer(self.env.client("operator"),self.env.port,
                         [self.prefix+"reply",self.prefix+"observation",self.base,self.base+"/meta/error"])
        self.addCleanup(self.op.close)
        self.view=Observer(self.env.client("viewer"),self.env.port,
                           [self.prefix+"reply",self.prefix+"observation",self.base,self.base+"/meta/error"])
        self.addCleanup(self.view.close)
        self.daemon=self.bridge=None

    def start(self, attest=True, *, v5=True, fresh=True):
        self.daemon=self.env.client("daemon",v5=v5)
        self.bridge=PahoBridge(self.s,self.daemon,command_acl_verified=attest)
        self.bridge.start()
        self.daemon.connect("127.0.0.1",self.env.port,**({"clean_start":fresh} if v5 else {}))
        self.daemon.loop_start()
        self.addCleanup(self.end_bridge)
        self.assertTrue(self.bridge.ready.wait(3),"driver did not reach validated readiness")

    def end_bridge(self):
        if self.bridge is not None:
            self.assertTrue(self.bridge.stop(2))
        if self.daemon is not None:
            self.daemon.disconnect();self.daemon.loop_stop()
        self.bridge=self.daemon=None

    def expect(self, observer, status, label, mark=0):
        pair=observer.has(self.prefix+"reply",
                          lambda b: json.loads(b).get("id")==label and json.loads(b).get("status")==status,mark)
        self.assertIsNotNone(pair,status)
        self.assertFalse(pair[1],"replies must not be stored for future subscribers")
        return json.loads(pair[0])

    def challenge(self, value=13, label="command01"):
        mark=self.op.mark()
        self.op.publish(self.prefix+"prepare",{"id":label,"level":value})
        reply=self.expect(self.op,"challenge",label,mark)
        return {key:reply[key] for key in ("id","level","nonce","epoch")}

    def test_exact_address_confirmed_refresh_and_wire_dedup(self):
        self.start()
        self.assertFalse(self.b.calls)
        self.assertTrue(self.bridge.refresh("work_light"))
        self.assertIsNotNone(self.view.has(self.base,lambda b:b==b"23"))
        self.assertTrue(self.bridge.arm())
        g=self.challenge(254)
        self.op.publish(self.prefix+"commit",g)
        self.expect(self.op,"accepted",g["id"])
        self.expect(self.op,"confirmed",g["id"])
        self.assertIsNotNone(self.view.has(self.base,lambda b:b==b"254"))
        obs=self.view.has(self.prefix+"observation",lambda b:json.loads(b).get("level")==254)
        self.assertIsNotNone(obs)
        self.assertEqual(json.loads(obs[0])["epoch"],g["epoch"])
        self.op.publish(self.prefix+"commit",g)
        self.expect(self.op,"invalid_grant",g["id"])
        self.assertEqual(self.b.calls,[("query",1,0),("set",1,0,254)])
        # A late state reader may receive historical display scalar; not a new observation.
        late=Observer(self.env.client("viewer"),self.env.port,[self.base,self.prefix+"observation"])
        self.addCleanup(late.close)
        self.assertEqual(late.has(self.base,lambda b:b==b"254"),(b"254",True))
        self.assertIsNone(late.has(self.prefix+"observation",lambda b:True,wait=.10))

    def test_forbidden_principals_cannot_publish_or_capture_grant(self):
        self.start()
        self.assertTrue(self.bridge.arm())
        g=self.challenge(33)
        self.assertIsNone(self.view.has(self.prefix+"reply",lambda _p:True,wait=.12))
        # MQTT 5 PUBACK 0x87 = Not authorized. Also independently inspect
        # absence at viewer/backend, since publisher ACK alone is not device evidence.
        self.assertEqual(self.view.publish(self.prefix+"commit",g),0x87)
        self.assertEqual(self.op.publish(self.base,b"199",retain=True),0x87)
        self.assertEqual(self.op.publish(self.prefix+"observation",{"quality":"observed","level":199}),0x87)
        self.assertIsNone(self.view.has(self.base,lambda b:b==b"199",wait=.12))
        self.assertIsNone(self.view.has(self.prefix+"observation",lambda b:json.loads(b).get("level")==199,wait=.10))
        self.assertFalse(self.b.calls)
        self.op.publish(self.prefix+"commit",g)
        self.expect(self.op,"confirmed",g["id"])
        self.assertEqual(self.b.calls,[("set",1,0,33)])

    def test_live_and_stored_retained_requests_do_not_actuate(self):
        key="command_store"
        self.op.publish(self.prefix+"prepare",{"id":key,"level":6},retain=True)
        self.start()
        self.assertTrue(self.bridge.arm())
        reply=self.op.has(self.prefix+"reply",lambda b:json.loads(b).get("id")==key,wait=.12)
        self.assertIsNone(reply,"RH=2: existing retained prepare must stay out")
        label="command_ret"
        self.op.publish(self.prefix+"prepare",{"id":label,"level":6},retain=True)
        self.assertIsNone(self.op.has(self.prefix+"reply",lambda b:json.loads(b).get("id")==label,wait=.12))
        g=self.challenge(90)
        mark=self.op.mark()
        # RAP=1: even a fresh, valid challenge cannot be committed with PUBLISH RETAIN.
        self.op.publish(self.prefix+"commit",g,retain=True)
        self.assertIsNone(self.op.has(self.prefix+"reply",lambda b:json.loads(b).get("id")==g["id"],mark,wait=.12))
        self.assertFalse(self.b.calls)
        self.op.publish(self.prefix+"commit",g,retain=False)
        self.expect(self.op,"confirmed",g["id"],mark)
        self.assertEqual(self.b.calls,[("set",1,0,90)])
        # Stored copies still exist on the command topics; after reboot, none replay.
        self.end_bridge(); self.start(); self.assertTrue(self.bridge.arm())
        time.sleep(.12)
        self.assertEqual(self.b.calls,[("set",1,0,90)])

    def test_reconnect_require_new_local_arm_and_new_nonce(self):
        self.start();self.assertTrue(self.bridge.arm())
        g=self.challenge()
        self.daemon.disconnect();self.daemon.loop_stop()
        # Paho 2.1 loop_start allocates a fresh wake socketpair on every call.
        self.daemon._reset_sockets(sockpair_only=True)
        self.assertFalse(self.bridge.ready.is_set())
        self.daemon.connect("127.0.0.1",self.env.port,clean_start=True)
        self.daemon.loop_start()
        self.assertTrue(self.bridge.ready.wait(3))
        self.op.publish(self.prefix+"commit",g)
        refusal=self.expect(self.op,"not_armed",g["id"])
        self.assertNotEqual(refusal["epoch"],g["epoch"])
        self.assertTrue(self.bridge.arm())
        self.op.publish(self.prefix+"commit",g)
        self.expect(self.op,"invalid_grant",g["id"])
        self.assertFalse(self.b.calls)

    def test_mqtt3_unclean_or_missing_acl_attestation_are_read_only(self):
        for v5,fresh,attest in ((False,True,True),(True,False,True),(True,True,False)):
            with self.subTest(v5=v5,fresh=fresh,attest=attest):
                self.start(attest,v5=v5,fresh=fresh)
                self.assertFalse(self.bridge.arm())
                self.assertTrue(self.bridge.refresh("work_light"))
                self.assertIsNotNone(self.view.has(self.base,lambda b:b==b"23"))
                self.end_bridge()
        self.assertFalse(any(c[0]=="set" for c in self.b.calls))

    def test_full_192_point_table_uses_all_subacks_and_last_mapping(self):
        names=[f"lamp_{bus}_{addr}" for bus in (1,2,3) for addr in range(64)]
        with IsolatedBroker(names) as local:
            backend=InertBackend()
            s=DaliMqttService(backend,[Light(f"lamp_{bus}_{addr}",bus,addr)
                              for bus in (1,2,3) for addr in range(64)],enable_commands=True)
            client=local.client("daemon")
            b=PahoBridge(s,client,command_acl_verified=True)
            b.start()
            op=Observer(local.client("operator"),local.port,[s.topic(names[-1],"reply")])
            try:
                client.connect("127.0.0.1",local.port,clean_start=True)
                client.loop_start()
                self.assertTrue(b.ready.wait(6))
                self.assertTrue(b.arm())
                op.publish(s.topic(names[-1],"prepare"),{"id":"fullrange01","level":4})
                res=op.has(s.topic(names[-1],"reply"),lambda p:json.loads(p).get("status")=="challenge")
                self.assertIsNotNone(res)
                g=json.loads(res[0])
                op.publish(s.topic(names[-1],"commit"),{k:g[k] for k in ("id","level","epoch","nonce")})
                self.assertIsNotNone(op.has(s.topic(names[-1],"reply"),lambda p:json.loads(p).get("status")=="confirmed"))
                self.assertEqual(backend.calls,[("set",3,63,4)])
            finally:
                b.stop(); client.disconnect(); client.loop_stop(); op.close()

    def test_anonymous_login_fails_and_legacy_on_never_actuates(self):
        anonymous=self.env.client(None)
        refused=threading.Event()
        anonymous.on_connect=lambda c,u,f,r,p:refused.set() if r.is_failure else None
        anonymous.connect("127.0.0.1",self.env.port,clean_start=True);anonymous.loop_start()
        try:
            self.assertTrue(refused.wait(2))
            self.assertFalse(anonymous.is_connected())
        finally:
            anonymous.disconnect();anonymous.loop_stop()
        self.start();self.assertTrue(self.bridge.arm())
        self.op.publish(self.base+"/on",b"96")
        self.op.publish(self.prefix+"arm",b"1")
        self.op.publish(self.s.topic("unknown","prepare"),{"id":"command_x","level":42})
        time.sleep(.1)
        self.assertFalse(self.b.calls)


if __name__=="__main__":
    unittest.main()
