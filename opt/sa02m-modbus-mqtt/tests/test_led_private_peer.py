"""Isolated kernel peer/queue checks; no broker, serial or physical LEDs."""
from __future__ import annotations

import errno
import os
import socket
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import test_led_poller  # regular dependency setup
from test_led_poller import _poller
from sa02m_led import audio_sidechannel as peer
from sa02m_led import led_mb2ws as lm


@unittest.skipUnless(hasattr(socket, "SO_PEERCRED"), "Linux Unix credentials required")
class PrivatePeer(unittest.TestCase):
    def setUp(self):
        try:
            socket.socket(socket.AF_UNIX, socket.SOCK_SEQPACKET).close()
        except OSError as exc:
            if exc.errno in (errno.EPERM, errno.EACCES):
                self.skipTest("runner disallows local Unix socket syscalls")
            raise
        tree = tempfile.TemporaryDirectory(prefix="la-")
        self.addCleanup(tree.cleanup)
        self.root = Path(tree.name)
        self.uid, self.gid = os.geteuid(), os.getegid()
        self.recv = mock.Mock(return_value=True)
        self.is_ready = True

    def start(self, uid):
        server = peer._Receiver(
            self.root, "fixture", uid, self.gid, lambda: self.is_ready, self.recv,
            owner=self.uid,
        )
        self.addCleanup(server.close)
        return server

    def ask(self, frame):
        return peer._request(self.root, "fixture", frame, owner=self.uid)

    def test_kernel_peer_contract_and_closed_grammar(self):
        self.start(self.uid)
        self.assertEqual(self.ask(b"ready"), b"ready")
        self.assertFalse(self.recv.called)
        self.assertEqual(self.ask(b"music_color=#12A34C"), b"queued")
        control, payload, deadline = self.recv.call_args.args
        self.assertEqual((control, payload), ("music_color", "#12A34C"))
        self.assertLessEqual(deadline - time.monotonic(), 0.4)
        self.recv.reset_mock()
        for bad in (b"power=1", b"fx_aux=65536", b"music_level=101",
                    b"music_level=12.3", b"music_color=red", b"x" * 100,
                    b"fx_aux=5\n", b"music_level=1\x00"):
            with self.subTest(bad=bad):
                self.assertEqual(self.ask(bad), b"")
        self.assertFalse(self.recv.called)

    def test_wrong_kernel_credential_and_offline_gate_submit_nothing(self):
        wrong = self.start(self.uid + 1)
        self.assertEqual(self.ask(b"ready"), b"")
        self.assertEqual(self.ask(b"fx_aux=1"), b"")
        self.assertFalse(self.recv.called)
        wrong.close()
        self.start(self.uid)
        self.is_ready = False
        self.assertEqual(self.ask(b"ready"), b"")
        self.assertEqual(self.ask(b"fx_aux=1"), b"")
        self.assertFalse(self.recv.called)

    def test_unsafe_parent_not_used_and_existing_path_is_not_replaced(self):
        self.root.chmod(0o777)
        with self.assertRaises(PermissionError):
            self.start(self.uid)
        self.root.chmod(0o700)
        first = self.start(self.uid)
        with self.assertRaises(OSError):
            self.start(self.uid)
        self.assertEqual(self.ask(b"ready"), b"ready")
        first.close()
        self.assertEqual(self.ask(b"ready"), b"")


class PeerBoundary(unittest.TestCase):
    def test_uid_is_kernel_reported_not_claimed_payload(self):
        s = mock.Mock()
        s.getsockopt.return_value = peer._UIDS.pack(42, 1002, 1003)
        with mock.patch.object(socket, "SO_PEERCRED", 17, create=True):
            self.assertTrue(peer._peer_is(s, 1002))
            self.assertFalse(peer._peer_is(s, 1003))
        self.assertIn(peer._UIDS.size, s.getsockopt.call_args.args)

    def test_control_grammar_and_reserved_pub_names(self):
        for command, payload in (
            ("fx_aux", "65535"), ("music_level", "100"), ("music_color", "#AABBCC"),
        ):
            with self.subTest(command=command):
                self.assertTrue(peer.payload_ok(command, payload))
        for command, payload in (
            ("power", "1"), ("fx_aux", "65536"), ("music_level", "010"),
            ("music_color", "#AABBCC\n"), ("music_level", "101"),
        ):
            with self.subTest(command=command):
                self.assertFalse(peer.payload_ok(command, payload))


class BridgeQueue(unittest.TestCase):
    def test_private_expiry_checked_again_at_write_worker(self):
        poller, _, serial = _poller()
        poller._online = True
        poller._fx_id, poller._fx_aux = 75, 0
        with mock.patch.object(poller, "_wb_submit") as worker:
            self.assertTrue(poller._queue_audio("fx_aux", "5", time.monotonic() - 0.02))
            name, job = worker.call_args.args
            self.assertEqual(name, "fx_aux")
            job()
            self.assertEqual(serial.writes, [])
            self.assertTrue(poller._queue_audio("fx_aux", "5", time.monotonic() + 0.4))
            name, job = worker.call_args.args
            job()
            self.assertEqual(serial.writes, [("reg", lm.MB2WS_FX_AUX, 5)])

    def test_stream_requires_nonexpired_setup_on_same_worker(self):
        poller, _, serial = _poller()
        poller._online = True
        poller._fx_id, poller._fx_aux = 75, 0
        jobs = []
        with mock.patch.object(poller, "_wb_submit", side_effect=lambda n, fn: jobs.append(fn)):
            valid = time.monotonic() + 0.3
            self.assertTrue(poller._queue_audio("music_level", "10", valid))
            jobs.pop(0)()
            self.assertEqual(serial.writes, [])
            self.assertTrue(poller._queue_audio("session_begin", "0:75", valid))
            self.assertTrue(poller._queue_audio("music_level", "10", valid))
            jobs.pop(0)()
            initial = list(serial.writes)
            self.assertTrue(initial)
            jobs.pop(0)()
            self.assertEqual(serial.writes[len(initial):], [("reg", lm.MB2WS_FX_AUX, 10)])
            self.assertTrue(poller._queue_audio("music_color", "#AABBCC", valid))
            jobs.pop(0)()
            self.assertEqual(serial.writes[len(initial):], [("reg", lm.MB2WS_FX_AUX, 10)])

    def test_disabled_target_has_no_receiver(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            self.assertFalse(peer.configured("fixture"))
            self.assertIsNone(peer.open_receiver("fixture", mock.Mock(), mock.Mock()))
        with mock.patch.dict(os.environ, {
            peer.MODE_ENV: peer.MODE, peer.DEVICES_ENV: "safe",
        }, clear=True):
            self.assertTrue(peer.configured("safe"))
            self.assertFalse(peer.configured("other"))
            self.assertFalse(peer.configured("../safe"))


if __name__ == "__main__":
    unittest.main()
