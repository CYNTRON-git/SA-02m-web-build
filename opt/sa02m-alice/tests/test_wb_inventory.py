"""WB picker and binding-policy tests. No broker, bus or on-disk configuration."""

import copy
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_alice.config import api, bridge_roster, inventory, models, topics, wb_inventory as wb


def device(key="wb-mr6c", address=38, mid="hall-west"):
    return dict(id=mid, name="Hall", type="template", template=key, port="/dev/COM1",
                address=address, wb_serial=10000 + address, baudrate=9600, stopbits=2)


def sample(dev, **values):
    controls = dict(serial=str(dev.get("wb_serial", 123)))
    controls.update(values)
    return dict(device=dev["id"], source="cache", ok=True, observed_at=time.time(),
                poll_location=dict(com="COM1", addr=dev["address"]), controls=controls, errors={})


def channel_map(entry):
    return {ch["tag"]: ch for group in entry["channels"].values() for ch in group}


def binding(tag, mid="hall-west", **changes):
    item = dict(type="devices.capabilities.on_off", mqtt=f"/devices/{mid}/controls/{tag}",
                parameters={"instance": "on"})
    item.update(changes)
    return dict(name="Kitchen", capabilities=[item])


class WbInventory(unittest.TestCase):
    def setUp(self):
        self.dev = device()
        self.rows = [self.dev]
        self.live = {"hall-west": sample(self.dev, relay_1="1", input_1="0")}
        for mock in (patch.object(inventory, "_bridge_yaml", side_effect=lambda: ({"devices": self.rows}, "memory")),
                     patch.object(inventory, "live_cache_rows", side_effect=lambda ids: self.live),
                     patch.object(inventory, "_homeconnect_entries", return_value=[]),
                     patch.object(inventory, "_audio_installed", return_value=False),
                     patch.object(topics, "_controller_device_id", return_value="controller")):
            mock.start()
            self.addCleanup(mock.stop)

    def entry(self):
        result = inventory.build_mqtt_inventory()
        return next(d for d in result["devices"] if d["id"] == self.dev["id"])

    def test_all_installed_profiles_are_projected_by_the_bridge_parser(self):
        _, schema, profiles = wb._bridge()
        self.assertGreaterEqual(len(profiles.index()), 52)
        self.rows[:] = [device(key, i, key) for i, key in enumerate(profiles.index(), 1)]
        self.live.clear()
        entries = {row["id"]: row for row in inventory.build_mqtt_inventory()["devices"]
                   if row["type"] == "template"}
        self.assertEqual(set(profiles.index()), set(entries))
        for key, entry in entries.items():
            with self.subTest(profile=key):
                self.assertTrue(channel_map(entry))
                self.assertEqual(entry["wb_status"], "offline")
                self.assertFalse(any(ch["command_supported"] for ch in channel_map(entry).values()))
                doc = json.loads(schema.resolve_template_path(key).read_text(encoding="utf-8"))
                by_tag = {r["name"]: r for r in schema.channel_catalog(doc)}
                for tag, ch in channel_map(entry).items():
                    self.assertEqual(ch["title"], by_tag[tag]["title"])
                    self.assertFalse(by_tag[tag].get("optional"))
                dev = next(d for d in self.rows if d["template"] == key)
                controls = {tag: "1" for tag in by_tag if tag != "serial"}
                active = wb.catalogue([dev], {key: sample(dev, **controls)})[key]
                for tag, ch in channel_map(active).items():
                    self.assertFalse(by_tag[tag].get("optional"))
                    self.assertEqual(ch["rw"] == "rw", ch["command_supported"])
                    if ch["command_supported"]:
                        self.assertFalse(by_tag[tag]["readonly"])
                        self.assertRegex(tag, wb._web_pattern())
                        self.assertIn(ch["type"], ("switch", "range"))

    def test_command_set_matches_the_intersection_of_bridge_and_web(self):
        _, schema, profiles = wb._bridge()
        pattern = wb._web_pattern()
        for name in profiles.index():
            with self.subTest(profile=name):
                doc = json.loads(schema.resolve_template_path(name).read_text(encoding="utf-8"))
                allowed = {ch["name"] for ch in schema.channel_catalog(doc)
                           if not ch["readonly"] and pattern.fullmatch(ch["name"])}
                dev = device(name)
                data = sample(dev, **{tag: "1" for tag in allowed})
                projected = wb.catalogue([dev], {dev["id"]: data})[dev["id"]]
                actual = {tag for tag, item in channel_map(projected).items() if item["command_supported"]}
                self.assertEqual(actual, allowed)

    def test_ambiguous_mode_does_not_turn_a_curtain_into_a_relay(self):
        live = self.live["hall-west"]
        live["controls"]["relay_1_v2"] = "1"
        self.assertFalse(channel_map(self.entry())["relay_1"]["command_supported"])
        self.assertIsNotNone(models.validate_device(binding("relay_1"))[1])
        live["errors"]["relay_1_v2"] = "r"
        self.assertTrue(channel_map(self.entry())["relay_1"]["command_supported"])

    def test_percent_output_honours_one_decimal_and_binary_switch(self):
        self.dev["template"] = "wb-mao4-20ma-fw-2.9"
        self.live["hall-west"] = sample(self.dev, channel_1="1", channel_1_level="21.7")
        ch = channel_map(self.entry())
        self.assertTrue(ch["channel_1"]["command_supported"])
        self.assertEqual(ch["channel_1_level"]["scale"], 0.1)
        self.assertTrue(ch["channel_1_level"]["command_supported"])
        self.live["hall-west"]["controls"]["channel_1_level"] = "21.74"
        self.assertFalse(channel_map(self.entry())["channel_1_level"]["command_supported"])

    def test_legacy_mapping_and_modbus_tcp_are_read_only(self):
        with patch.object(inventory, "_bridge_yaml", return_value=({"Devices": self.rows}, "memory")):
            self.assertFalse(channel_map(self.entry())["relay_1"]["command_supported"])
            self.assertIsNotNone(models.validate_device(binding("relay_1"))[1])
        for key in ("port", "baudrate", "stopbits"):
            self.dev.pop(key)
        self.dev.update(host="192.168.1.10", tcp_port=4001, transport="tcp")
        self.live["hall-west"]["poll_location"] = {"host": self.dev["host"], "addr": 38}
        self.assertFalse(channel_map(self.entry())["relay_1"]["command_supported"])
        self.dev["transport"] = "rtu_tcp"
        self.assertTrue(channel_map(self.entry())["relay_1"]["command_supported"])

    def test_sensor_units_and_real_property(self):
        self.dev["template"] = "wb-msw_v4"
        self.live["hall-west"] = sample(self.dev, co2="510", humidity="30", temperature="21.3",
                                        illuminance="500", learn_to_ram="1")
        entry = self.entry()
        self.assertEqual({r["tag"]: r["units"] for r in entry["channels"]["ai"]},
                         dict(co2="ppm", humidity="%, RH", temperature="deg C", illuminance="lx"))
        self.assertNotIn("learn_to_ram", channel_map(entry))
        prop = dict(mqtt=channel_map(entry)["temperature"]["topic"], type="devices.properties.float",
                    parameters={"instance": "temperature", "unit": "unit.temperature.celsius"})
        self.assertIsNone(models.validate_device(dict(name="Office", properties=[prop]))[1])

    def test_real_relay_custom_id_and_explicit_controls_cannot_open_unsupported_tags(self):
        self.dev["controls"] = ["do_16", "hidden"]
        self.live["hall-west"]["controls"].update(do_16="1", off_k1="1", fw_version="1.30.0")
        inv = self.entry()
        self.assertEqual((inv["template"], inv["port"], inv["address"]), ("wb-mr6c", "COM1", 38))
        self.assertEqual(inv["wb_status"], "ready")
        self.assertEqual([r["tag"] for r in inv["channels"]["di"]], ["input_1"])
        self.assertEqual([r["tag"] for r in inv["channels"]["do"]], ["relay_1"])
        ch = channel_map(inv)
        self.assertEqual(set(ch), {"relay_1", "input_1", "serial"})
        self.assertEqual(ch["relay_1"]["title"], "Реле 1")
        self.assertEqual(ch["relay_1"]["topic"], "/devices/hall-west/controls/relay_1")
        self.assertTrue(ch["relay_1"]["command_supported"])
        self.assertFalse(ch["input_1"]["command_supported"])
        self.assertFalse(ch["serial"]["command_supported"])
        expected = {c["topic"] for c in ch.values()}
        self.assertEqual({t for t in topics.list_mqtt_topics()["topics"] if "hall-west" in t}, expected)
        self.assertNotIn("/devices/hall-west/controls/do_16", topics._topics_from_yaml({"devices": self.rows}))
        self.dev["wb_extra"] = ["fw_version", "off_k1"]
        self.assertEqual(set(channel_map(self.entry())), set(ch) | {"fw_version"})

    def test_dali_bus_diagnostics_and_button_inputs_never_offer_transport_or_settings(self):
        self.dev.update(template="wb-dali", wb_extra=["bus_1_bulk_send_pointer"])
        self.live["hall-west"] = sample(self.dev, bus_1_powered="1", bus_1_temperature="32",
                                        bus_1_bulk_send_pointer="1", front_panel_button_1="1",
                                        input_1="0", input_1_counter="20", queue="1")
        entry = self.entry()
        self.assertEqual(entry["wb_status"], "read_only")
        self.assertEqual({ch["tag"] for ch in entry["channels"]["di"]}, {"front_panel_button_1", "input_1"})
        self.assertEqual({ch["tag"] for ch in entry["channels"]["diag"]},
                         {"serial", "bus_1_powered", "bus_1_temperature"})
        self.assertFalse(set(channel_map(entry)) & {"queue", "bus_1_bulk_send_pointer"})
        self.assertFalse(any(ch["command_supported"] for ch in channel_map(entry).values()))

    def test_unbound_and_wrong_receiver(self):
        self.dev.pop("wb_serial")
        entry = self.entry()
        self.assertEqual(entry["wb_status"], "unbound")
        self.assertFalse(channel_map(entry)["relay_1"]["command_supported"])
        self.dev["wb_serial"] = 24
        self.assertEqual(self.entry()["wb_status"], "identity_error")
        self.assertFalse(channel_map(self.entry()))

    def test_untrusted_cache_cannot_enable_actions(self):
        current = self.live["hall-west"]
        for change in ({"ok": False}, {"source": "unknown"}, {"observed_at": time.time() - 42},
                       {"observed_at": time.time() + 60}, {"observed_at": True},
                       {"device": "other"}, {"controls": {"relay_1": "1"}},
                       {"controls": {"serial": "10038", "relay_1": "2"}},
                       {"poll_location": {"com": "COM2", "addr": 38}}, {"poll_location": None},
                       {"errors": {"serial": "r"}}, {"errors": {"relay_1": "w"}}, {"errors": []}):
            with self.subTest(change=change):
                self.live["hall-west"] = dict(current, **change)
                self.assertFalse(any(ch["command_supported"] for ch in channel_map(self.entry()).values()))
                self.assertIsNotNone(models.validate_device(binding("relay_1"))[1])
        self.live["hall-west"] = current
        with patch.object(wb, "_WRITE_POLICY", Path("/does-not-exist")):
            self.assertFalse(channel_map(self.entry())["relay_1"]["command_supported"])

    def test_yaml_collision_across_families_blocks_both_picker_and_direct_save(self):
        for other in ({"id": "hall-west", "type": "mr02m", "module_type": 2},
                      {"id": "second", "type": "dtv", "port": "/dev/RS-485-0", "address": "038"},
                      dict(device("wb-led", 10, "west"), wb_serial=self.dev["wb_serial"])):
            with self.subTest(other=other["id"]):
                self.rows[:] = [self.dev, other]
                self.assertEqual(self.entry()["wb_status"], "conflict")
                self.assertFalse(channel_map(self.entry()))
                self.assertIsNotNone(models.validate_device(binding("relay_1"))[1])

    def test_disabled_malformed_unregistered_or_mismatched_templates_stay_closed(self):
        for change in (dict(enabled=False), dict(wb_serial=True), dict(wb_extra="relay_1"),
                       dict(wb_model="WB-LED"), dict(identity_error="different unit"),
                       dict(template="wb-../wb-mr6c"), dict(template="wb-unregistered")):
            with self.subTest(change=change), patch.dict(self.dev, change):
                self.assertFalse(channel_map(self.entry()))
                self.assertIsNotNone(models.validate_device(binding("relay_1"))[1])

    def test_write_contract_refuses_manual_commands_and_keeps_the_stored_document(self):
        self.assertIsNone(models.validate_device(binding("relay_1"))[1])
        self.assertIsNone(models.validate_device(binding("input_1", writable=False))[1])
        for tag in ("input_1", "serial", "relay_2", "relay_1/on", "off_k1", "fake"):
            with self.subTest(tag=tag), patch.object(api, "save_devices") as save:
                self.assertFalse(api.upsert_device(binding(tag))["ok"])
                save.assert_not_called()
        doc = {"devices": [binding("relay_1")]}
        stored = copy.deepcopy(doc)
        check = inventory.led_readonly_source(follow_changes=True)
        self.assertFalse(check("/devices/hall-west/controls/relay_1"))
        self.live["hall-west"]["errors"]["relay_1"] = "r"
        self.assertTrue(check("/devices/hall-west/controls/relay_1"))
        self.assertFalse(models.protect_led_readings(doc, check)["devices"][0]["capabilities"][0]["writable"])
        self.assertEqual(doc, stored)

    def test_registry_recovers_after_a_late_poll_without_reload_on_value_change(self):
        from sa02m_alice.client.reload_watch import DevicesWatcher
        check = inventory.led_readonly_source(follow_changes=True)
        saved, error = models.validate_device(binding("relay_1"))
        self.assertIsNone(error)
        doc = {"devices": [saved]}
        current = self.live.pop("hall-west")
        initial = models.protect_led_readings(doc, check)
        self.assertFalse(initial["devices"][0]["capabilities"][0]["writable"])
        watcher = DevicesWatcher("memory-only")
        self.live["hall-west"] = current
        self.assertTrue(watcher.changed())
        self.assertIs(models.protect_led_readings(doc, check), doc)
        current["observed_at"] = time.time()
        current["controls"]["relay_1"] = "0"
        self.assertFalse(watcher.changed())
        current["errors"]["relay_1"] = "r"
        self.assertTrue(watcher.changed())

    def test_dimmer_requires_the_current_mode_and_percent_range(self):
        self.dev.update(template="wb-led-fw-3.8", wb_model="WB-LED", wb_fw="3.10.0")
        self.live["hall-west"] = sample(self.dev, channel_1_brightness="52", rgb_strip_brightness="85")
        self.live["hall-west"]["errors"]["rgb_strip_brightness"] = "r"
        entry = self.entry()
        self.assertEqual([ch["tag"] for ch in entry["channels"]["ao"]], ["channel_1_brightness"])
        ch = channel_map(entry)["channel_1_brightness"]
        self.assertEqual((ch["min"], ch["max"], ch["type"], ch["units"]), (0, 100, "range", "%"))
        self.assertTrue(ch["command_supported"])
        self.assertIsNotNone(models.validate_device(binding(ch["tag"]))[1])
        bounds = dict(min=0, max=100, precision=1)
        card = binding(ch["tag"], type="devices.capabilities.range",
                       parameters={"instance": "brightness", "range": bounds})
        self.assertIsNone(models.validate_device(card)[1])
        for change in (dict(min=-1), dict(max=255), dict(precision=0.1)):
            with patch.dict(bounds, change):
                self.assertIsNotNone(models.validate_device(card)[1])
        card["capabilities"][0]["range_scale"] = 0.1
        self.assertIsNotNone(models.validate_device(card)[1])
        self.dev["wb_fw"] = "3.7.0"
        self.assertFalse(channel_map(self.entry()))

    def test_yaml_loader_rejects_ambiguous_ownership(self):
        try:
            import yaml  # noqa: F401
        except ImportError:
            self.skipTest("PyYAML unavailable")
        doc = bridge_roster.parse_yaml(b"devices:\n  - id: hall-west\n    type: template\n"
                                       b"    template: wb-led\n    template: wb-mr6c\n")
        with patch.object(inventory, "_bridge_yaml", return_value=(doc, "memory")):
            self.assertFalse(any(d["type"] == "template" for d in inventory.build_mqtt_inventory()["devices"]))
            self.assertIsNotNone(models.validate_device(binding("relay_1"))[1])


if __name__ == "__main__":
    unittest.main()
