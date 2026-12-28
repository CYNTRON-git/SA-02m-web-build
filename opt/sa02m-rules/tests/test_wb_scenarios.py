"""Saved template devices through the scenario store, MQTT intake and writer."""
import json
import os
import sys
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_rules import capability_binding, service, store


BUS = "/devices/hall.bus-23/controls/"
RELAY = "/devices/main_board/controls/relay_1"
DIMMER = "/devices/nursery-7/controls/channel_2"
SWITCH = dict(kind="set", device="lamp", cap="on_off", value=True)
BUTTON = dict(kind="button", device="switch", input="input_1", gesture="single")


class WbScenarios(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.path = str(root / "scenarios.json")
        self.devices = root / "devices.json"
        self.bridge = root / "bridge.yaml"
        self.rows = [
            dict(id=device, type="template", template=template, wb_serial=1000 + i,
                 port="/dev/COM1", address=i, baudrate=9600, stopbits=2)
            for i, (device, template) in enumerate((
                ("hall.bus-23", "wb-dali"), ("main_board", "wb-mr6c"),
                ("nursery-7", "wb-mdm3")), 1)]
        self.bridge.write_text(json.dumps({"devices": self.rows}))
        for device, values in zip(self.rows, (
                {"input_1": "0", "input_2": "0", "input_1_single_press_counter": "0",
                 "input_2_single_press_counter": "0", "bus_1_temperature": "23", "bus_2_temperature": "24"},
                {"relay_1": "0", "input_1": "0"}, {"channel_2": "0"})):
            values["serial"] = str(device["wb_serial"])
            live = dict(ok=True, source="cache", device=device["id"], observed_at=time.time(),
                        poll_location={"com": "COM1", "addr": device["address"]}, controls=values, errors={})
            (root / (device["id"] + ".json")).write_text(json.dumps(live))
        self.output = dict(type="devices.capabilities.on_off", mqtt=RELAY,
                           wb_binding=dict(serial=1002, template="wb-mr6c"))
        self.sensor = dict(type="devices.properties.float", mqtt=BUS + "bus_1_temperature",
                           parameters={"instance": "temperature"})
        self.bindings = [
            dict(id="switch", properties=[dict(type="devices.properties.event", mqtt=BUS + "input_1",
                                               parameters={"instance": "open"})]),
            dict(id="sensor", properties=[self.sensor]),
            dict(id="lamp", capabilities=[self.output]),
            dict(id="light", capabilities=[dict(type="devices.capabilities.range", mqtt=DIMMER,
                wb_binding=dict(serial=1003, template="wb-mdm3"),
                parameters={"instance": "brightness", "range": {"min": 0, "max": 100, "precision": 1}})])]
        self.save_bindings()
        topics = capability_binding.topics
        for p in (patch.dict(os.environ, SA02M_ALICE_DEVICES=str(self.devices), SA02M_MQTT_LIVE_CACHE=str(root)),
                  patch.object(service, "ALICE_DEVICES", str(self.devices)),
                  patch.object(topics, "YAML_CANDIDATES", (self.bridge,)),
                  patch.object(topics, "_load_yaml", lambda path: json.loads(Path(path).read_text())),
                  patch.object(capability_binding.inventory, "_controller_entry", return_value={"id": "stub"}),
                  patch.object(capability_binding.inventory.bridge_families, "INDEX", root / "index"),
                  patch.object(capability_binding._roster_reader(), "bridge_admission",
                               lambda rows: ([(d["type"], d["id"]) for d in rows], []))):
            p.start()
            self.addCleanup(p.stop)
        self.client = Mock()
        self.client.publish.return_value.rc = 0

    def save_bindings(self):
        self.devices.write_text(json.dumps({"devices": self.bindings}))

    def app(self, **fields):
        row = dict(id="test", name="Test", type="block", enabled=True, action=[SWITCH])
        row.update(fields)
        result = store.apply_command(row, self.path, preserve_unknown=True)
        self.assertTrue(result["ok"], result)
        self.assertEqual(store.load(self.path)["scenarios"][0]["trigger"], row.get("trigger", []))
        app = service.RulesApp(self.client, self.path)
        self.client.reset_mock()
        return app

    def test_saved_input_and_temperature_drive_typed_outputs_only_while_valid(self):
        app = self.app(trigger=[dict(kind="state", device="switch", cap="open", op="opened")],
                       condition={"all": [dict(kind="state", device="sensor", cap="temperature",
                                               op="!=", value=30)]},
                       action=[SWITCH, dict(kind="set", device="light", cap="range",
                                            instance="brightness", value=42)])
        self.assertIn("/devices/+/controls/+/meta/error", service.SUBSCRIPTIONS)
        temp = self.sensor["mqtt"]
        for topic, payload in ((temp, b"26.5"), (BUS + "input_1", b"0"), (BUS + "input_1", b"1")):
            app.on_message(None, None, SimpleNamespace(topic=topic, payload=payload, retain=payload == b"0"))
        app.tick()
        expected = [call(RELAY + "/on", "1", qos=1, retain=False),
                    call(DIMMER + "/on", "42", qos=1, retain=False)]
        self.assertEqual(self.client.publish.call_args_list, expected)
        self.client.reset_mock()
        app._apply_message(temp + "/meta/error", "r")
        app._apply_message(temp, "28")
        app._apply_message(BUS + "input_1", "0")
        app._apply_message(BUS + "input_1", "1")
        self.client.publish.assert_not_called()
        app._apply_message(temp + "/meta/error", "")
        self.assertEqual(app.state["sensor"]["temperature"], 28)
        app._apply_message(BUS + "input_1", "0")
        app._apply_message(BUS + "input_1", "1")
        self.assertEqual(self.client.publish.call_args_list, expected)

    def test_button_counter_is_scoped_to_saved_input_and_rebaselines_after_error(self):
        app = self.app(trigger=[BUTTON])
        counter = BUS + "input_1_single_press_counter"
        for topic in (BUS + "input_2_single_press_counter", BUS + "input_1_counter",
                      "/devices/ordinary/controls/input_1_single_press_counter"):
            app._apply_message(topic, "3")
            app._apply_message(topic, "4")
        app._apply_message(counter, "5", retain=True)
        app._apply_message(counter, "0")
        app._apply_message(counter + "/meta/error", "r")
        app._apply_message(counter, "8")
        app._apply_message(counter + "/meta/error", "")
        self.client.publish.assert_not_called()
        app._apply_message(counter, "9")
        self.client.publish.assert_called_once_with(RELAY + "/on", "1", qos=1, retain=False)
        app._apply_message(counter, "12", retain=True)
        self.client.publish.assert_called_once()

    def test_raw_button_timer_cancelled_on_device_error(self):
        self.bindings[0] = dict(id="switch", capabilities=[dict(
            type="devices.capabilities.on_off", writable=False, mqtt=BUS + "input_1")])
        self.save_bindings()
        app = self.app(trigger=[BUTTON])
        self.assertIn("/devices/+/meta/error", service.SUBSCRIPTIONS)
        clock = Mock(return_value=1000)
        app.engine._now = clock
        for value in ("0", "1", "0"):
            app._apply_message(BUS + "input_1", value)
        app._apply_message("/devices/hall.bus-23/meta/error", "r")
        clock.return_value += 1
        app.engine.tick()
        self.client.publish.assert_not_called()
        app._apply_message("/devices/hall.bus-23/meta/error", "")
        for value in ("0", "1", "0"):
            app._apply_message(BUS + "input_1", value)
        clock.return_value += 1
        app.engine.tick()
        self.client.publish.assert_called_once_with(RELAY + "/on", "1", qos=1, retain=False)

    def test_sensor_cache_loss_disarms_negative_condition_until_new_observation(self):
        app = self.app(trigger=[dict(kind="state", device="main_board", cap="input_1", op="opened")],
                       condition={"all": [dict(kind="state", device="sensor", cap="temperature",
                                               op="!=", value=30)]})
        source = self.sensor["mqtt"]
        cache = self.devices.with_name("hall.bus-23.json")
        live = json.loads(cache.read_text())
        app._apply_message(source, "24")
        for data in (dict(live, observed_at=0), None, live):
            if data:
                cache.write_text(json.dumps(data))
            else:
                cache.unlink()
            app._wb.next_poll = 0
            app.tick()
            self.assertIsNone(app.state["sensor"]["temperature"])
            for value in ("0", "1"):
                app._apply_message("/devices/main_board/controls/input_1", value)
            self.client.publish.assert_not_called()
        app._apply_message(source, "23")
        for value in ("0", "1"):
            app._apply_message("/devices/main_board/controls/input_1", value)
        self.client.publish.assert_called_once()

    def test_removed_custom_id_or_missing_serial_never_bypasses_the_guard(self):
        app = self.app(type="scene")
        cache = self.devices.with_name("main_board.json")
        good = cache.read_text()
        live = json.loads(good)
        del live["controls"]["serial"]
        cache.write_text(json.dumps(live))
        self.assertFalse(app.engine.run_now("test")["ok"])
        cache.write_text(good)
        for doc in ({"devices": 42}, {"devices": []}):
            self.bridge.write_text(json.dumps(doc))
            self.assertFalse(app.engine.run_now("test")["ok"])
            self.assertTrue(app.pub("main_board", "relay_1", 1))
        self.client.publish.assert_not_called()

    def test_invalid_button_input_never_becomes_a_wildcard(self):
        for name in ("input_1_bad", "input_1_single_press_counter"):
            result = store.apply_command(dict(name="Bad", type="block", trigger=[dict(BUTTON, input=name)],
                                              action=[SWITCH]), self.path)
            self.assertFalse(result["ok"])
        self.assertFalse(Path(self.path).exists())

    def test_binding_change_never_manufactures_a_temperature_crossing(self):
        app = self.app(trigger=[dict(kind="state", device="sensor", cap="temperature",
                                     op="rises_above", value=20)])
        app._apply_message(self.sensor["mqtt"], "10")
        self.sensor["mqtt"] = BUS + "bus_2_temperature"
        self.save_bindings()
        app._apply_message(self.sensor["mqtt"], "25")
        self.assertEqual(app.state["sensor"]["temperature"], 25)
        self.client.publish.assert_not_called()
        app._apply_message(self.sensor["mqtt"], "16")
        app._apply_message(self.sensor["mqtt"], "23")
        self.client.publish.assert_called_once()

    def test_momentary_template_consumes_the_saved_switch_counter(self):
        app = self.app(type="logic", template="switch_light", action=[],
                       params={"switch": "switch", "switch_type": "momentary", "lights": ["lamp"]})
        counter = BUS + "input_1_single_press_counter"
        app._apply_message(RELAY, "0")
        for value in ("4", "5"):
            app._apply_message(counter, value)
        self.assertIs(app.state["lamp"]["on_off"], False)
        app._apply_message(RELAY, "1")
        app._apply_message(counter, "6")
        self.assertEqual(self.client.publish.call_args_list,
                         [call(RELAY + "/on", value, qos=1, retain=False) for value in ("1", "0")])

    def test_missing_bindings_keep_unknown_conditions_and_refuse_raw_fallback(self):
        app = self.app(trigger=[dict(kind="state", device="main_board", cap="input_1", op="opened")],
                       condition={"all": [dict(kind="state", device="sensor", cap="temperature",
                                               op="!=", value=30)]})
        app._apply_message(self.sensor["mqtt"], "25")
        self.devices.write_text(json.dumps({"devices": [item for item in self.bindings if item["id"] != "sensor"]}))
        for value in ("0", "1"):
            app._apply_message("/devices/main_board/controls/input_1", value)
        self.client.publish.assert_not_called()
        for document in ("{", '{"devices": []}'):
            self.devices.write_text(document)
            for value in ("0", "1"):
                app._apply_message("/devices/main_board/controls/input_1", value)
            self.assertTrue(app.pub("lamp", "on_off", True))
            self.client.publish.assert_not_called()
        self.save_bindings()
        self.assertIsNone(app.pub("lamp", "on_off", True))
        self.client.publish.assert_called_once_with(RELAY + "/on", "1", qos=1, retain=False)

    def test_negative_hold_starts_with_first_observed_reading(self):
        app = self.app(trigger=[BUTTON], condition={"all": [
            dict(kind="state", device="sensor", cap="temperature", op="!=", value=30, for_s=10)]})
        clock = Mock(return_value=time.time() + 20)
        app.engine._now = clock
        counter = BUS + "input_1_single_press_counter"
        app._apply_message(counter, "0")
        app._apply_message(self.sensor["mqtt"], "25")
        app._apply_message(counter, "1")
        self.client.publish.assert_not_called()
        clock.return_value += 10
        app._apply_message(counter, "2")
        self.client.publish.assert_called_once_with(RELAY + "/on", "1", qos=1, retain=False)

    def test_read_error_breaks_a_condition_hold_even_after_recovery(self):
        app = self.app(trigger=[BUTTON], condition={"all": [
            dict(kind="state", device="sensor", cap="temperature", op=">", value=20, for_s=10)]})
        clock = Mock(return_value=1000)
        app.engine._now = clock
        sensor = self.sensor["mqtt"]
        counter = BUS + "input_1_single_press_counter"
        app._apply_message(counter, "0")
        app._apply_message(sensor, "25")
        clock.return_value += 20
        app._apply_message(sensor + "/meta/error", "r")
        app._apply_message(sensor, "25")
        app._apply_message(sensor + "/meta/error", "")
        app._apply_message(counter, "1")
        self.client.publish.assert_not_called()
        clock.return_value += 10
        app._apply_message(counter, "2")
        self.client.publish.assert_called_once()

    def test_forged_or_stale_bindings_refused_on_save_and_each_publish_path(self):
        app = self.app(type="scene")
        saved = Path(self.path).read_bytes()
        for control in ("input_1", "bus_1_temperature", "bus_1_bulk_send_pointer", "relay_1", "made_up"):
            with self.subTest(control=control):
                self.output.update(mqtt=BUS + control, writable=True)
                self.save_bindings()
                result = store.apply_command(dict(id="test", name="Invalid", type="scene",
                                                  action=[SWITCH]), self.path)
                self.assertFalse(result["ok"], result)
                self.assertEqual(result["error"], "invalid_elements")
                self.assertEqual(Path(self.path).read_bytes(), saved)
                self.assertFalse(app.engine.run_now("test")["ok"])
                self.assertTrue(app.pub("hall.bus-23", control, 1))
                self.client.publish.assert_not_called()

    def test_broker_refusal_keeps_readback_and_failed_run(self):
        app = self.app(type="scene")
        app._apply_message(RELAY, "0")
        for failure in (Mock(rc=4), OSError("offline")):
            self.client.publish.side_effect = [failure]
            self.assertFalse(app.engine.run_now("test")["ok"])
            self.assertIs(app.state["lamp"]["on_off"], False)

    def test_publish_is_not_feedback(self):
        app = self.app(type="scene")
        app._apply_message(RELAY, "0")
        self.assertTrue(app.engine.run_now("test")["ok"])
        self.client.publish.assert_called_once_with(RELAY + "/on", "1", qos=1, retain=False)
        self.assertIs(app.state["lamp"]["on_off"], False)
        app._apply_message(RELAY + "/meta/error", "w")
        self.assertIs(app.state["lamp"]["on_off"], False)
        app._apply_message(RELAY, "1")
        self.assertIs(app.state["lamp"]["on_off"], True)

    def test_replacement_at_same_address_does_not_inherit_saved_action(self):
        app = self.app(type="scene")
        app._apply_message(RELAY, "0")
        self.assertIs(app.state["lamp"]["on_off"], False)
        self.assertTrue(app.pub("main_board", "relay_1", 1))
        self.rows[1]["wb_serial"] = 71234
        self.bridge.write_text(json.dumps({"devices": self.rows}))
        f = self.devices.with_name("main_board.json")
        data = json.loads(f.read_text())
        data["controls"]["serial"] = "71234"
        f.write_text(json.dumps(data))
        self.assertFalse(app.engine.run_now("test")["ok"])
        self.assertTrue(app.pub("lamp", "on_off", 1))
        self.assertTrue(app.pub("main_board", "relay_1", 1))
        for value in ("0", "1"):
            app._apply_message(RELAY, value)
            self.assertIsNone(app.state.get("lamp", {}).get("on_off"))
        self.client.publish.assert_not_called()

    def test_transition_only_quantizes_intermediate_points(self):
        action = dict(kind="ramp", device="light", cap="range", instance="brightness", to=35, seconds=6)
        app = self.app(action=[action])
        for bad in (dict(action, to=35.4),
                    dict(kind="set", device="light", cap="range", instance="brightness",
                         value=35.4, transition_s=6)):
            saved = store.apply_command(dict(id="test", name="Test", type="block", enabled=True,
                                             action=[bad]), self.path)
            self.assertFalse(saved["ok"])
        app._apply_message(DIMMER, "0")
        now = time.time()
        app.engine._now = lambda: now
        self.assertTrue(app.engine.run_now("test")["ok"])
        for i in range(3):
            now += 2.01
            app.engine.tick()
        self.assertEqual(self.client.publish.call_args_list, [
            call(DIMMER + "/on", str(level), qos=1, retain=False) for level in (12, 23, 35)])
        self.assertEqual(app.state["light"]["range|brightness"], 0)

    def test_tenth_step_transition(self):
        action = dict(kind="ramp", device="light", cap="range", instance="brightness", to=35.6, seconds=6)
        cap = self.bindings[-1]["capabilities"][0]
        cap["parameters"]["range"]["precision"] = 0.1
        cap["wb_binding"]["template"] = self.rows[-1]["template"] = "wb-mao4-20ma"
        cap["mqtt"] = DIMMER + "_level"
        self.bridge.write_text(json.dumps({"devices": self.rows}))
        self.save_bindings()
        cache = self.devices.with_name("nursery-7.json")
        row = json.loads(cache.read_text())
        row["controls"]["channel_2_level"] = "0"
        cache.write_text(json.dumps(row))
        app = self.app(action=[action])
        app._apply_message(cap["mqtt"], "0")
        now = time.time()
        app.engine._now = lambda: now
        self.assertTrue(app.engine.run_now("test")["ok"])
        for _ in range(3):
            now += 2.01
            app.engine.tick()
        self.assertEqual(self.client.publish.call_args_list, [
            call(cap["mqtt"] + "/on", str(level), qos=1, retain=False) for level in (11.9, 23.7, 35.6)])
