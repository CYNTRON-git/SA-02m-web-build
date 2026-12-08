"""Deterministic tests, no network/ports/broker and no hardware."""
import json
import threading
from types import SimpleNamespace
import unittest

from dali_mqtt import (ARM_SECONDS, MAX_QUEUE, MAX_REQUESTS, DaliMqttService,
                       Light, PahoBridge, _batches)


def encode(obj):
    return json.dumps(obj).encode()


class NativeError(Exception):
    def __init__(self, *, possible=False, code="native_refused", **facts):
        self.actuation_possible = possible
        self.code = code
        self.__dict__.update(facts)


class InertBackend:
    """Reference backend. No file/socket/device I/O. Only own explicitly mapped keys."""
    def __init__(self):
        self.values = {(1, 0): 23, (3, 63): 87}
        self.calls = []
        self.failure = None

    def query(self, bus, address):
        self.calls.append(("query", bus, address))
        if self.failure:
            raise self.failure
        return self.values[(bus, address)]

    def set_level(self, bus, address, level):
        self.calls.append(("set", bus, address, level))
        if self.failure:
            raise self.failure
        self.values[(bus, address)] = level
        return self.values[(bus, address)]

    def set_level_guarded(self, bus, address, level, authorize):
        if not authorize():
            raise NativeError()
        return self.set_level(bus, address, level)


class Sink:
    def __init__(self):
        self.events = []
        self.reject = set()

    def __call__(self, t, p, r):
        self.events.append((t, p, r))
        return t not in self.reject

    def by(self, topic):
        return [(p, retained) for t, p, retained in self.events if t == topic]


class Core(unittest.TestCase):
    def setUp(self):
        self.now = 200
        self.sink, self.b = Sink(), InertBackend()
        self.lights = [Light("work_light", 1, 0), Light("end_light", 3, 63)]
        self.s = DaliMqttService(self.b, self.lights, enable_commands=True, fresh_seconds=3,
                                 clock=lambda: self.now, trusted_error_type=NativeError)
        self.epoch = self.s.connected(self.sink)
        self.assertTrue(self.s.subscription_ready(self.epoch, allow_arm=True))
        self.ident = "work_light"
        self.last = self.s.topic(self.ident, "reply")
        self.base = "/devices/work_light/controls/level"

    def prepare(self, level=10, label="command01", ident=None):
        ident = ident or self.ident
        self.assertTrue(self.s.receive(self.s.topic(ident,"prepare"), encode({"id":label,"level":level})))
        reply = json.loads(self.sink.by(self.s.topic(ident,"reply"))[-1][0])
        self.assertEqual(reply["status"], "challenge")
        return {k: reply[k] for k in ("id", "epoch", "nonce", "level")}

    def commit(self, grant, ident=None, **kw):
        return self.s.receive(self.s.topic(ident or self.ident, "commit"), encode(grant), **kw)

    def test_strict_ids_mapping_and_boundaries(self):
        for bad in ["a/b", "A", "f#","f+", "лампа", "bad__word", "a_b_c_d_e", "x"*49]:
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                Light(bad, 1, 1)
        for bus, addr in [(0,0), (4,1), (True,0), (1,True), (1,64), (3,-1)]:
            with self.subTest(bus=bus,addr=addr), self.assertRaises(ValueError):
                Light("x", bus, addr)
        for lights in ([], self.lights+[Light("new",1,0)], self.lights+[Light("work_light",2,3)],
                       [Light("availability",1,0)]):
            with self.subTest(lights=lights), self.assertRaises(ValueError):
                DaliMqttService(self.b, lights)
        for flag in (1, "true", None):
            with self.subTest(flag=flag), self.assertRaises(ValueError):
                DaliMqttService(self.b,self.lights,enable_commands=flag)
        self.assertEqual(len(self.s.subscriptions),4)

    def test_packet_batches_cover_every_topic_within_negotiated_bound(self):
        topics=[self.s.topic(f"lamp_{n}","prepare") for n in range(192)]
        parts=list(_batches(topics,512))
        self.assertEqual([x for part in parts for x in part],topics)
        self.assertGreater(len(parts),1)
        self.assertTrue(all(8+sum(len(t)+3 for t in part)<=512 for part in parts))
        for bad in (12,None,False,0):
            with self.subTest(bad=bad), self.assertRaises(ValueError):
                list(_batches(topics,bad))

    def _fake_bridge(self):
        client=SimpleNamespace(callback_api_version=SimpleNamespace(value=2),protocol=5,
            is_connected=lambda:False,will_set=lambda *args,**kw:None,host="127.0.0.1",transport="tcp",on_socket_open=None,
            port=18999,_clean_start=True,_connect_properties=None,_client_id=b"unique",
            username="daemon",password="test_only")
        b=PahoBridge(self.s,client,command_acl_verified=True)
        client.is_connected=lambda:True
        b._session_fresh=True
        b._epoch=self.epoch
        return b,client

    def test_every_suback_required_denial_revokes_and_unknown_mid_is_ignored(self):
        b,client=self._fake_bridge()
        ok,bad=SimpleNamespace(value=0),SimpleNamespace(value=0x80)
        b._sub={31:(self.epoch,1),32:(self.epoch,2)}
        b._subscribe(client,None,999,[ok],None);self.assertFalse(b.ready.is_set())
        b._subscribe(client,None,32,[ok,ok],None);self.assertFalse(b.ready.is_set())
        b._subscribe(client,None,31,[bad],None);self.assertFalse(b.ready.is_set())
        self.assertFalse(b.arm());self.assertFalse(self.s.refresh(self.ident))
        self.epoch=self.s.connected(self.sink)
        b,client=self._fake_bridge()
        b._sub={31:(self.epoch,1),32:(self.epoch,2)}
        b._subscribe(client,None,31,[ok],None);self.assertFalse(b.ready.is_set())
        b._subscribe(client,None,32,[ok,ok],None)
        self.assertTrue(b.ready.is_set());self.assertTrue(b.arm())

    def test_stock_ports_nonloopback_unauthenticated_or_resumed_sessions_cannot_arm(self):
        for attr,value in (("host","simulator.example.invalid"),("host","localhost"),
                ("port",1883),("port",1884),("protocol",4),("username",None),("password",None),
                ("_client_id",b""),("_clean_start",3),("_connect_properties",SimpleNamespace(SessionExpiryInterval=3))):
            with self.subTest(attr=attr,value=value):
                b,client=self._fake_bridge()
                setattr(client,attr,value)
                self.assertFalse(b._credentialled())
        b,client=self._fake_bridge()
        client.transport="unix";client.host="/run/sa-dali-owned/socket/mqtt.sock"
        self.assertFalse(b._credentialled())  # no socket-open peer attestation hook
        client.on_socket_open=lambda *_args: None  # hook is externally attested by wrapper
        self.assertTrue(b._credentialled())
        client.host="relative.sock";self.assertFalse(b._credentialled())

    def test_default_no_subscriptions_no_device_io_no_raw_commands(self):
        s = DaliMqttService(self.b,self.lights)
        e = s.connected(self.sink)
        s.subscription_ready(e, allow_arm=True)
        self.assertFalse(s.arm())
        self.assertFalse(s.subscriptions)
        self.assertFalse(s.receive(self.base+"/on",b"123"))
        self.assertFalse(s.work_once())
        self.assertFalse(self.b.calls)
        self.assertFalse(self.sink.by(self.base))
        self.assertEqual(json.loads(self.sink.by(self.base+"/meta")[-1][0])["readonly"],True)

    def test_missing_broker_privileges_or_submit_validation_do_not_arm(self):
        self.s.subscription_ready(self.epoch, allow_arm=False)
        self.assertFalse(self.s.arm())
        self.s.subscription_ready(self.epoch, allow_arm=True)
        self.b.set_level_guarded = None
        self.assertFalse(self.s.arm())

    def test_prepare_and_accepted_do_not_touch_hardware(self):
        self.assertTrue(self.s.arm())
        grant = self.prepare(0)
        self.assertFalse(self.b.calls)
        self.assertTrue(self.commit(grant))
        self.assertEqual(json.loads(self.sink.by(self.last)[-1][0])["status"],"accepted")
        self.assertFalse(self.b.calls)
        self.assertTrue(self.s.work_once())
        self.assertEqual(self.b.calls,[("set",1,0,0)])
        self.assertEqual(json.loads(self.sink.by(self.last)[-1][0])["status"],"confirmed")
        self.assertEqual(self.sink.by(self.base)[-1],("0",True))
        self.assertFalse(self.commit(grant))
        self.assertFalse(self.s.work_once())

    def test_target_binding_and_full_legal_level_range(self):
        self.s.arm()
        for level in (0,1,127,253,254):
            with self.subTest(level=level):
                grant=self.prepare(level,label=f"cmd_test_{level}",ident="end_light")
                for patch in ({"level":(level+1)%255},{"epoch":"0"*32},{"nonce":"a"*32}):
                    self.assertFalse(self.commit({**grant,**patch},ident="end_light"))
                self.assertFalse(self.commit(grant))
                self.assertTrue(self.commit(grant,ident="end_light"))
                self.s.work_once()
                self.assertEqual(self.b.calls[-1],("set",3,63,level))
        self.assertEqual(len(self.b.calls),5)

    def test_packet_shape_retained_duplicate_unknown_and_sensitive_names(self):
        self.s.arm()
        prep=self.s.topic(self.ident,"prepare")
        bad = [b"", b"x"*513, b"false", b"[]", b'{"id":"command01","level":true}',
               b'{"id":"command01","level":1,"id":"command02"}',
               b'{"id":"command01","level":1,"bus":1}',
               b'{"id":"command01","level":255}', b'{"id":"command01","level":-1}',
               b'{"id":"command01","level":NaN}', b'{"id":"command01","level":1.0}',
               b'{"id":"cmd/../../x","level":1}', b'{"id":"tiny","level":1}',
               b'{"id":"command01","level":1,"reply_to":"x"}']
        for item in bad:
            with self.subTest(item=item): self.assertFalse(self.s.receive(prep,item))
        self.assertFalse(self.s.receive(prep,encode({"id":"command01","level":2}),retain=True))
        self.assertFalse(self.s.receive(prep,encode({"id":"command01","level":2}),duplicate=True))
        grant=self.prepare()
        for item in (self.base+"/on", self.s.topic("unknown","commit"), self.s.topic(self.ident,"query"),
                     self.s.topic(self.ident,"arm")):
            self.assertFalse(self.s.receive(item,encode(grant)))
        self.assertFalse(self.commit(grant,retain=True))
        self.assertFalse(self.commit(grant,duplicate=True))
        self.assertFalse(self.s.work_once())

    def test_session_switch_drops_queue_and_grants_never_auto_arms(self):
        self.s.arm()
        token=self.prepare()
        self.assertTrue(self.commit(token))
        self.s.disconnected()
        e=self.s.connected(self.sink)
        self.assertNotEqual(e,self.epoch)
        self.assertFalse(self.s.subscription_ready(self.epoch, allow_arm=True))
        self.assertTrue(self.s.subscription_ready(e,allow_arm=True))
        self.assertFalse(self.commit(token))
        self.assertFalse(self.s.work_once())
        self.assertTrue(self.s.arm())
        self.assertFalse(self.commit(token))
        self.assertFalse(self.b.calls)

    def test_stale_grant_and_stale_admitted_job_refused(self):
        self.s.arm()
        token=self.prepare()
        self.now+=5
        self.assertFalse(self.commit(token))
        token=self.prepare(label="command02")
        self.assertTrue(self.commit(token))
        self.now+=5
        self.assertTrue(self.s.work_once())
        self.assertEqual(json.loads(self.sink.by(self.last)[-1][0])["status"],"expired")
        self.now+=ARM_SECONDS
        self.assertFalse(self.s.receive(self.s.topic(self.ident,"prepare"),encode({"id":"command03","level":3})))
        self.assertFalse(self.b.calls)

    def test_disarm_and_rearm_cancel_already_queued(self):
        self.s.arm()
        self.assertTrue(self.commit(self.prepare()))
        self.s.disarm()
        self.assertTrue(self.s.arm())
        self.assertFalse(self.s.work_once())
        self.assertFalse(self.b.calls)

    def test_replay_id_cannot_get_new_grant_or_replace_pending(self):
        self.s.arm()
        g=self.prepare()
        self.assertFalse(self.s.receive(self.s.topic(self.ident,"prepare"),encode({"id":"command02","level":12})))
        self.commit(g)
        self.s.work_once()
        for ident in (self.ident,"end_light"):
            self.assertFalse(self.s.receive(self.s.topic(ident,"prepare"),encode({"id":"command01","level":12})))
        self.assertEqual(len(self.b.calls),1)

    def test_request_volume_and_queue_are_bounded(self):
        self.s.arm()
        for i in range(MAX_REQUESTS):
            g=self.prepare(label=f"command{i:03d}")
            self.assertEqual(self.commit(g),i < MAX_QUEUE)
        self.assertFalse(self.s.receive(self.s.topic(self.ident,"prepare"),
                                        encode({"id":"command999","level":12})))
        self.assertFalse(self.commit(g))
        while self.s.work_once(): pass
        self.assertEqual(len(self.b.calls),MAX_QUEUE)

    def test_read_only_refresh_age_failure_and_value_retention(self):
        self.assertTrue(self.s.refresh(self.ident))
        self.assertFalse(self.s.refresh(self.ident))
        self.assertFalse(self.s.refresh("no_such_lamp"))
        self.s.work_once()
        self.assertEqual(self.sink.by(self.base),[("23",True)])
        self.assertEqual(self.sink.by(self.base+"/meta/error")[-1],("",True))
        self.now+=3
        self.s.expire_samples()
        self.assertEqual(self.sink.by(self.base+"/meta/error")[-1],("p",True))
        self.b.failure=TimeoutError("do not leak backend details")
        self.s.refresh(self.ident); self.s.work_once()
        self.assertEqual(self.sink.by(self.base),[("23",True)])
        self.assertEqual(self.sink.by(self.base+"/meta/error")[-1],("r",True))
        ev=json.loads(self.sink.by(self.s.topic(self.ident,"observation"))[-1][0])
        self.assertEqual((ev["quality"],ev["level"]),("read_failed",None))
        self.assertNotIn("do not leak",str(self.sink.events))

    def test_failed_bootstrap_stale_marker_does_not_allow_arm(self):
        for topic in (self.base+"/meta/error", self.base+"/meta", self.s.availability_topic):
            with self.subTest(topic=topic):
                self.sink.reject={topic}
                e=self.s.connected(self.sink)
                self.assertFalse(self.s.subscription_ready(e, allow_arm=True))
                self.assertFalse(self.s.arm())
        self.sink.reject.clear()
        e=self.s.connected(self.sink)
        self.assertTrue(self.s.subscription_ready(e, allow_arm=True))

    def test_failed_local_scalar_publication_cannot_clear_stale_error(self):
        self.sink.reject.add(self.base)
        self.s.refresh(self.ident); self.s.work_once()
        self.assertEqual(self.sink.by(self.base+"/meta/error")[-1],("r",True))
        self.assertNotIn(("",True),self.sink.by(self.base+"/meta/error"))
        self.sink.reject.clear()
        self.s.refresh(self.ident); self.s.work_once()
        self.assertEqual(self.sink.by(self.base+"/meta/error")[-1],("",True))
        self.assertLess(max(i for i,e in enumerate(self.sink.events) if e[0] == self.base),
                        max(i for i,e in enumerate(self.sink.events) if e[0] == self.base+"/meta/error"))

    def test_bad_readback_cannot_become_optimistic_confirmation(self):
        self.s.arm()
        for i, bad in enumerate((255, True, None, "20", -1, 3.2)):
            self.b.set_level=lambda *_args: bad
            self.commit(self.prepare(label=f"command_{i}")); self.s.work_once()
            self.assertEqual(json.loads(self.sink.by(self.last)[-1][0])["status"],"effect_unknown")
            self.assertFalse(self.sink.by(self.base))

    def test_typed_before_after_and_untrusted_exception(self):
        class PretendError(Exception): actuation_possible=False
        self.s.arm()
        for i,(exc,expected) in enumerate(((NativeError(),"not_dispatched"),(NativeError(possible=True),"effect_unknown"),
                (PretendError(),"effect_unknown"),(TimeoutError(),"effect_unknown"))):
            self.b.failure=exc
            self.commit(self.prepare(label=f"command_{i}")); self.s.work_once()
            self.assertEqual(json.loads(self.sink.by(self.last)[-1][0])["status"],expected)
        self.b.failure=None
        self.s.refresh(self.ident); self.s.work_once()
        self.assertEqual(self.sink.by(self.base+"/meta/error")[-1],("w",True))

    def test_mismatch_publishes_actual_not_requested_and_write_flag(self):
        self.s.arm()
        for i,raised in enumerate((False,True)):
            if raised:
                self.b.set_level=lambda *_args: (_ for _ in ()).throw(
                    NativeError(possible=True,code="readback_mismatch",requested=10,observed=27))
            else:
                self.b.set_level=lambda *_args: 27
            self.commit(self.prepare(10,label=f"command_{i}")); self.s.work_once()
            result=json.loads(self.sink.by(self.last)[-1][0])
            self.assertEqual((result["status"],result["actual"]),("readback_mismatch",27))
            self.assertEqual(self.sink.by(self.base)[-1],("27",True))
            self.assertEqual(self.sink.by(self.base+"/meta/error")[-1],("w",True))

    def test_disarm_after_dispatch_but_before_true_submission_blocks_effect(self):
        entered, finish = threading.Event(),threading.Event()
        previous=self.b.set_level_guarded
        def delayed(*args):
            entered.set()
            finish.wait(2)
            return previous(*args)
        self.b.set_level_guarded=delayed
        self.s.arm()
        self.commit(self.prepare())
        t=threading.Thread(target=self.s.work_once); t.start()
        self.assertTrue(entered.wait(1))
        self.s.disarm()
        self.assertFalse(self.s.arm())  # an old in-flight job exists
        finish.set(); t.join(2)
        self.assertFalse(t.is_alive())
        self.assertFalse(self.b.calls)
        self.assertEqual(json.loads(self.sink.by(self.last)[-1][0])["status"],"not_dispatched")

    def test_connection_lost_after_handoff_cannot_fabricate_new_epoch_observation(self):
        entered, finish=threading.Event(),threading.Event()
        def admitted(bus,addr,level,guard):
            self.assertTrue(guard()); entered.set(); finish.wait(2)
            return self.b.set_level(bus,addr,level)
        self.b.set_level_guarded=admitted
        self.s.arm(); self.commit(self.prepare())
        t=threading.Thread(target=self.s.work_once); t.start(); self.assertTrue(entered.wait(1))
        self.s.disconnected()
        e=self.s.connected(self.sink); self.s.subscription_ready(e, allow_arm=True)
        self.assertFalse(self.s.arm())
        before=len(self.sink.events)
        finish.set(); t.join(2)
        self.assertEqual(len(self.b.calls),1)   # already handed off, no retry
        self.assertEqual(len(self.sink.events),before)  # late feedback quarantined
        self.assertTrue(self.s.arm())

    def test_engine_last_checkpoint_also_checks_expiry_and_transport(self):
        for i,mode in enumerate(("expire","lost")):
            ok=[True]
            e=self.s.connected(self.sink, transport_ok=lambda:ok[0])
            self.s.subscription_ready(e, allow_arm=True); self.s.arm()
            def guarded(bus,addr,level,authorize):
                if mode=="expire": self.now+=5
                else: ok[0]=False
                if not authorize(): raise NativeError()
                return self.b.set_level(bus,addr,level)
            self.b.set_level_guarded=guarded
            self.commit(self.prepare(label=f"command_{i}")); self.s.work_once()
            self.assertFalse(self.b.calls)
            self.assertEqual(json.loads(self.sink.by(self.last)[-1][0])["status"],"not_dispatched")


if __name__ == "__main__":
    unittest.main()
