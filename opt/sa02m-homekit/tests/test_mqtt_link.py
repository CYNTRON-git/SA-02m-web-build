"""Current SUBACK proofs: transition, late acknowledgements and command gating."""
from __future__ import annotations

import unittest
from unittest import mock

from sa02m_homekit.mqtt_link import MqttLink
from sa02m_homekit.mqtt_once import ACK, BLOCKED

A = "/devices/a/controls/x"
B = "/devices/b/meta/error"
C = "/devices/c/controls/y"


class FakeInfo:
    rc = 0


class FakeClient:
    def __init__(self):
        self.subscribed = []
        self.unsubscribed = []
        self.published = []
        self.results = {}
        self.mids = {}
        self.next_mid = 0
        self.on_connect = self.on_disconnect = self.on_message = self.on_subscribe = None
        self.started = False

    def subscribe(self, topic, qos=0):
        self.subscribed.append((topic, qos))
        result = self.results.get(topic, 0)
        if isinstance(result, Exception):
            raise result
        self.next_mid += 1
        self.mids[topic] = self.next_mid
        return result, self.next_mid

    def ack(self, topic, grants=(1,)):
        self.on_subscribe(self, None, self.mids[topic], grants)

    def unsubscribe(self, topic):
        self.unsubscribed.append(topic)

    def publish(self, topic, payload, qos=0, retain=False):
        self.published.append((topic, payload, qos, retain))
        return FakeInfo()

    def reconnect_delay_set(self, min_delay, max_delay):
        self.delay = (min_delay, max_delay)

    def connect_async(self, host, port, keepalive):
        self.target = (host, port, keepalive)

    def loop_start(self):
        self.started = True

    def loop_stop(self):
        self.started = False

    def disconnect(self):
        pass


class Msg:
    def __init__(self, topic, payload, retain=False):
        self.topic, self.payload, self.retain = topic, payload, retain


class MqttLinkTests(unittest.TestCase):
    def setUp(self):
        self.client = FakeClient()
        self.seen = []

        def command_send(_host, _port, topic, payload, *, submit):
            result = submit(lambda: self.client.publish(topic, payload, qos=1, retain=False))
            return ACK if result is not None else BLOCKED

        self.link = MqttLink(lambda t, p, r: self.seen.append((t, p, r)), [A, B],
                             client_factory=lambda: self.client, command_send=command_send)

    def connect(self, rc=0):
        self.client.on_connect(self.client, None, {}, rc)

    def send(self, topic, value=b"1", retain=False):
        self.client.on_message(self.client, None, Msg(topic, value, retain))

    def test_nothing_subscribed_before_connect(self):
        self.link.start()
        self.assertEqual(self.client.subscribed, [])
        self.assertEqual(self.client.target[:2], ("127.0.0.1", 1883))
        self.assertFalse(self.link.connected)

    def test_connack_and_local_queue_are_not_suback(self):
        self.connect()
        self.assertEqual(self.client.subscribed, [(A, 1), (B, 1)])
        self.assertFalse(self.link.connected)
        self.client.ack(A)
        self.assertFalse(self.link.connected)
        self.assertFalse(self.link.publish_command(A+"/on","1"))
        self.client.on_subscribe(self.client,None,900,(1,))
        self.assertFalse(self.link.connected)
        self.client.ack(B)
        self.assertTrue(self.link.connected)

    def test_local_rejection_and_suback_denial_never_admit_publishes(self):
        self.client.results[A] = 4
        with self.assertLogs("sa02m_homekit.mqtt","WARNING"):
            self.connect()
        self.client.ack(B)
        self.assertFalse(self.link.connected)
        self.assertFalse(self.link.publish_command(A+"/on","1"))
        self.client.results.clear()
        # Explicit reload reconciles missing, even if configured topics stay equal.
        self.link.set_topics([A,B])
        with self.assertLogs("sa02m_homekit.mqtt","WARNING"):
            self.client.ack(A,(128,))
        self.assertFalse(self.link.connected)
        self.assertFalse(self.link.publish_command(A+"/on","1"))
        self.assertEqual(self.client.published, [])

    def test_failed_or_malformed_grants_include_empty_and_qos_downgrade(self):
        self.connect()
        self.client.ack(B)
        for invalid in [(0,), (2,), (), (True,), (1,1), None]:
            with self.subTest(grant=invalid), self.assertLogs("sa02m_homekit.mqtt","WARNING"):
                self.client.ack(A,invalid)
                self.assertFalse(self.link.connected)
                self.link.set_topics([A,B])
        self.client.ack(A)
        self.assertTrue(self.link.connected)

    def test_every_connect_resubscribes_current_set_and_drops_old_ack(self):
        self.link.start()
        self.connect()
        old_mid = self.client.mids[A]
        self.client.subscribed.clear()
        with self.assertLogs("sa02m_homekit.mqtt", "WARNING"):
            self.client.on_disconnect(self.client, None, 1)
        self.link.set_topics([C])
        self.assertEqual(self.client.subscribed, [])
        self.connect()
        self.assertEqual(self.client.subscribed, [(C, 1)])
        self.client.on_subscribe(self.client,None,old_mid,(1,))
        self.assertFalse(self.link.connected)
        self.client.ack(C)
        self.assertTrue(self.link.connected)

    def test_refused_connect_subscribes_nothing_and_revokes_old_ready(self):
        self.connect()
        self.client.ack(A); self.client.ack(B)
        self.client.subscribed.clear()
        with self.assertLogs("sa02m_homekit.mqtt", "ERROR"):
            self.connect(5)
        self.assertEqual(self.client.subscribed, [])
        self.assertFalse(self.link.connected)

    def test_set_topics_while_connected_diffs_and_revokes_on_new_filter(self):
        self.connect()
        self.client.ack(A); self.client.ack(B)
        self.client.subscribed.clear()
        self.link.set_topics([A, C])
        self.assertEqual(self.client.subscribed, [(C,1)])
        self.assertEqual(self.client.unsubscribed, [B])
        self.assertFalse(self.link.connected)
        self.send(B)
        self.assertEqual(self.seen,[])
        self.client.ack(C)
        self.assertTrue(self.link.connected)

    def test_remove_readd_cannot_use_an_old_mid_or_an_early_baseline(self):
        self.connect()
        old = self.client.mids[A]
        self.send(A)
        self.link.set_topics([B])
        self.link.set_topics([A,B])
        self.client.on_subscribe(self.client,None,old,(1,))
        self.client.ack(B)
        self.assertEqual(self.seen,[])
        self.assertFalse(self.link.connected)
        self.client.ack(A)
        self.assertTrue(self.link.connected)

    def test_reconfigure_inside_delivered_baseline_fences_old_proof(self):
        self.connect()
        self.client.ack(B)
        self.send(A)
        def change(*_):
            self.link.set_topics([B])
            self.link.set_topics([A,B])
        self.link._handler = change
        self.client.ack(A)
        self.assertFalse(self.link.connected)
        self.client.ack(A)
        self.assertTrue(self.link.connected)

    def test_publish_is_qos1_not_retained_and_only_current_command(self):
        self.connect()
        self.client.ack(A); self.client.ack(B)
        self.assertTrue(self.link.publish_command(A+"/on","1"))
        self.assertFalse(self.link.publish_command(C+"/on","1"))
        with self.assertRaises(ValueError):
            self.link.publish_command(A,"1")
        self.assertEqual(self.client.published, [(A+"/on", "1", 1, False)])

    def test_ensure_old_generation_cannot_submit_after_reconfiguration(self):
        self.connect()
        self.client.ack(A)
        self.client.ack(B)
        epoch = self.link.command_epoch()
        original = self.link._command_send

        def switch(*args, **kwargs):
            self.link.set_topics([A, B, C])
            self.client.ack(C)
            return original(*args, **kwargs)

        self.link._command_send = switch
        self.assertFalse(self.link.publish_command(A + "/on", "1", epoch=epoch))
        self.assertEqual(self.client.published, [])
        self.assertNotEqual(epoch, self.link.command_epoch())

    def test_disconnected_and_stopped_do_not_publish(self):
        self.assertFalse(self.link.publish_command(A+"/on","1"))
        self.connect()
        self.client.ack(A); self.client.ack(B)
        self.link.stop()
        self.connect()
        self.assertFalse(self.link.publish_command(A+"/on","1"))
        self.assertEqual(self.client.published, [])

    def test_early_publish_is_baseline_only_and_retained_flag_passes_after_ready(self):
        self.connect()
        self.send(A)
        self.assertEqual(self.seen, [])
        self.client.ack(A)
        self.send(A,b"2")
        self.client.ack(B)
        self.send(A,b"3")
        self.send(A,b"4",retain=True)
        self.assertEqual(self.seen,[(A,"1",True),(A,"2",True),(A,"3",False),(A,"4",True)])

    def test_a_handler_bug_does_not_kill_network_thread(self):
        self.connect()
        self.client.ack(A); self.client.ack(B)
        with mock.patch.object(self.link,"_handler",side_effect=RuntimeError), \
             self.assertLogs("sa02m_homekit.mqtt","ERROR"):
            self.send(A)


if __name__ == "__main__":
    unittest.main()
