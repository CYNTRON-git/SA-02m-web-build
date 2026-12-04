import json
import unittest

from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.common import constants as C
from sa02m_alice.config import models

CAMERA = "devices.types.camera"
VIDEO = "devices.capabilities.video_stream"
URL = "https://media.example.org/test-card/index.m3u8"
MOTION = {"type": "devices.properties.event", "mqtt": "/devices/camera/controls/motion",
          "retrievable": True, "parameters": {"instance": "motion",
          "events": [{"value": "detected"}, {"value": "not_detected"}]}}


class CameraStreamTests(unittest.TestCase):
    def camera(self, **fields):
        return dict({"id": "cam", "name": "Camera", "type": CAMERA,
                     "properties": [MOTION], "capabilities": []}, **fields)

    def call(self, reg, protocols=("hls",), instance="get_stream"):
        return reg.apply_actions([{"id": "cam", "capabilities": [{"type": VIDEO,
            "state": {"instance": instance, "value": {"protocols": list(protocols)}}}]}])

    def test_explicit_source_and_removal(self):
        camera = self.camera(video_stream_url=URL)
        clean, err = models.validate_device(camera)
        self.assertIsNone(err)
        reg = DeviceRegistry({"devices": [clean]})
        card = reg.discovery_devices()[0]
        self.assertNotIn(URL, json.dumps(card))
        self.assertEqual(card["capabilities"], [{"type": VIDEO, "retrievable": False,
                         "reportable": False, "parameters": {"protocols": ["hls"]}}])
        self.assertEqual(card["properties"][0]["parameters"]["instance"], "motion")
        self.assertEqual(reg.query_devices(["cam"])[0]["capabilities"], [])
        result, pubs = self.call(reg)
        self.assertEqual(pubs, [])
        self.assertEqual(result[0]["capabilities"][0], {"type": VIDEO, "status": "DONE",
                         "state": {"instance": "get_stream", "value": {"stream_url": URL, "protocol": "hls"}}})
        for protocols, instance in ((["rtsp"], "get_stream"), (["hls"], "other"), ([], "get_stream")):
            result, pubs = self.call(reg, protocols, instance)
            self.assertEqual(result[0]["capabilities"][0]["status"], "ERROR")
            self.assertNotIn(URL, json.dumps(result))
            self.assertFalse(pubs)
        for fields in ({"video_stream_url": ""}, {}, {"video_stream_url": URL, "alice_visible": False}):
            clean, err = models.validate_device(self.camera(**fields))
            self.assertIsNone(err)
            reg.reload({"devices": [clean]})
            self.assertFalse([cap for d in reg.discovery_devices() for cap in d["capabilities"]])
            self.assertNotIn(URL, json.dumps(self.call(reg)))
        reg.reload({"devices": []})
        self.assertFalse(reg.discovery_devices())

    def test_legacy_motion_and_invalid_sources(self):
        mock = {"type": VIDEO, "mqtt": "/devices/fake/controls/stream", "parameters":{"protocols":["hls"]}}
        self.assertIsNotNone(models.validate_device(self.camera(capabilities=[mock]))[1])
        for url in ("http://media.example.org/a", "https://127.0.0.1/s", "https://host.local/a",
                    "https://user:pass@media.example.org/s", "https://media.example.org/\nlist",
                    "https://media.example.org/s?token=abc", "https://media.example.org:invalid/s", "https://media.example.org/s#part"):
            self.assertIsNotNone(models.validate_device(self.camera(video_stream_url=url))[1], url)
        self.assertIsNotNone(models.validate_device(self.camera(type="devices.types.light", video_stream_url=URL))[1])
        for profile in (C.PROFILE_CLOUD, C.PROFILE_YANDEX):
            reg = DeviceRegistry({"devices":[self.camera(capabilities=[mock])]}, profile=profile)
            self.assertNotIn(mock["mqtt"], reg.mqtt_topics())
            self.assertEqual(reg.discovery_devices(profile)[0]["capabilities"], [])
            reg.note_mqtt(MOTION["mqtt"], "1")
            self.assertEqual(reg.query_devices(["cam"])[0]["properties"][0]["state"]["value"], "detected")
        for query in ("?v=2", "?version=2026.12"):
            self.assertIsNone(models.validate_device(self.camera(video_stream_url=URL+query))[1])
        stream_only = self.camera(properties=[], video_stream_url=URL)
        reg = DeviceRegistry({"devices": [stream_only]})
        self.assertEqual(len(reg.discovery_devices()), 1)
        self.assertNotIn(URL, json.dumps(reg.catalogue_items()))
        stream_only.pop("video_stream_url")
        reg.reload({"devices": [stream_only]})
        self.assertEqual(reg.discovery_devices(), [])
        reg=DeviceRegistry({"devices": [self.camera(video_stream_url=URL)]}, profile=C.PROFILE_CLOUD)
        self.assertNotIn(URL, json.dumps(reg.discovery_devices(C.PROFILE_CLOUD)))
        self.assertNotIn(URL, json.dumps(self.call(reg)))
