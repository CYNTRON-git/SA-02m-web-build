"""Offline checks for the credential boundary and the exact relay policy."""
import base64
import configparser
import json
from pathlib import Path
import stat
import subprocess
import sys
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
CAMERA = {"id": "front", "name": "Двор", "room": "Улица", "source": "rtsp://192.168.50.20:554/live/1"}


class CameraConfig(unittest.TestCase):
    def setUp(self):
        staging = tempfile.TemporaryDirectory()
        self.addCleanup(staging.cleanup)
        self.root = Path(staging.name)
        self.dest = self.root / "staged"
        self.input = self.root / "local.json"

    def run_cli(self, data, ok=True):
        self.input.write_bytes(data if isinstance(data, bytes) else json.dumps(data).encode())
        command = [sys.executable, "-IB", str(ROOT / "configure.py"), str(self.input), str(self.dest)]
        result = subprocess.run(command, capture_output=True, timeout=5, check=False)
        self.assertEqual(result.returncode, 0 if ok else 2, result.stderr)
        self.assertFalse(result.stdout)
        if ok:
            self.assertFalse(result.stderr)
        else:
            self.assertNotIn(b"sample-private", result.stderr)
            self.assertNotIn(b"rtsp://", result.stderr)
            self.assertNotIn(b"Traceback", result.stderr)

    def test_only_labels_public_and_only_one_local_reader_principal(self):
        cameras = [CAMERA, dict(CAMERA, id="rear-2", source="rtsp://172.31.42.125:554/h264")]
        self.run_cli({"cameras": cameras})
        expected = {"mediamtx.yml": 0o600, "nginx.inc": 0o600, "catalog.json": 0o640, "allowed-hosts": 0o600}
        self.assertEqual((self.dest / "allowed-hosts").read_text().splitlines(), ["172.31.42.125", "192.168.50.20"])
        self.assertEqual({p.name for p in self.dest.iterdir()}, set(expected))
        self.assertEqual(stat.S_IMODE(self.dest.stat().st_mode), 0o750)
        for name, mode in expected.items():
            self.assertEqual(stat.S_IMODE((self.dest / name).stat().st_mode), mode)
        labels = json.loads((self.dest / "catalog.json").read_bytes())
        self.assertEqual(labels, {"cameras": [{k: item[k] for k in ("id", "name", "room")}
                                               for item in cameras]})
        relay = json.loads((self.dest / "mediamtx.yml").read_bytes())
        self.assertEqual(relay["authMethod"], "internal")
        self.assertEqual(len(relay["authInternalUsers"]), 1)
        user = relay["authInternalUsers"][0]
        self.assertEqual(user["ips"], ["127.0.0.1"])
        self.assertEqual(user["permissions"], [{"action": "read", "path": item["id"]}
                                                for item in cameras])
        self.assertEqual(user["user"], "panel")
        self.assertRegex(user["pass"], r"^[0-9a-f]{64}$")
        expected_auth = base64.b64encode(("panel:" + user["pass"]).encode()).decode()
        self.assertEqual((self.dest / "nginx.inc").read_text(),
                         f'proxy_set_header Authorization "Basic {expected_auth}";\n')
        self.assertEqual(relay["paths"], {item["id"]: {"source": item["source"], "sourceOnDemand": True}
                                          for item in cameras})

    def test_demand_only_memory_bounded_no_other_listeners(self):
        self.run_cli({"cameras": [dict(CAMERA, source="rtsp://10.0.0.2:554/cam01/H264.sdp")]})
        cfg = json.loads((self.dest / "mediamtx.yml").read_bytes())
        for listener in ("api", "metrics", "pprof", "rtsp", "rtmp", "webrtc", "srt", "moq", "playback", "ui"):
            self.assertIs(cfg[listener], False)
        self.assertIs(cfg["hls"], True)
        self.assertEqual(cfg["hlsAddress"], "127.0.0.1:986")
        self.assertIs(cfg["hlsAlwaysRemux"], False)
        self.assertEqual(cfg["hlsAllowOrigins"], [])
        self.assertEqual(cfg["hlsDirectory"], "")
        self.assertEqual(cfg["hlsVariant"], "fmp4")
        self.assertEqual(cfg["hlsMuxerCloseAfter"], "12s")
        self.assertEqual(cfg["hlsSegmentCount"], 6)
        self.assertEqual(cfg["hlsSegmentMaxSize"], "2M")
        self.assertEqual(cfg["pathDefaults"]["rtspTransport"], "tcp")
        self.assertEqual(cfg["pathDefaults"]["sourceOnDemandCloseAfter"], "3s")
        self.assertIs(cfg["pathDefaults"]["record"], False)

    def test_source_is_fixed_private_ipv4_rtsp_with_no_userinfo_or_template(self):
        for uri in (
            "rtsp://sample-private@10.0.0.1:554/live/1", "rtsp://localhost:554/live",
            "rtsp://[::1]:554/live", "http://10.0.0.2:554/live", "rtsp://127.0.0.1:554/live",
            "rtsp://172.32.1.2:554/live", "rtsp://172.15.1.2:554/live", "rtsp://8.8.8.8:554/live",
            "rtsp://169.254.1.1:554/live", "rtsp://10.0.0.1:8080/live", "rtsp://10.0.0.1/live",
            "rtsp://010.0.0.1:554/live", "rtsp://192.168.0.999:554/live", "rtsp://10.1.2:554/live",
            *("rtsp://10.1.2.3:554/" + p for p in (
                "", "../admin", "/live", "live/.", "live/../admin", "live%2f..%2fadmin",
                "x?t=sample-private", "x#sample-private", "live/$MTX_QUERY", "$G1", "live\n",
                "live\t1", "a" * 257,
            )),
        ):
            with self.subTest(uri=uri):
                self.run_cli({"cameras": [dict(CAMERA, source=uri)]}, ok=False)
                self.assertFalse(self.dest.exists())

    def test_registry_shape_reserved_routes_and_limits(self):
        five = [dict(CAMERA, id=f"id{i}", source=f"rtsp://10.1.2.{i}:554/live") for i in range(1, 6)]
        for obj in (
            b'{"cameras":[],"cameras":[]}', b"{" * 1000, b"[" * 1200, b"\xff", b" " * 16385,
            {"cameras": []}, {"cameras": five}, {"cameras": None}, {"cameras": [1]},
            {"cameras": [CAMERA, dict(CAMERA, id="rear")]},
            {"cameras": [CAMERA, dict(CAMERA, source="rtsp://10.1.2.4:554/live")]},
            {"cameras": [CAMERA], "runOnConnect": "sample-private"},
            *({"cameras": [dict(CAMERA, **change)]} for change in (
                {"name": ""}, {"room": " "}, {"name": "x" * 65}, {"name": "a\u202eb"},
                {"room": "x\ny"}, {"source": None}, {"extra": 1}, {"id": "x" * 33},
                {"id": "all_others"}, {"id": "all"}, {"id": "a/b"}, {"id": "A"}, {"id": "~.*"},
            )),
        ):
            self.run_cli(obj, ok=False)
            self.assertFalse(self.dest.exists())

    def test_cannot_replace_existing_file_or_follow_directory_link(self):
        saved = self.root / "current"
        saved.mkdir()
        self.dest.symlink_to(saved)
        self.run_cli({"cameras": [CAMERA]}, ok=False)
        self.assertEqual(list(saved.iterdir()), [])
        self.dest = saved
        self.run_cli({"cameras": [CAMERA]}, ok=False)
        self.assertEqual(list(saved.iterdir()), [])

    def test_rotation_uses_independent_secrets(self):
        self.run_cli({"cameras": [CAMERA]})
        first = (self.dest / "nginx.inc").read_bytes()
        self.dest = self.root / "next"
        self.run_cli({"cameras": [CAMERA]})
        self.assertNotEqual(first, (self.dest / "nginx.inc").read_bytes())

    def test_relay_sandbox_and_credential_path(self):
        service = configparser.ConfigParser(interpolation=None)
        service.read(ROOT.parents[1] / "etc/systemd/sa02m-cameras.service")
        unit = service["Service"]
        self.assertEqual(unit["LoadCredential"], "mediamtx.yml:/etc/sa02m-cameras/mediamtx.yml")
        self.assertEqual(unit["ExecStart"], "/opt/sa02m-cameras/mediamtx ${CREDENTIALS_DIRECTORY}/mediamtx.yml")
        for key in ("DynamicUser", "NoNewPrivileges", "PrivateDevices", "ProtectHome"):
            self.assertTrue(unit.getboolean(key))
        self.assertEqual(unit["ProtectSystem"], "strict")
        self.run_cli({"cameras": [CAMERA]})
        address = json.loads((self.dest / "mediamtx.yml").read_bytes())["hlsAddress"]
        port = int(address.split(":")[1])
        self.assertLess(port, 1024)
        self.assertIn(f"proxy_pass http://{address}/;", (ROOT / "routes.v1.conf").read_text())
        self.assertEqual(unit["SocketBindAllow"], f"ipv4:tcp:{port}")
        self.assertEqual(unit["SocketBindDeny"], "any")
        for grant in ["CapabilityBoundingSet", "AmbientCapabilities"]:
            self.assertEqual(unit[grant], "CAP_NET_BIND_SERVICE")
        self.assertEqual(unit["MemoryMax"], "48M")
        self.assertEqual(unit["MemorySwapMax"], "0")
        self.assertEqual(unit["CPUQuota"], "50%")
        self.assertEqual(unit["StandardError"], "null")
        self.assertEqual(unit["StandardOutput"], "null")


if __name__ == "__main__":
    unittest.main()
