"""Exercise the same websocket-client and mTLS socket used by the controller."""
import concurrent.futures
import http.server
import ssl
import subprocess
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

import simple_websocket
import websocket

from sa02m_alice.client.sio_connection import build_ssl_context


class QuietPeer(http.server.BaseHTTPRequestHandler):
    def do_GET(self):
        environ = {'werkzeug.socket': self.connection}
        environ.update({'HTTP_' + k.upper().replace('-', '_'): v
                        for k, v in self.headers.items()})
        transport = simple_websocket.Server.accept(environ)
        try:
            while True:
                message = transport.receive(timeout=3)
                if message is None:
                    return
                transport.send('seen ' + message)
        except simple_websocket.ConnectionClosed:
            pass

    def log_message(self, *args):
        pass


class TestWebSocketTLS(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        directory = tempfile.TemporaryDirectory()
        cls.addClassCleanup(directory.cleanup)
        cls.cert = str(Path(directory.name) / 'localhost.pem')
        cls.key = str(Path(directory.name) / 'localhost.key')
        subprocess.run([
            'openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '1',
            '-subj', '/CN=localhost', '-addext', 'subjectAltName=DNS:localhost',
            '-addext', 'basicConstraints=critical,CA:TRUE', '-addext',
            'keyUsage=critical,digitalSignature,keyEncipherment,keyCertSign', '-out',
            cls.cert, '-keyout', cls.key,
        ], check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        cls.names = []
        server_tls = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server_tls.load_cert_chain(cls.cert, cls.key)
        server_tls.load_verify_locations(cls.cert)
        server_tls.verify_mode = ssl.CERT_REQUIRED
        server_tls.set_servername_callback(lambda sock, name, ctx: cls.names.append(name))
        server = http.server.ThreadingHTTPServer(('127.0.0.1', 0), QuietPeer)
        cls.addClassCleanup(server.server_close)
        server.socket = server_tls.wrap_socket(server.socket, server_side=True)
        cls.port = server.server_port
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        cls.addClassCleanup(worker.join, 2)
        cls.addClassCleanup(server.shutdown)

    def tls(self):
        context = build_ssl_context(self.cert, self.key)
        context.load_verify_locations(self.cert)
        return context

    def connect(self, context, host='localhost'):
        return websocket.create_connection(
            'wss://%s:%s/' % (host, self.port), sslopt={'context': context},
            timeout=2, http_no_proxy=['127.0.0.1', 'localhost'],
        )

    def test_quiet_reader_allows_writes_without_simultaneous_openssl_calls(self):
        ws = self.connect(self.tls())
        self.addCleanup(ws.close)
        started = threading.Event()
        in_read = threading.Event()
        overlapping_writes = []
        original_recv, original_send = ssl.SSLSocket.recv, ssl.SSLSocket.send

        def recv(sock, *args):
            if sock is not ws.sock:
                return original_recv(sock, *args)
            in_read.set()
            try:
                if not started.is_set():
                    started.set()
                    time.sleep(0.05)  # Admit a writer while the first read is in progress.
                return original_recv(sock, *args)
            finally:
                in_read.clear()

        def send(sock, *args):
            if sock is ws.sock and in_read.is_set():
                overlapping_writes.append(True)
            return original_send(sock, *args)

        with mock.patch.object(ssl.SSLSocket, 'recv', recv), \
                mock.patch.object(ssl.SSLSocket, 'send', send), \
                concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            received = pool.submit(ws.recv)
            self.assertTrue(started.wait(1))
            ws.send('command')
            self.assertEqual(received.result(timeout=1.5), 'seen command')
        self.assertEqual(overlapping_writes, [])

    def test_normal_duplex_messages_close_and_reconnect(self):
        for _ in range(2):
            ws = self.connect(self.tls())
            try:
                with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
                    replies = pool.submit(lambda: [ws.recv() for _ in range(40)])
                    for index in range(40):
                        ws.send('sensor-%s' % index)
                    self.assertEqual(replies.result(timeout=3),
                                     ['seen sensor-%s' % i for i in range(40)])
            finally:
                ws.close()
        self.assertIn('localhost', self.names)

    def test_read_deadline_and_close_wake_a_quiet_reader(self):
        ws = self.connect(self.tls())
        self.addCleanup(ws.close)
        ws.settimeout(0.1)
        started = time.monotonic()
        with self.assertRaises(websocket.WebSocketTimeoutException):
            ws.recv()
        self.assertLess(time.monotonic() - started, 0.7)
        ws.settimeout(None)
        entered = threading.Event()
        def receive():
            entered.set()
            return ws.recv()
        with concurrent.futures.ThreadPoolExecutor(max_workers=1) as pool:
            waiting = pool.submit(receive)
            self.assertTrue(entered.wait(1))
            time.sleep(0.05)
            ws.shutdown()
            with self.assertRaises((OSError, websocket.WebSocketException)):
                waiting.result(timeout=1)

    def test_buffered_plaintext_is_retried_without_another_network_event(self):
        ws = self.connect(self.tls())
        self.addCleanup(ws.close)
        ws.settimeout(1.2)
        # A successful SSL write may have already processed the remaining
        # input. No new FD readiness event accompanies that plaintext.
        with mock.patch.object(ssl.SSLSocket, 'recv',
                               side_effect=[ssl.SSLWantReadError(), b'x']):
            self.assertEqual(ws.sock.recv(1), b'x')

    def test_user_and_server_certificates_are_checked(self):
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.connect(build_ssl_context(self.cert, self.key))
        with self.assertRaises(ssl.SSLCertVerificationError):
            self.connect(self.tls(), host='127.0.0.1')
        no_identity = ssl.create_default_context(cafile=self.cert)
        with self.assertRaises((OSError, websocket.WebSocketException)):
            self.connect(no_identity)
