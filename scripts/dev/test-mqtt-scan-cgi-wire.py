#!/usr/bin/env python3
"""Real CGI -> real Python driver -> isolated TCP RTU fixture, never a device.

Linux with bash, iproute2 and pyserial. Inside disposable --network none:
ip addr add 192.0.2.1/32 dev lo; python3 scripts/dev/test-mqtt-scan-cgi-wire.py
SCANTEST_ROOT may point at an earlier checkout for before/after comparison.
SCANTEST_OUTPUT may point at an empty temp directory for the NDJSON UI replay.
"""
from pathlib import Path
import contextlib
import json
import os
import socket
import socketserver
import subprocess
import tempfile
import threading
import unittest

ROOT = Path(os.environ.get("SCANTEST_ROOT", Path(__file__).resolve().parents[2]))
CGI = ROOT / "www/network_config/cgi-bin"
HOST = "192.0.2.1"


def packet(data):
    crc = 65535
    for value in data:
        crc ^= value
        for _ in range(8):
            crc = (crc >> 1) ^ (0xa001 if (crc & 1) else 0)
    return bytes(data) + crc.to_bytes(2, "little")


@contextlib.contextmanager
def serve(cls, endpoint, handler):
    errors = []

    class Service(cls):
        def handle_error(self, request, client_address):
            import traceback
            errors.append(traceback.format_exc())

    with Service(endpoint, handler) as server:
        th = threading.Thread(target=lambda: server.serve_forever(poll_interval=.03), daemon=True)
        th.start()
        try:
            yield server
        finally:
            server.shutdown()
            th.join(3)
            if errors:
                raise RuntimeError(errors)


class WireCGI(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        addrs = subprocess.check_output(["ip", "-o", "-4", "addr", "show", "dev", "lo"], text=True)
        if {name for _, name in socket.if_nameindex()} != {"lo"} or HOST + "/32" not in addrs:
            raise RuntimeError("run inside an isolated loopback-only test namespace")
        assert packet(bytes.fromhex("fd4604")).hex() == "fd4604d393"
        cls.tmp = tempfile.TemporaryDirectory()
        cls.addClassCleanup(cls.tmp.cleanup)
        cls.env = {
            **os.environ,
            "SA02M_SESSION_DIR": cls.tmp.name + "/sessions",
            "SA02M_MQTT_SCAN_PY": str(ROOT / "opt/sa02m-modbus-mqtt/mqtt_bus_scan.py"),
            "SA02M_MQTT_SCAN_LEASE_SOCK": cls.tmp.name + "/lease.sock",
            "SA02M_MQTT_SCAN_LEASE_LOG": cls.tmp.name + "/lease.log",
        }
        token, csrf = subprocess.check_output([
            "bash", "-ec",
            '. "$1"; t=$(web_session_create bench); echo "$t"; web_csrf_token_for_session "$t"',
            "_", str(CGI / "lib_web_auth.sh")], env=cls.env, text=True).splitlines()
        cls.env.update(HTTP_COOKIE="session_token=" + token, HTTP_X_SA02M_CSRF=csrf)

    def invoke(self, body, **env):
        data = json.dumps(body).encode()
        proc = subprocess.run(["bash", str(CGI / "mqtt_scan.cgi")], input=data,
            env={**self.env, "CONTENT_LENGTH": str(len(data)), "REQUEST_METHOD": "POST", **env},
            capture_output=True, timeout=15, check=True)
        head, _, raw = proc.stdout.decode().partition("\n\n")
        self.assertIn("application/x-ndjson", head)
        return [json.loads(x) for x in raw.splitlines() if x], raw

    def wire(self, name, sequence, status, *, legacy=False, conflict=None, reason=None):
        trace, leases = [], []
        count = 0
        fc = 0x60 if legacy else 0x46
        profile = "legacy" if legacy else "modern"
        expected = [x for x in sequence if isinstance(x, tuple)]
        blocked = set(conflict or {})
        allowed = [(addr, sn) for addr, sn in expected if addr not in blocked]

        class Gateway(socketserver.StreamRequestHandler):
            def handle(inner):
                nonlocal count
                inner.request.settimeout(4)
                while True:
                    head = inner.rfile.read(2)
                    if not head:
                        break
                    req = head + inner.rfile.read(3 if head[0] == 253 else 6)
                    trace.append(req.hex())
                    if req != packet(req[:-2]):
                        raise AssertionError("bad master CRC")
                    if head[0] == 253:
                        if req[2] == 4:     # tolerate old master END for negative baseline
                            continue
                        entry = sequence[count] if count < len(sequence) else None
                        count += 1
                        if entry == "END":
                            inner.wfile.write(packet(bytes([253, fc, 4])))
                        elif entry == "BADCRC":
                            r = packet(bytes([253, fc, 4]))
                            inner.wfile.write(r[:-1] + bytes([r[-1] ^ 1]))
                        elif isinstance(entry, tuple):
                            addr, sn = entry
                            frame = packet(bytes([253, fc, 3]) + sn.to_bytes(4, "big") + bytes([addr]))
                            inner.wfile.write(b"\xff\xff" + frame)
                    else:
                        # Respond to read-only identity probe only. No driver implementation reused.
                        if head[1] == 4 and req[2:6] == bytes.fromhex("00000001"):
                            inner.wfile.write(packet(bytes([head[0], 4, 2, 0, 15])))
                        elif head[1] == 3 and req[2:6] == bytes.fromhex("0122000C"):
                            inner.wfile.write(packet(bytes([head[0], 0x83, 2])))
                        elif head[1] not in (3, 4):
                            raise AssertionError("unexpected command " + req.hex())

        class Lease(socketserver.StreamRequestHandler):
            def handle(inner):
                inner.request.settimeout(12)
                leases.append(json.loads(inner.rfile.readline()))
                inner.wfile.write(b'{"ok":true}\n')
                assert not inner.rfile.read(1), "lease must close"

        with tempfile.TemporaryDirectory(dir=self.tmp.name) as tmp:
            sock = str(Path(tmp) / "lease.sock")
            with serve(socketserver.UnixStreamServer, sock, Lease), serve(socketserver.TCPServer, (HOST, 0), Gateway) as gateway:
                params = {"via": "gateway", "host": HOST, "tcp_port": gateway.server_address[1], "phase": "fast"}
                if legacy:
                    params["fast_profile"] = profile
                rows, raw = self.invoke(params, SA02M_MQTT_SCAN_LEASE_SOCK=sock)
        print(f"{name}: wire={','.join(trace)} done={rows[-1].get('fast_scan')}", flush=True)
        self.assertEqual(leases, [{k: params[k] for k in ("via", "host", "tcp_port")}])
        self.assertEqual(trace, [
            packet(bytes([253, fc, 1 if i == 0 else 2])).hex() for i in range(len(sequence))
        ] + [packet(bytes([a, *probe])).hex() for a, _ in allowed
             for probe in ((3, 1, 0x22, 0, 12), (4, 0, 0, 0, 1))])
        self.assertEqual([x.get("event") for x in rows].count("done"), 1)
        done = rows[-1]
        self.assertTrue(done["ok"])
        self.assertEqual(done["event"], "done")
        summary = {"status": status, "hits": len(expected), "profile": profile}
        if reason:
            summary["reason"] = reason
        if conflict:
            summary["address_conflicts"] = [{"addr": a, "serials": sorted(s)} for a,s in conflict.items()]
        self.assertEqual(done.get("fast_scan"), summary)
        self.assertEqual([(d["addr"], d["fast_serial"], d["fast_serial_profile"]) for d in done["devices"]],
                         [(a, s, profile) for a, s in allowed])
        self.assertEqual([r["device"] for r in rows if r.get("event") == "device"], done["devices"])
        if os.environ.get("SCANTEST_OUTPUT"):
            (Path(os.environ["SCANTEST_OUTPUT"]) / (name + ".ndjson")).write_text(raw)

    def test_empty(self):
        self.wire("empty", ["END"], "empty")

    def test_silence(self):
        self.wire("silent", [None], "timeout", reason="no_response")

    def test_complete(self):
        self.wire("complete", [(12, 0x80ff0001), "END"], "complete")

    def test_partial(self):
        self.wire("partial", [(12, 0x80ff0001), None], "partial", reason="no_response")

    def test_bad_crc(self):
        self.wire("crc", ["BADCRC"], "partial", reason="crc")

    def test_legacy_empty(self):
        self.wire("legacy_empty", ["END"], "empty", legacy=True)

    def test_legacy_complete(self):
        self.wire("legacy_complete", [(11, 0x0e0ac35a), "END"], "complete", legacy=True)

    def test_conflict(self):
        self.wire("conflict", [(12, 0x80ff0001), (12, 0xffff0002), (15, 0xff00ff03), "END"],
            "complete", conflict={12: [0x80ff0001, 0xffff0002]})

    def test_invalid_no_gateway(self):
        params = {"via":"gateway", "host":HOST, "tcp_port":1, "phase":"fast", "fast_profile":"bad"}
        for update in ({}, {"phase":"standard", "fast_profile":"legacy"}):
            rows, _ = self.invoke({**params, **update})
            self.assertIn("invalid scan parameters", rows[-1]["error"])
        rows, _ = self.invoke(params, HTTP_COOKIE="")
        self.assertEqual(rows[-1]["error"], "unauthorized")
        rows, _ = self.invoke(params, HTTP_X_SA02M_CSRF="")
        self.assertEqual(rows[-1]["error"], "csrf")


if __name__ == "__main__":
    unittest.main(verbosity=2)
