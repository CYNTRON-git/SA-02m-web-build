"""Optional actual Paho callbacks on inert local MQTT 3.1.1 wire traffic only."""
import os
import socket
import threading
import time
import unittest

from sa02m_homekit.mqtt_link import MqttLink

GOOD = "/homekit-test/synthetic/online"
DENIED = "/homekit-test/synthetic/denied"


@unittest.skipUnless(os.environ.get("HOMEKIT_TEST_LOOPBACK") == "1",
                     "opt in to disposable loopback listener")
class WireSubAck(unittest.TestCase):
    def test_paho_receives_real_success_and_failure_codes(self):
        failed = []
        sent = threading.Event()
        shutdown = threading.Event()

        def take(conn, n):
            value = b""
            while len(value) < n:
                frame = conn.recv(n - len(value))
                if not frame:
                    raise RuntimeError("unexpected disconnect from test peer")
                value += frame
            return value

        def packet(conn, kind):
            hdr, size = take(conn, 2)
            if hdr != kind or size > 127:
                raise RuntimeError("unexpected packet in fixed fixture")
            return take(conn, size)

        with socket.socket() as listener:
            listener.bind(("127.0.0.1", 0))
            listener.listen(1)
            listener.settimeout(4)
            port = listener.getsockname()[1]

            def peer():
                try:
                    with listener.accept()[0] as conn:
                        conn.settimeout(4)
                        self.assertTrue(packet(conn, 0x10).startswith(b"\x00\x04MQTT\x04"))
                        conn.sendall(b"\x20\x02\x00\x00")
                        topics = []
                        for _ in range(2):
                            body = packet(conn, 0x82)
                            n = int.from_bytes(body[2:4], "big")
                            topic = body[4:4+n].decode("ascii")
                            topics.append(topic)
                            self.assertEqual(body[4+n:], b"\x01")
                            conn.sendall(bytes([0x90, 3]) + body[:2] +
                                         (b"\x80" if topic == DENIED else b"\x01"))
                        self.assertCountEqual(topics, [GOOD, DENIED])
                        sent.set()
                        shutdown.wait(4)
                except BaseException as e:
                    failed.append(e)
                    sent.set()

            thread = threading.Thread(target=peer, daemon=True)
            thread.start()
            link = MqttLink(lambda *_: None, [GOOD, DENIED], port=port)
            try:
                link.start()
                self.assertTrue(sent.wait(4))
                self.assertEqual(failed, [])
                until = time.monotonic() + 2
                while (link._pending or GOOD not in link._acknowledged) and time.monotonic() < until:
                    time.sleep(.005)
                self.assertEqual(link._acknowledged, {GOOD})
                self.assertEqual(link._pending, {})
                self.assertFalse(link.connected)
                self.assertFalse(link.publish_command(GOOD + "/on", "dummy"))
                # The actual Paho success still counts when only GOOD is needed.
                link.set_topics([GOOD])
                self.assertTrue(link.connected)
            finally:
                shutdown.set()
                link.stop()
                thread.join(4)
            self.assertEqual(failed, [])


if __name__ == "__main__":
    unittest.main()
