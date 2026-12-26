"""Cloud alert evidence from MQTT sensor publications."""
import copy
import json
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(os.path.dirname(__file__), "..")))
from sa02m_alice.client import auto_provision as auto
from sa02m_alice.client import main
from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.client.state_sender import StateSender
from sa02m_alice.common import constants as C, config_store
if __package__:
    from .test_mqtt_reconnect_run import _RunHarness
else:
    from test_mqtt_reconnect_run import _RunHarness

MID = "dtv-COM4-3"
BASE = "/devices/" + MID + "/controls/"


def reading(instance, value, kind="float"):
    return {"id": "d", "properties": [{"type": "devices.properties." + kind,
                                      "state": {"instance": instance, "value": value}}]}


def states(frames):
    return [(frame["origin"], prop["state"]["instance"], prop["state"]["value"])
            for frame in frames for dev in frame["payload"]["devices"] for prop in dev.get("properties", [])]


class SensorEvidence(unittest.TestCase):
    def test_cloud_discovery_qualifies_equivalent_co2_only(self):
        for control in ("eco2_bme680", "eco2_zmod", "unknown"):
            device = auto.build_dtv(MID, ["eco2_zmod"])
            device["properties"][0]["mqtt"] = BASE + control
            for profile in (C.PROFILE_CLOUD, C.PROFILE_YANDEX):
                reg = DeviceRegistry({"devices": [device]}, profile=profile)
                row = reg.discovery_devices(profile=profile)[0]["properties"][0]
                self.assertNotIn("/devices/", json.dumps(row))
                if profile == C.PROFILE_CLOUD and control != "unknown":
                    self.assertIs(row.get("estimated"), True)
                else:
                    self.assertNotIn("estimated", row)

    def test_appliance_door_flag_only_in_cloud_on_verified_topics(self):
        for mid in ("hc-oven", "hc-", "window"):
            item = {"type": "devices.properties.event", "mqtt": "/devices/"+mid+"/controls/door_open",
                    "parameters": {"instance": "open"}}
            for profile in (C.PROFILE_CLOUD, C.PROFILE_YANDEX):
                reg = DeviceRegistry({"devices": [{"id": "d", "properties": [item]}]}, profile=profile)
                row = reg.discovery_devices(profile=profile)[0]["properties"][0]
                self.assertNotIn("mqtt", row)
                self.assertEqual(row.get("appliance_door"), True if profile == C.PROFILE_CLOUD and mid == "hc-oven" else None)

    def test_dtv_distance_in_metres_cloud_only(self):
        for source in ("moving_distance", "detect_distance"):
            _, added = auto.provision({"devices": []}, MID, {BASE+"presence", BASE+source})
            dev = added[0]
            self.assertEqual(len(dev["properties"]), 2)
            prop = dev["properties"][1]
            self.assertEqual(prop["mqtt"], BASE+source)
            self.assertIs(prop["cloud_only"], True)
            for profile in (C.PROFILE_CLOUD, C.PROFILE_YANDEX):
                reg = DeviceRegistry({"devices": [dev]}, profile=profile)
                reg.note_mqtt(BASE+source, "137")
                blocks = reg.state_blocks_for_topic(BASE+source)
                if profile == C.PROFILE_CLOUD:
                    self.assertEqual(blocks[0]["properties"][0]["state"], {"instance": "target_distance", "value": 1.37})
                else:
                    self.assertEqual(blocks, [])

    def test_absent_ambiguous_or_custom_distances_are_untouched(self):
        for topics in (None, ["presence"], [BASE+"presence", BASE+"detect_distance/meta/type"]):
            device = auto.build_dtv(MID, topics)
            self.assertTrue(all(p["parameters"]["instance"] != "target_distance" for p in device["properties"]))
        self.assertIsNone(auto.build_dtv(MID, ["detect_distance"]))
        dev = auto.build_dtv(MID, ["presence"])
        mixed = copy.deepcopy(dev)
        mixed["properties"].append(auto._motion_prop("dtv-COM2-1", "presence"))
        custom = copy.deepcopy(dev)
        custom["properties"].append(auto._float_prop(MID, "x", "target_distance", "unit.length.meter", None))
        for devices in ([dev, copy.deepcopy(dev)], [mixed], [custom]):
            doc = {"devices": devices}
            before = copy.deepcopy(doc)
            self.assertEqual(auto.provision(doc, MID, ["detect_distance"])[1], [])
            self.assertEqual(doc, before)

    def test_existing_mapping_gains_distance_once_in_place(self):
        dev = auto.build_dtv(MID, ["presence"])
        dev.update(name="Пользователь", room_id="room")
        before = copy.deepcopy(dev)
        doc = {"devices": [dev]}
        for count in (1, 0):
            self.assertEqual(len(auto.provision(doc, MID, ["moving_distance", "detect_distance"])[1]), count)
        self.assertEqual(dev["properties"].pop()["mqtt"], BASE+"detect_distance")
        self.assertEqual(dev, before)

    def test_split_dtv_extends_only_the_unique_presence_card(self):
        climate = auto.build_dtv(MID, ["presence", "temp_bme280"])
        temp = auto.build_dtv(MID, ["temp_bme280"])
        buzzer = {"type": "devices.types.other", "capabilities": [
            {"mqtt": BASE+"buzzer", "parameters": {"instance": "on"}}]}
        doc = {"devices": [temp, climate, buzzer]}
        before = copy.deepcopy(doc)
        for expected in ([climate], []):
            _, changed = auto.provision(doc, MID, ["detect_distance"])
            self.assertEqual(changed, expected)
        distance = climate["properties"].pop()
        self.assertEqual(distance["mqtt"], BASE+"detect_distance")
        self.assertTrue(distance["cloud_only"])
        self.assertEqual(doc, before)

    def test_split_dtv_respects_ambiguous_presence_and_manual_distance(self):
        climate = auto.build_dtv(MID, ["presence", "temp_bme280"])
        for sibling in (auto._motion_prop(MID, "presence"),
                        auto._float_prop(MID, "manual", "target_distance", "unit.length.meter", None),
                        auto._float_prop(MID, "moving_distance", "other", "unit.length.meter", None),
                        auto._float_prop(MID, "presence", "other", "unit.percent", None)):
            split = auto.build_dtv(MID, ["temp_bme280"])
            split["properties"].append(sibling)
            doc = {"devices": [climate, split]}
            before = copy.deepcopy(doc)
            self.assertEqual(auto.provision(doc, MID, ["detect_distance"])[1], [])
            self.assertEqual(doc, before)

    def test_late_published_distance_is_discovered_and_never_synthesised(self):
        doc = {"devices": []}
        with tempfile.TemporaryDirectory() as td:
            p = auto.AutoProvisioner(load=lambda: doc, save=doc.update,
                                     path=os.path.join(td, "d.json"), settle_s=0)
            p.note("/devices/"+MID+"/meta/name", "DTV")
            p.note(BASE+"presence", "0")
            self.assertTrue(p.tick())
            p.note(BASE+"detect_distance/meta/type", "value")
            p.note(BASE+"detect_distance", "")
            p.note(BASE+"detect_distance", "NaN")
            self.assertFalse(p.tick())
            p.note(BASE+"detect_distance", "130")
            self.assertTrue(p.tick())
            self.assertEqual(doc["devices"][0]["properties"][-1]["scale"], .01)

    def test_retained_outside_grace_is_never_live_for_cloud(self):
        self.assertTrue(main._suppress_retained(True, True, False))
        self.assertFalse(main._suppress_retained(False, True, False))
        self.assertFalse(main._suppress_retained(True, False, True))

    def test_snapshot_does_not_spend_cloud_sensor_budget(self):
        for cloud in (True, False):
            frames, clock = [], [500.]
            sender = StateSender(frames.append, cloud=cloud, clock=lambda: clock[0])
            sender._stopped = False
            sender.offer_snapshot([reading("co2_level", 600), reading("temperature", 23)])
            sender.flush_now()
            clock[0] += 1
            sender.offer([reading("co2_level", 1500)])
            sender.flush_now()
            expected = [("snapshot", "co2_level", 600), ("snapshot", "temperature", 23)]
            self.assertEqual(states(frames), expected + ([("live", "co2_level", 1500)] if cloud else []))

    def test_cloud_pulse_retains_its_distance_and_air_waits_for_normal_flush(self):
        frames = []
        sender = StateSender(frames.append, cloud=True, clock=lambda: 500.)
        sender._stopped = False
        sender.offer([reading("co2_level", 1200), reading("motion", "detected", "event"),
                      reading("target_distance", 1.24), reading("motion", "not_detected", "event"),
                      reading("target_distance", 0)])
        sender._tick()
        self.assertEqual(states(frames[:1]), [("live", "motion", "detected"), ("live", "target_distance", 1.24)])
        self.assertEqual(states(frames[1:]), [("live", "motion", "not_detected"), ("live", "target_distance", 0)])
        frames.clear()
        sender.flush_now()
        self.assertEqual(states(frames), [("live", "co2_level", 1200)])

    def test_disconnect_clears_only_this_device_queued_cloud_values_and_budget(self):
        frames = []
        sender = StateSender(frames.append, cloud=True, clock=lambda: 500.)
        sender._stopped = False
        sender.offer([reading("motion", "detected", "event"), reading("co2_level", 1540),
                      reading("motion", "not_detected", "event"),
                      dict(reading("temperature", 19), id="d:other")])
        sender.offer_snapshot([{"id": "d", "error_code": C.ERR_DEVICE_UNREACHABLE}])
        sender.flush_now()
        self.assertEqual(states(frames), [("live", "temperature", 19)])
        self.assertEqual(frames[0]["payload"]["devices"][0]["error_code"], C.ERR_DEVICE_UNREACHABLE)
        frames.clear()
        sender.offer([reading("co2_level", 1540), dict(reading("temperature", 19), id="d:other")])
        sender.flush_now()
        self.assertEqual(states(frames), [("live", "co2_level", 1540)])

    def test_fast_flush_cannot_discard_cloud_link_loss(self):
        frames = []
        sender = StateSender(frames.append, cloud=True, clock=lambda: 500.)
        sender._stopped = False
        sender.offer([reading("open", "opened", "event")])
        sender.offer_snapshot([{"id": "d", "error_code": C.ERR_DEVICE_UNREACHABLE}])
        sender._tick()
        sender.flush_now()
        self.assertEqual(len(frames), 1)
        self.assertEqual(frames[0]["payload"]["devices"][0]["error_code"], C.ERR_DEVICE_UNREACHABLE)

    def test_cloud_edges_survive_one_batch_and_repeats_stay_bounded(self):
        frames = []
        sender = StateSender(frames.append, cloud=True, clock=lambda: 500.)
        sender._stopped = False
        sender.offer([reading("open", "opened", "event")])
        sender.offer([reading("open", "closed", "event")])
        sender.flush_now()
        self.assertEqual(states(frames), [("live", "open", "opened"), ("live", "open", "closed")])
        frames.clear()
        for n in range(2000):
            sender.offer([reading("temperature", n), reading("open", bool(n%2), "event")])
        sender.flush_now()
        self.assertLessEqual(len(frames), 33)
        self.assertIn(("live", "temperature", 1999), states(frames))
        self.assertEqual(states(frames)[-1], ("live", "open", True))


class CloudStart(_RunHarness):
    PROFILE = C.PROFILE_CLOUD

    def test_real_first_second_publication_and_late_retained(self):
        doc = {"rooms": [], "devices": [auto.build_dtv(MID, ["eco2_zmod"])]}
        config_store.save_devices(doc, C.DEVICES_CONF)

        def script(n, clock):
            if n == 1:
                self.paho().deliver(BASE + "eco2_zmod", "500", retain=True)
                self.paho().deliver(BASE + "eco2_zmod", "1500", retain=False)
            if n == 2:
                self.paho().deliver(BASE + "eco2_zmod", "2200", retain=True)
            if n == 3:
                main._stop.set()
        self.assertEqual(self.run_client(script), 0)
        frames = [d for e, d in self.sio().emits if e == C.EVT_DEVICE_STATE]
        self.assertEqual([v for origin, _, v in states(frames) if origin == "live"], [1500])
