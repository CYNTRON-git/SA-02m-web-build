"""WB command identity across catalogue changes and a controller restart."""

from contextlib import nullcontext
from copy import deepcopy
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.config import api, inventory, models, topics

ON = "devices.capabilities.on_off"
LEVEL = "devices.capabilities.range"


class WbBinding(unittest.TestCase):
    def setUp(self):
        self.doc = {"devices": []}
        self.rows = []
        self.live = {}
        self.revision = 0
        self.module()
        for mocked in (
                patch.object(inventory, "_bridge_yaml", side_effect=lambda: ({"devices": self.rows}, "memory")),
                patch.object(inventory, "bridge_config_fingerprint", side_effect=lambda **kw: self.revision),
                patch.object(inventory, "live_cache_rows", side_effect=lambda ids: self.live),
                patch.object(inventory, "_homeconnect_entries", return_value=[]),
                patch.object(inventory, "_audio_installed", return_value=False),
                patch.object(topics, "_controller_device_id", return_value="controller"),
                patch.object(api, "devices_lock", side_effect=nullcontext),
                patch.object(api, "load_devices", side_effect=lambda: deepcopy(self.doc)),
                patch.object(api, "save_devices", side_effect=lambda doc: self.doc.update(deepcopy(doc)))):
            mocked.start()
            self.addCleanup(mocked.stop)

    def module(self, template="wb-mr6c", serial=200, tag="relay_1"):
        self.revision += 1
        self.rows[:] = [dict(id="hall-west", port="/dev/COM1", type="template", address=38,
                            template=template, wb_serial=serial)]
        self.live["hall-west"] = dict(
            device="hall-west", source="cache", ok=True, observed_at=time.time(),
            poll_location={"com": "COM1", "addr": 38}, controls={"serial": str(serial), tag: "0"}, errors={})

    def card(self, tag="relay_1", mid="hall-west", level=False):
        params = ({"instance": "brightness", "range": {"min": 0, "max": 100, "precision": 1}}
                  if level else {"instance": "on"})
        cap = dict(type=LEVEL if level else ON, mqtt=f"/devices/{mid}/controls/{tag}", parameters=params)
        return dict(id="lamp", name="Kitchen", type="devices.types.light", capabilities=[cap])

    def save(self, card):
        result = api.upsert_device(card)
        self.assertTrue(result["ok"], result)
        return result["device"]["capabilities"][0]

    def attempt(self, registry, expected, *, value=True, level=False):
        action = dict(type=LEVEL if level else ON,
                      state=dict(instance="brightness" if level else "on", value=value))
        results, commands = registry.apply_actions_tracked([{"id": "lamp", "capabilities": [action]}])
        outcome = results[0]["capabilities"][0]
        if expected:
            self.assertEqual(outcome["status"], "DONE")
            self.assertEqual(len(commands), 1)
        else:
            self.assertNotEqual(outcome["status"], "DONE")
            self.assertEqual(commands, [])
        return commands

    def test_deleted_custom_id_blocks_immediately_and_after_restart(self):
        initial = self.card()
        cap = self.save(initial)
        self.assertNotIn("wb_binding", initial["capabilities"][0])
        self.assertEqual(cap["wb_binding"], {"serial": 200, "template": "wb-mr6c"})
        check = inventory.led_readonly_source(follow_changes=True)
        self.assertEqual(check.wb_command_error(cap), "")
        registry = DeviceRegistry(self.doc)
        self.attempt(registry, True)
        self.rows.clear()
        self.revision += 1
        self.assertTrue(check.wb_command_error(cap))
        self.assertTrue(check(cap["mqtt"]))
        self.attempt(registry, False)
        self.attempt(DeviceRegistry(self.doc), False)
        unmarked = self.card()
        self.assertFalse(api.upsert_device(unmarked)["ok"])
        self.assertEqual(self.doc["devices"][0]["capabilities"][0], cap)

    def test_catalogue_observation_is_reused_only_inside_one_build(self):
        cap = self.save(self.card())
        guard = inventory.led_readonly_source(follow_changes=True)
        batch = guard.for_catalogue()
        inventory.live_cache_rows.reset_mock()
        for _ in range(32):
            self.assertFalse(batch(cap["mqtt"], capability=cap))
        self.assertEqual(inventory.live_cache_rows.call_count, 1)
        # The adapter was replaced without a YAML revision change.
        self.live["hall-west"]["controls"]["serial"] = "201"
        self.assertTrue(guard(cap["mqtt"], capability=cap))
        self.assertTrue(guard.for_catalogue()(cap["mqtt"], capability=cap))

    def test_replacement_with_same_profile_needs_an_explicit_selection(self):
        cap = self.save(self.card())
        old_doc = deepcopy(self.doc)
        registry = DeviceRegistry(self.doc)
        self.module(serial=201)
        self.attempt(registry, False)
        self.attempt(DeviceRegistry(self.doc), False)
        stale = deepcopy(old_doc["devices"][0])
        stale["name"] = "Room"
        self.assertFalse(api.upsert_device(stale)["ok"])
        self.assertFalse(api.upsert_device(self.card())["ok"])
        stale["capabilities"][0]["wb_rebind"] = True
        self.assertFalse(api.upsert_device(stale)["ok"])
        current = inventory.led_readonly_source().wb_channel(cap["mqtt"])
        stale["capabilities"][0]["wb_binding"] = current["wb_binding"]
        stale["capabilities"][0].pop("wb_rebind")
        self.assertFalse(api.upsert_device(stale)["ok"])
        self.assertEqual(self.doc, old_doc)
        stale["capabilities"][0]["wb_rebind"] = True
        new_cap = self.save(stale)
        self.assertNotIn("wb_rebind", new_cap)
        self.assertEqual(new_cap["wb_binding"]["serial"], 201)
        self.attempt(DeviceRegistry(self.doc), True)
        self.attempt(registry, False)

    def test_changed_template_and_wire_type_even_with_same_serial_and_topic(self):
        self.module("wb-led-fw-3.8", tag="channel_1")
        cap = self.save(self.card("channel_1"))
        registry = DeviceRegistry(self.doc)
        self.attempt(registry, True)
        self.module("wb-mdm3", tag="channel_1")
        self.attempt(registry, False)
        self.attempt(DeviceRegistry(self.doc), False)
        wrong_type = deepcopy(cap)
        wrong_type["wb_binding"]["template"] = "wb-mdm3"
        self.assertTrue(inventory.led_readonly_source().wb_command_error(wrong_type))
        self.assertFalse(api.upsert_device(self.card("channel_1"))["ok"])

    def test_same_type_different_profile_also_cannot_inherit_an_output(self):
        self.save(self.card())
        registry = DeviceRegistry(self.doc)
        self.module("wb-mr3")
        self.attempt(registry, False)
        self.attempt(DeviceRegistry(self.doc), False)

    def test_unmarked_legacy_commands_are_guarded_without_store_mutation(self):
        raw = self.card()
        self.doc["devices"] = [deepcopy(raw)]
        self.attempt(DeviceRegistry(self.doc), False)
        self.assertFalse(api.upsert_device(raw)["ok"])
        self.assertEqual(self.doc["devices"], [raw])
        picked = deepcopy(raw)
        picked["capabilities"][0].update(wb_rebind=True, wb_binding={"serial": 200, "template": "wb-mr6c"})
        self.save(picked)
        self.attempt(DeviceRegistry(self.doc), True)

    def test_overlap_with_led_readings_never_escapes_wb_policy(self):
        self.live["hall-west"]["controls"].update(di_1="1", temperature="20")
        guard = inventory.led_readonly_source(follow_changes=True)
        for tag in ("di_1", "temperature", "ocp_r", "input_1"):
            cap = self.card(tag)["capabilities"][0]
            self.assertTrue(guard(cap["mqtt"]))
            self.assertTrue(guard.wb_command_error(cap))

    def test_external_broker_labels_and_non_wb_outputs_keep_their_contract(self):
        for mid in ("wb-external", "outside", "mr02m-COM2-4"):
            with self.subTest(mid=mid):
                cap = self.save(self.card("do_1", mid=mid))
                self.assertNotIn("wb_binding", cap)
                self.assertEqual(inventory.led_readonly_source().wb_command_error(cap), "")
                self.attempt(DeviceRegistry(self.doc), True)

    def test_range_shape_and_commands_cannot_bypass_precision_or_bounds(self):
        self.module("wb-mdm3", tag="channel_1")
        cap = self.save(self.card("channel_1", level=True))
        registry = DeviceRegistry(self.doc)
        self.attempt(registry, True, level=True, value=45)
        for value in (1.1, 101, -1, "50", True):
            self.attempt(registry, False, level=True, value=value)
        for invalid in (None, {}, {"min": 0, "max": 255, "precision": 1},
                        {"min": False, "max": 100, "precision": True}):
            altered = deepcopy(cap)
            altered["parameters"]["range"] = invalid
            self.assertTrue(inventory.led_readonly_source().wb_command_error(altered))

    def test_replacement_clears_the_old_state_and_blocks_live_or_retained_reports(self):
        for replacement in (dict(serial=201), dict(template="wb-mr3")):
            with self.subTest(replacement=replacement):
                self.module()
                self.doc = {"devices": []}
                topic = self.save(self.card())["mqtt"]
                saved = deepcopy(self.doc)
                registry = DeviceRegistry(self.doc)
                self.assertTrue(registry.note_mqtt(topic, "0"))
                self.assertTrue(registry.state_blocks_for_topic(topic))
                registry.reload(self.doc)
                self.assertEqual(registry.get_cached(topic), "0")
                self.module(**replacement)
                self.assertFalse(registry.note_mqtt(topic, "1"))
                self.assertFalse(registry.state_blocks_for_topic(topic))
                registry.reload(self.doc)
                self.assertNotIn(topic, registry.subscribe_topics())
                for retained in (True, False):
                    self.assertFalse(registry.note_mqtt(topic, "1", retained=retained))
                    self.assertIsNone(registry.get_cached(topic))
                    self.assertNotIn(topic, registry._mqtt_ts)
                    self.assertNotIn(topic, registry._mqtt_live)
                    self.assertFalse(registry.state_blocks_for_topic(topic))
                    response = registry.query_devices(["lamp"])[0]
                    self.assertEqual(response["error_code"], "DEVICE_UNREACHABLE")
                    self.assertFalse(response["capabilities"])
                self.assertEqual(self.doc, saved)
                current = inventory.led_readonly_source().wb_channel(topic)
                new = self.card()
                new["capabilities"][0].update(wb_rebind=True, wb_binding=current["wb_binding"])
                self.save(new)
                registry.reload(self.doc)
                self.assertIsNone(registry.get_cached(topic))
                self.assertTrue(registry.note_mqtt(topic, "1"))
                self.assertTrue(registry.query_devices(["lamp"])[0]["capabilities"][0]["state"]["value"])

    def test_receiver_swap_cannot_reuse_cache_or_hide_a_separate_valid_alias(self):
        topic = self.save(self.card())["mqtt"]
        registry = DeviceRegistry(self.doc)
        registry.note_mqtt(topic, "0")
        self.module(serial=201)
        other = self.card()
        other["id"] = "replacement"
        self.save(other)
        registry.reload(self.doc)
        self.assertIsNone(registry.get_cached(topic))
        self.assertTrue(registry.note_mqtt(topic, "1"))
        self.assertEqual([d["id"] for d in registry.state_blocks_for_topic(topic)], ["replacement"])
        self.assertEqual(registry.query_devices(["lamp"])[0]["error_code"], "DEVICE_UNREACHABLE")
        self.assertTrue(registry.query_devices(["replacement"])[0]["capabilities"])

    def test_request_does_not_advance_state_or_freshness_before_mqtt_readback(self):
        topic = self.save(self.card())["mqtt"]
        now = [100]
        registry = DeviceRegistry(self.doc, clock=lambda: now[0])
        registry.note_mqtt(topic, "0", retained=True)
        now[0] += 10
        command = self.attempt(registry, True)
        self.assertEqual(command[0][:2], (topic + "/on", "1"))
        self.assertEqual(registry.get_cached(topic), "0")
        self.assertEqual(registry._mqtt_ts[topic], 100)
        self.assertFalse(registry._mqtt_live.get(topic))
        self.assertTrue(registry.note_mqtt(topic, "1"))
        self.assertEqual(registry.get_cached(topic), "1")
        self.assertEqual(registry._mqtt_ts[topic], 110)
        self.assertTrue(registry._mqtt_live[topic])

    def test_cloud_discovery_exposes_only_the_active_button_name(self):
        for profile, tag in (("wb-mr6c", "input_1"), ("wb-dali", "front_panel_button_1"),
                             ("wb-mcm8-hv", "di_1"), ("wb-mwac2_ver2", "input_f1"),
                             ("wb-mir_v3-fw-4.35", "input")):
            with self.subTest(profile=profile):
                self.module(profile, serial=987654321, tag=tag)
                card = self.card(tag)
                card["capabilities"][0]["writable"] = False
                registry = DeviceRegistry({"devices": [card]})
                yandex = registry.discovery_devices("yandex")[0]
                self.assertNotIn("scenario_inputs", yandex)
                cloud = registry.discovery_devices("cloud")[0]
                self.assertEqual(cloud["scenario_inputs"], [tag])
                for secret in ("987654321", "hall-west", "/controls/", "mqtt", "wb_binding"):
                    self.assertNotIn(secret, str(cloud))
                self.assertEqual(registry.discovery_devices("yandex")[0], yandex)
                self.live["hall-west"]["errors"][tag] = "r"
                self.assertNotIn("scenario_inputs", registry.discovery_devices("cloud")[0])

    def test_cloud_requires_fresh_physical_input_and_explicit_state_binding(self):
        tag = "input_1"
        self.module("wb-dali", tag=tag)
        live = self.live["hall-west"]
        live["controls"].update(input_1_counter="3", bus_1_state="0", input_2="1")
        card = self.card(tag)
        registry = DeviceRegistry({"devices": [card]})
        self.assertNotIn("scenario_inputs", registry.discovery_devices("cloud")[0])
        card["capabilities"][0]["writable"] = False
        registry.reload({"devices": [card]})
        self.assertEqual(registry.discovery_devices("cloud")[0]["scenario_inputs"], [tag])
        for change in (dict(ok=False), dict(observed_at=time.time() - 40),
                       dict(controls={"serial": "999", tag: "1"}), dict(controls={"serial": "200"}),
                       dict(controls={"serial": "200", tag: "3"})):
            with self.subTest(change=change), patch.dict(live, change):
                self.assertNotIn("scenario_inputs", registry.discovery_devices("cloud")[0])
        with patch.dict(self.rows[0], wb_serial=None):
            self.assertNotIn("scenario_inputs", registry.discovery_devices("cloud")[0])
        for other in ("bus_1_state", "input_1_counter", "input_2_single_press_counter", "serial"):
            state = self.card(other)
            state["capabilities"][0]["writable"] = False
            registry.reload({"devices": [state]})
            self.assertNotIn("scenario_inputs", registry.discovery_devices("cloud")[0])
        card["capabilities"].append(self.card("input_2")["capabilities"][0])
        registry.reload({"devices": [card]})
        self.assertNotIn("scenario_inputs", registry.discovery_devices("cloud")[0])

    def test_server_owns_stamp_and_does_not_publish_it_in_discovery(self):
        for stamp in (None, 200, {}, {"serial": True, "template": "wb-mr6c"},
                      {"serial": 200.0, "template": "wb-mr6c"}, {"serial": 200, "template": "wb-led"}):
            card = self.card()
            card["capabilities"][0]["wb_binding"] = stamp
            self.assertIsNotNone(models.validate_device(card)[1])
        self.save(self.card())
        same = deepcopy(self.doc["devices"][0])
        same["name"] = "Kitchen 2"
        cap = self.save(same)
        self.assertEqual(cap["wb_binding"]["serial"], 200)
        self.assertNotIn("wb_binding", str(DeviceRegistry(self.doc).discovery_devices()))


if __name__ == "__main__":
    unittest.main()
