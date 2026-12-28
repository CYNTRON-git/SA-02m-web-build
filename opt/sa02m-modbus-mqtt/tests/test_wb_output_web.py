"""Drive the shipped WB catalog and form endpoints with a temporary session.

No service configuration is read. Both broker executables are replaced with
recording shims and the CGI audit path is redirected into the fixture.
"""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest


BRIDGE = Path(__file__).resolve().parents[1]
CGI = BRIDGE.parents[1] / "www/network_config/cgi-bin"


@unittest.skipUnless(os.name == "posix" and shutil.which("bash") and shutil.which("sha256sum"),
                     "requires Bash and sha256sum")
class OutputWebTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.log = self.root / "pub.log"
        self.env = dict(PATH=f"{self.root}:{Path(sys.executable).parent}:{os.environ['PATH']}",
                        SA02M_SESSION_DIR=str(self.root / "sessions"),
                        SA02M_BRIDGE_LIB_DIR=str(BRIDGE),
                        SA02M_WB_TEMPLATES_DIR=str(BRIDGE / "templates"),
                        PYTHONDONTWRITEBYTECODE="1")
        for name in ("lib_web_auth.sh", "lib_mqtt_write_controls.sh", "mqtt_templates.cgi"):
            shutil.copyfile(CGI / name, self.root / name)
        text = (CGI / "mqtt_set.cgi").read_text()
        self.assertIn("/var/log/sa02m_install.log", text)
        (self.root / "mqtt_set.cgi").write_text(text.replace("/var/log/sa02m_install.log", "./log"))
        for name in ("timeout", "mosquitto_pub"):
            path = self.root / name
            path.write_text('#!/bin/bash\nprintf "%s\\n" "$*" >> pub.log\n')
            path.chmod(0o700)
        # Refuse to exercise an endpoint that could miss the local shim.
        self.assertIn("if timeout 5 mosquitto_pub ", text)
        auth = self.run_bash("-c", '. ./lib_web_auth.sh; t=$(web_session_create); '
                            'echo "$t"; web_csrf_token_for_session "$t"')
        token, csrf = auth.strip().splitlines()
        self.env.update(HTTP_COOKIE="session_token=" + token, HTTP_X_SA02M_CSRF=csrf)

    def run_bash(self, *args, body="", **env):
        return subprocess.run(["bash", *args], input=body, cwd=self.root, text=True,
                              capture_output=True, check=True, timeout=10,
                              env={**self.env, **env}).stdout

    def test_actual_web_catalog(self):
        for key, count in (("wb-led", 20), ("wb-led-fw-3.8", 22), ("wb-mao4", 8),
                           ("wb-mao4-fw-2.9", 8), ("wb-mao4-20ma", 8),
                           ("wb-mao4-20ma-fw-2.9", 8), ("wb-mrm2-mini-nc", 0), ("wb-dali", 0)):
            raw = self.run_bash("./mqtt_templates.cgi", REQUEST_METHOD="GET", QUERY_STRING="name=" + key)
            data = json.loads(raw.partition("\n\n")[2])
            self.assertTrue(data["ok"])
            rows = [c for c in data["templates"][0]["channels"] if c["web_write"]]
            self.assertEqual(len(rows), count, key)
            for row in rows:
                self.assertFalse(row["readonly"] or row["optional"])
                self.assertIn((row["reg_type"], row["type"]), (("coil", "switch"), ("holding", "range")))
                if row["reg_type"] == "holding":
                    self.assertEqual((row["min"], row["max"]), (0, 100))
                    self.assertEqual(row["scale"], 0.1 if "20ma" in key else 1)

    def test_form_limits(self):
        for name, value, expected in (
                ("rgb_strip", "1", "1"), ("cct1_cct2", "0", "0"),
                ("channels_1_2", "2", None), ("channel_4", "2", None),
                ("channel_1_switch", "0", "0"), ("channel_2_switch", "0.1", None),
                ("channel_1_dimming_level", "099", "99"), ("channel_2_dimming_level", "0.1", None),
                ("channel_1_level", "0.3", "0.3"), ("channel_4_level", "100.0", "100.0"),
                ("channel_1_level", "100.1", None), ("channel_2_level", "1.23", None),
                ("channel_3_level", "1e1", None), ("channel_5_level", "1", None),
                ("channel_1_level_auto_on", "1", None), ("hue_changing", "1", None),
                ("curtain_1_open", "1", None), ("bus_1_power_supply", "1", None)):
            with self.subTest(name=name, value=value):
                self.log.write_text("")
                body = f"device=fixture&control={name}&value={value}"
                raw = self.run_bash("./mqtt_set.cgi", REQUEST_METHOD="POST",
                                    CONTENT_LENGTH=str(len(body)), body=body)
                data = json.loads(raw.partition("\n\n")[2])
                if expected is None:
                    self.assertFalse(data["ok"])
                    self.assertIn(data["error"], ("bad_value", "bad_control"))
                    self.assertEqual(self.log.read_text(), "")
                else:
                    self.assertTrue(data["ok"])
                    self.assertEqual(self.log.read_text(),
                                     "5 mosquitto_pub -h 127.0.0.1 -p 1883 "
                                     f"-t /devices/fixture/controls/{name}/on -m {expected}\n")
