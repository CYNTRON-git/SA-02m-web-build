"""Exercise the persisted sensor profiles through discovery, query and live MQTT."""
import copy
import unittest

from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.common import constants as C
from sa02m_alice.config import models


def device(instance, unit=None, *, local=False):
    parameters = {"instance": instance}
    item = {"type": "devices.properties.float", "mqtt": "/devices/probe/controls/reading",
            "parameters": parameters, "reportable": True, "retrievable": True}
    if unit is not None:
        parameters["unit"] = unit
    if local:
        item["cloud_only"] = True
    return {"id": "probe", "name": "Probe", "type": "devices.types.sensor",
            "capabilities": [], "properties": [item]}


class EnvironmentalBindings(unittest.TestCase):
    def test_meter_units_discovery_and_real_values(self):
        for instance, unit in models.MEASUREMENT_UNITS.items():
            with self.subTest(instance=instance):
                dev = device(instance, unit)
                clean, error = models.validate_device(dev)
                self.assertIsNone(error)
                self.assertIsNotNone(models.validate_device(device(instance, "unit.watt"))[1])
                reg = DeviceRegistry({"devices": [clean]}, profile=C.PROFILE_YANDEX)
                prop = reg.discovery_devices()[0]["properties"][0]
                self.assertEqual(prop["parameters"], dev["properties"][0]["parameters"])
                topic = dev["properties"][0]["mqtt"]
                for payload, valid in (("12.5", True), ("-1", False), ("nan", False),
                                       ("0", not instance.startswith("pm")),
                                       ("101", instance != "food_level")):
                    reg.note_mqtt(topic, payload)
                    blocks = reg.state_blocks_for_topic(topic)
                    query = reg.query_devices(["probe"])[0]["properties"]
                    self.assertEqual(bool(blocks), valid)
                    self.assertEqual(bool(query), valid)
                    if valid:
                        self.assertEqual(query[0]["state"], {"instance": instance, "value": float(payload)})

    def test_local_measurements_and_rain_contact_do_not_create_empty_alice_cards(self):
        for instance, unit in {**models.LOCAL_MEASUREMENT_UNITS, "rain": None}.items():
            with self.subTest(instance=instance):
                dev = device(instance, unit, local=True)
                prop = dev["properties"][0]
                if instance == "rain":
                    prop["type"] = "devices.properties.event"
                    prop["parameters"]["events"] = [{"value": "dry"}, {"value": "wet"}]
                clean, error = models.validate_device(dev)
                self.assertIsNone(error)
                unflagged = copy.deepcopy(dev)
                del unflagged["properties"][0]["cloud_only"]
                self.assertIsNotNone(models.validate_device(unflagged)[1])
                for profile in (C.PROFILE_CLOUD, C.PROFILE_YANDEX):
                    reg = DeviceRegistry({"devices": [clean]}, profile=profile)
                    self.assertEqual(reg.discovery_devices(C.PROFILE_YANDEX), [])
                    if profile == C.PROFILE_YANDEX:
                        self.assertNotIn(prop["mqtt"], reg.mqtt_topics())
                        continue
                    self.assertEqual(reg.discovery_devices(profile)[0]["properties"][0]["parameters"], prop["parameters"])
                    for raw in ("0", "1"):
                        reg.note_mqtt(prop["mqtt"], raw)
                        state = reg.state_blocks_for_topic(prop["mqtt"])[0]["properties"][0]["state"]
                        expected = {"0": "dry", "1": "wet"}[raw] if instance == "rain" else float(raw)
                        self.assertEqual(state, {"instance": instance, "value": expected})
