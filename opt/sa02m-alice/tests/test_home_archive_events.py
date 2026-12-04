"""Home reads events from the archive owner while its own filesystem is read-only."""
import json
import socketserver
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

from sa02m_alice.home.adapter import BoardAdapter
from sa02m_devices import api


class EventsTest(unittest.TestCase):
    def test_filter_and_response_through_readonly_service(self):
        if not hasattr(socketserver, "UnixStreamServer"):
            self.skipTest("Unix socket required")
        events = [{"id": 91, "message": "alarm"}]
        received = []

        class Archive(BaseHTTPRequestHandler):
            def do_GET(self):
                target = urlsplit(self.path)
                received.append((target.path, parse_qs(target.query)))
                self.send_response(200)
                self.end_headers()
                self.wfile.write(json.dumps({"ok": True, "events": events, "count": 1}).encode())

            def log_message(self, *args):
                pass

        with tempfile.TemporaryDirectory() as tmp:
            path = str(Path(tmp) / "archive.sock")
            with socketserver.UnixStreamServer(path, Archive) as server:
                worker = threading.Thread(target=server.serve_forever, daemon=True)
                worker.start()
                try:
                    with patch.object(api, "SOCKET_PATH_DEFAULT", path), \
                            patch.object(api, "handle_events", side_effect=PermissionError("read-only root")):
                        args = {"device_id": ["carel-COM4-1"], "kinds": ["alarm,trip"], "limit": ["2"],
                                "t0": ["50"], "t1": ["120"]}
                        status, result = BoardAdapter(None).archive("events", args)
                finally:
                    server.shutdown()
                    worker.join()
        self.assertEqual(status, 200)
        self.assertEqual(result, {"ok": True, "events": events, "count": 1, "source": "board_archive",
                                  "coverage": "available_records_only"})
        self.assertEqual(received, [("/internal/home/events", {**args, "t0": ["50.0"], "t1": ["120.0"]})])

    def test_unavailable_archive_preserves_wire_error(self):
        with patch.object(api, "SOCKET_PATH_DEFAULT", "/unavailable-sa02m-test.sock"), \
                patch.object(api, "handle_events", side_effect=PermissionError("read-only root")):
            status, result = BoardAdapter(None).archive("events", {})
        self.assertEqual((status, result["error"]), (503, "journal_unavailable"))
