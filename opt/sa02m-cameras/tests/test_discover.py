"""Camera discovery operates on one address, using only bounded media metadata."""
import io
import json
from pathlib import Path
import socket
import sys
import unittest
from unittest.mock import patch, MagicMock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import discover


HOST = "192.168.50.24"
ROOT = f"rtsp://{HOST}:554"
PAGE = (f'<title>luckfox-ultraw</title> <a href="{ROOT}/live/0">main</a> '
        f'<a href="{ROOT}/live/1">sub</a> {ROOT}/live/1 <code>sample-private</code>').encode()
# Only the H.264 SPS and media formats observed on the bench.
MAIN = "Z2QQMqwbGqAkAKOm4CAgKAAAAwAIAAADAZR4RCNQ"
SUB = "Z2QQKKwbGqCwEmm4CAgKAAADAAIAAAMAeR4RCNQ="
FIB = b"""Local:
    |-- 127.0.0.1
       /32 host LOCAL
    |-- 192.168.50.60
       /32 host LOCAL
    |-- 192.168.50.63
       /32 link BROADCAST
"""


def sdp(sps=SUB, *, encoding="H264", audio="PCMA"):
    return (f"v=0\r\ns=sample-private\r\nm=video 0 RTP/AVP 96\r\na=rtpmap:96 {encoding}/90000\r\n"
            f"a=fmtp:96 packetization-mode=1;sprop-parameter-sets={sps},aO8xshs=\r\n"
            f"m=audio 0 RTP/AVP 97\r\na=rtpmap:97 {audio}/8000/1\r\n").encode()


class CameraDiscovery(unittest.TestCase):
    def setUp(self):
        for item in (patch.object(sys, "platform", "linux"),
                     patch("builtins.open", side_effect=lambda *a: io.BytesIO(FIB))):
            item.start()
            self.addCleanup(item.stop)

    def discover(self, *responses):
        with patch.object(discover, "_exchange", side_effect=responses) as exchange:
            result = discover.discover(HOST)
        self.requests = [call.args[2] for call in exchange.call_args_list]
        self.assertEqual(len({call.args[3] for call in exchange.call_args_list}), 1)
        for call in exchange.call_args_list:
            host, port, req, _ = call.args
            self.assertEqual(host, HOST)
            self.assertIn(port, (80, 554))
            self.assertTrue(req.startswith((b"GET / HTTP", b"POST /onvif/media_service HTTP",
                                            f"DESCRIBE {ROOT}/".encode())))
            self.assertNotIn(b"Authorization", req)
            self.assertNotIn(b"Cookie", req)
        self.assertNotIn("sample-private", json.dumps(result))
        return result

    def test_luckfox_advertised_profiles_and_cropped_sps(self):
        out = self.discover((200, PAGE), (200, sdp(MAIN)), (200, sdp(SUB)))
        self.assertIsNone(out["error"])
        self.assertEqual(out["name"], "Luckfox Ultra W")
        self.assertEqual(out["host"], HOST)
        self.assertEqual(out["recommended"], "/live/1")
        self.assertEqual([(p["path"], p["width"], p["height"], p["fps"]) for p in out["profiles"]],
                         [("/live/0", 2304, 1296, None), ("/live/1", 704, 576, None)])
        self.assertTrue(all(p["audio"] == "PCMA" and p["supported"] for p in out["profiles"]))
        self.assertEqual(len(self.requests), 3)
        self.assertTrue(self.requests[1].startswith(f"DESCRIBE {ROOT}/live/0 RTSP/1.0\r\n".encode()))
        self.assertTrue(self.requests[2].startswith(f"DESCRIBE {ROOT}/live/1 RTSP/1.0\r\n".encode()))

    def test_denied_hosts_never_connect(self):
        with patch.object(discover, "_exchange") as network:
            for host in (None, True, 123, "127.0.0.1", "127.1", "192.168.50.60", "192.168.50.63",
                         "192.168.1.0", "192.168.0.255", "169.254.169.254", "172.32.1.2", "10.00.0.1",
                         "localhost", "::1", "0.0.0.0", "10.1.1.1:554", "10.1.1.1\n", "10.1.1.1@10.1.1.2",
                         "10.2.2.2/24", "10.2.2.2/?query=1", "192.0.2.1", "224.1.0.1", "8.8.8.8"):
                with self.subTest(host=host):
                    self.assertEqual(discover.discover(host)["error"], "invalid_host")
            with patch("builtins.open", side_effect=PermissionError):
                self.assertFalse(discover.validate_host(HOST))
            network.assert_not_called()

    def test_only_same_camera_paths_and_numeric_port(self):
        malicious = [f"{ROOT}/a/{x}" for x in ("..", "%2e", "$evil", "x/a#z", "b?a=c", "a@b", "x" * 240)]
        malicious.extend(("rtsp://other.example/live", f"rtsp://{HOST}0/live", f"rtsp://{HOST}:555/live",
                          f"rtsp://sample-private@{HOST}/stream", f"rtsp://{HOST}:554@other/stream"))
        page = " ".join(malicious + [f"rtsp://{HOST}/allowed"]).encode()
        out = self.discover((200, page), (200, sdp()))
        self.assertEqual(out["recommended"], "/allowed")
        self.assertEqual(len(self.requests), 2)
        self.assertTrue(self.requests[-1].startswith(f"DESCRIBE {ROOT}/allowed ".encode()))

    def test_only_confirmed_video_and_no_credentials(self):
        main = self.discover((200, PAGE), (200, sdp(MAIN)), (404, b""))
        self.assertEqual(main["recommended"], "")
        self.assertIsNone(main["error"])
        self.assertTrue(main["profiles"][0]["supported"])
        self.assertEqual(main["profiles"][0]["path"], "/live/0")
        self.assertEqual(len(main["profiles"]), 1)
        for response, code in (((401, b"sample-private"), "auth_required"),
                               ((302, b"sample-private"), "no_profiles"),
                               ((200, b"v=0\nm=audio 0 RTP/AVP 8"), "no_profiles"),
                               (TimeoutError(), "timeout"), (OSError(), "unavailable")):
            out = self.discover((200, PAGE), response, response)
            self.assertEqual(out["error"], code)
            self.assertEqual(out["recommended"], "")
            self.assertEqual(out["profiles"], [])

    def test_unknown_camera_does_not_expose_host_in_name(self):
        result = self.discover((200, ROOT.encode() + b"/stream"), (200, sdp()))
        self.assertEqual(result["host"], HOST)
        self.assertEqual(result["name"], "")

    def test_h264_clock_is_strict_and_sdp_metadata_belongs_to_selected_payload(self):
        for invalid in (b"H264/0", b"H264/8000", b"H264/90000/2"):
            self.assertIsNone(discover._profile("/test", sdp().replace(b"H264/90000", invalid), {}))
        raw = sdp().replace(b"RTP/AVP 96", b"RTP/AVP 96 98").replace(
            b"a=rtpmap:96", b"a=rtpmap:98 H265/90000\r\na=rtpmap:96")
        wrong_sps = f"a=fmtp:98 sprop-parameter-sets={MAIN},fake\r\n".encode()
        raw = raw.replace(b"m=audio", wrong_sps + b"a=framesize:98 800-480\r\nm=audio")
        chosen = discover._profile("/test", raw, {})
        self.assertTrue(chosen["supported"])
        self.assertEqual((chosen["width"], chosen["height"]), (704, 576))

    def test_exclude_profiles_requiring_a_separate_audio_rendition(self):
        for codec in ("AAC", "MPEG4-GENERIC", "opus", "MP4A-LATM"):
            raw = sdp(audio=codec)
            result = self.discover((200, PAGE), (200, sdp(MAIN)), (200, raw))
            self.assertEqual(result["recommended"], "")
            self.assertIsNone(result["error"])
            self.assertTrue(result["profiles"][0]["supported"])
            self.assertFalse(result["profiles"][1]["supported"])
            self.assertEqual(result["profiles"][1]["audio"], codec.upper())
        extra = sdp() + b"m=audio 0 RTP/AVP 99\r\na=rtpmap:99 OPUS/48000/2\r\n"
        result = self.discover((200, PAGE), (200, extra), (200, extra))
        self.assertEqual(result["error"], "unsupported_codec")
        self.assertEqual(result["recommended"], "")

    def test_unknown_codec_does_not_echo_camera_strings(self):
        out = self.discover((200, PAGE), (200, sdp(encoding="H265")),
                            (200, sdp(encoding="sample-private", audio="sample-private")))
        self.assertEqual(out["error"], "unsupported_codec")
        self.assertEqual(out["recommended"], "")
        self.assertEqual([p["codec"] for p in out["profiles"]], ["H265", "UNKNOWN"])
        self.assertEqual(out["profiles"][1]["audio"], "UNKNOWN")
        self.assertFalse(any(p["supported"] for p in out["profiles"]))

    def test_invalid_sps_optional_metadata_and_bounded_profile_count(self):
        self.assertIsNone(discover._profile("/test", sdp("Zw=="), {})["width"])
        raw = sdp("A").replace(b"m=audio", b"a=framesize:96 1024-576\r\na=framerate:29.97\r\nm=audio")
        many = " ".join(f"{ROOT}/path{i}" for i in range(100)).encode()
        result = self.discover((200, many), *[(200, raw)] * discover.MAX_PATHS)
        self.assertEqual(len(self.requests), 1 + discover.MAX_PATHS)
        self.assertEqual(result["profiles"][0]["fps"], 29.97)
        self.assertEqual(result["profiles"][0]["width"], 1024)

    def test_single_http_media_service_and_verified_result(self):
        profile = (f'<r xmlns:m="{discover.MEDIA_NS}" xmlns:t="{discover.SCHEMA_NS}">'
                   '<m:Profiles token="main"><t:VideoEncoderConfiguration><t:Width>1280</t:Width>'
                   '<t:Height>720</t:Height><t:FrameRateLimit>25</t:FrameRateLimit>'
                   '</t:VideoEncoderConfiguration></m:Profiles><m:Profiles token="sub"/></r>').encode()
        def uri(endpoint):
            return f'<r xmlns:t="{discover.SCHEMA_NS}"><t:Uri>{endpoint}</t:Uri></r>'.encode()
        result = self.discover((200, b""), (200, profile), (200, uri(ROOT + "/ch01")),
                               (200, uri("rtsp://example.org/missing")), (200, sdp("Zw==")))
        self.assertEqual(result["recommended"], "/ch01")
        self.assertEqual(result["profiles"][0]["fps"], 25)
        self.assertEqual(result["profiles"][0]["height"], 720)
        self.assertIn(b"GetProfiles", self.requests[1])
        self.assertIn(b"GetStreamUri", self.requests[2])
        self.assertEqual(len(self.requests), 5)

    def test_reject_expansion_and_non_profile_xml(self):
        for doc in (b"<!DOCTYPE test><test/>", b"<!ENTITY a 'test'>", b"\x00<x/>", b"<broken"):
            out = self.discover((200, b""), (200, doc), (200, sdp()), (404, b""))
            self.assertEqual(out["recommended"], "/live/1")
            self.assertEqual(len(self.requests), 4)

    def test_bounded_exchange_and_no_redirect(self):
        def exchange(*parts, port=80):
            sock = MagicMock()
            sock.__enter__.return_value = sock
            sock.recv.side_effect = parts
            with patch.object(socket, "socket", return_value=sock):
                return discover._exchange(HOST, port, b"request", discover.time.monotonic() + 1)
        for response in (b"HTTP/1.0 200 OK\r\nContent-Length: 4\r\n\r\nx",
                         b"HTTP/1.0 200 OK\r\nContent-Length: 1\r\nContent-Length: 1\r\n\r\nx",
                         b"HTTP/1.0 200 OK\r\nContent-Length: 999999\r\n\r\n",
                         b"HTTP/1.1 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n4\r\nx\r\n",
                         b"HTTP/1.0 200 OK\r\n\r\n" + b"a" * 65540):
            with self.assertRaises(ValueError):
                exchange(response, b"")
        self.assertEqual(exchange(b"HTTP/1.0 302 redirect\r\nLocation: local\r\n\r\n"), (302, b""))
        self.assertEqual(exchange(b"HTTP/1.0 200 OK\r\nTransfer-Encoding: chunked\r\n\r\n",
                                  b"3\r\nyes\r\n0\r\n\r\n", b""), (200, b"yes"))
        self.assertEqual(exchange(b"RTSP/1.0 200 OK\r\nContent-Length: 2\r\n\r\n", b"ok", port=554),
                         (200, b"ok"))
        with patch.object(socket, "socket") as fn:
            with self.assertRaises(TimeoutError):
                discover._exchange(HOST, 80, b"", 0)
            fn.return_value.__enter__.return_value.connect.assert_not_called()


if __name__ == "__main__":
    unittest.main()
