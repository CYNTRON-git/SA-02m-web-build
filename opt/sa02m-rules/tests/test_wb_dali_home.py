"""A real Home document, bridge profiles and Rules loop with a recording broker."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import Mock, call, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_rules import lamp_scenes, service, store
from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.common import config_store
from sa02m_alice.home.dispatcher import Dispatcher
from sa02m_alice.home.ledger import Ledger
from sa02m_alice.config import api, inventory, models, topics, wb_inventory


PARENT = "wb-dali-COM1-146"
BASE = "/devices/" + PARENT + "/controls/"
GEARS = ("dali_da1_0", "dali_da1_1", "dali_da3_u")
ON = "devices.capabilities.on_off"
LEVEL = "devices.capabilities.range"


def light(i):
    gear = GEARS[i]
    common = dict(wb_rebind=True, wb_binding=dict(template="wb-dali", serial=486846, gear=gear),
                  retrievable=True, reportable=True)
    return dict(id=f"lamp{i}", type="devices.types.light", name=f"Light {i}",
                alice_visible=False, homekit_visible=False, properties=[], capabilities=[
                    dict(type=ON, mqtt=BASE + gear + "_power", parameters={"instance": "on"}, **common),
                    dict(type=LEVEL, mqtt=BASE + gear + "_level", **common,
                         parameters=dict(instance="brightness", unit="unit.percent",
                                         range=dict(min=0, max=100, precision=0.1)))])


class DaliHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.devices = root / "alice" / "devices.json"
        self.devices.parent.mkdir()
        self.path = str(root / "rules" / "scenarios.json")
        store.save({"scenarios": []}, self.path)
        self.bridge, self.cache = root / "bridge.yaml", root / (PARENT + ".json")
        self.dev = dict(id=PARENT, type="template", template="wb-dali", port="/dev/COM1",
                        address=146, baudrate=9600, stopbits=2, wb_serial=486846, wb_dali_gears=True)
        self.bridge.write_text(json.dumps(dict(devices=[self.dev])))
        self.values = dict(serial="486846", fw_version="1.3.0", bus_1_state="0")
        self.row = dict(device=PARENT, source="cache", ok=True, observed_at=time.time(),
                        poll_location=dict(com="COM1", addr=146), errors={}, controls=self.values)
        for i, (code, level) in enumerate((("0", "0"), ("127", "50"), ("254", "100"))):
            self.observe(i, code, level)
        for mocked in (
                patch.dict(os.environ, SA02M_ALICE_DEVICES=str(self.devices), SA02M_MQTT_LIVE_CACHE=str(root)),
                patch.object(config_store.C, "DEVICES_CONF", str(self.devices)),
                patch.object(service, "ALICE_DEVICES", str(self.devices)),
                patch.object(topics, "YAML_CANDIDATES", (self.bridge,)),
                patch.object(topics, "_load_yaml", lambda path: json.loads(Path(path).read_text())),
                patch.object(topics, "_controller_device_id", return_value="controller"),
                patch.object(inventory.bridge_families, "INDEX", root / "index"),
                patch.object(inventory, "_homeconnect_entries", return_value=[]),
                patch.object(inventory, "_audio_installed", return_value=False)):
            mocked.start()
            self.addCleanup(mocked.stop)
        self.client = Mock()
        self.client.publish.return_value.rc = 0
        self.client.is_connected.return_value = True

    def observe(self, i, code, level):
        for key, value in dict(code=code, power=str(int(code != "0")), level=level,
                               observed_at=str(time.time())).items():
            self.values[GEARS[i] + "_" + key] = value
        self.cache.write_text(json.dumps(self.row))

    def provision(self):
        for i in range(3):
            result = api.upsert_device(light(i))
            self.assertTrue(result["ok"], result)
            self.assertNotIn("wb_rebind", str(result["device"]))
            self.assertEqual(wb_inventory.dali_gear(result["device"]), GEARS[i])

    def app(self):
        self.provision()
        app = service.RulesApp(self.client, self.path)
        self.client.reset_mock()
        return app

    def commands(self):
        return [event for event in self.client.publish.call_args_list if event.args[0].endswith("/on")]

    def request(self, app, op, i=0, **extra):
        body = dict(op=op, home=f"lamp{i}", parent=PARENT, gear=GEARS[i])
        body.update(extra)
        return lamp_scenes.request(app, body, time.monotonic() + 6)

    def test_scenes_use_saved_gear_and_wait_for_actual_readback(self):
        app = self.app()
        for i, gear in enumerate(GEARS):
            with self.subTest(gear=gear):
                source = BASE + gear + "_level"
                self.assertEqual(app.state[f"lamp{i}"]["range|brightness"], 50 * i)
                result = self.request(app, "create", i, name=f"Set {i}", value=34.5)
                sid = result["id"]
                self.assertEqual(self.request(app, "list", i)["scenes"],
                                 [dict(id=sid, name=f"Set {i}", enabled=True, value=34.5)])
                with self.assertRaises(ValueError):
                    self.request(app, "run", (i + 1) % 3, id=sid, expected=34.5)
                self.assertEqual(self.commands(), [])
                for verb in ("run", "delete"):
                    with self.assertRaisesRegex(ValueError, "changed"):
                        self.request(app, verb, i, id=sid, expected=100)
                self.assertTrue(self.request(app, "run", i, id=sid, expected=34.5)["queued"])
                self.assertEqual(self.commands(), [call(source + "/on", "34.5", qos=0, retain=False)])
                self.assertEqual(app.state[f"lamp{i}"]["range|brightness"], 50 * i)
                app._apply_message(source, "34.5", retain=True)
                self.assertEqual(app.state[f"lamp{i}"]["range|brightness"], 50 * i)
                self.observe(i, "88", "34.6")
                app._apply_message(source, "34.6")
                self.assertEqual(app.state[f"lamp{i}"]["range|brightness"], 34.6)
                self.assertTrue(self.request(app, "delete", i, id=sid, expected=34.5)["ok"])
                self.assertEqual(self.request(app, "list", i)["scenes"], [])
                self.client.reset_mock()
        self.assertFalse(store.load(self.path)["scenarios"])

    def test_no_optimistic_state_or_writes_after_stale_status_and_restart(self):
        app = self.app()
        sid = self.request(app, "create", name="Raise", value=15.1)["id"]
        self.values["dali_da1_0_observed_at"] = str(time.time() - 120)
        self.cache.write_text(json.dumps(self.row))
        with self.assertRaises(ValueError):
            self.request(app, "run", id=sid, expected=15.1)
        self.assertTrue(app.pub("lamp0", "on_off", True))
        self.assertTrue(app.pub(PARENT, "dali_da1_0_power", 1))
        self.assertEqual(self.commands(), [])
        app = service.RulesApp(self.client, self.path)
        self.assertTrue(app.pub("lamp0", "on_off", True))
        self.assertIsNone(app.pub("lamp1", "on_off", False))
        self.assertEqual(self.commands(), [call(BASE + "dali_da1_1_power/on", "0", qos=0, retain=False)])
        self.assertIs(app.state["lamp1"]["on_off"], True)
        self.observe(0, "127", "50")
        app._wb.next_poll = 0
        app.tick()
        self.assertEqual(app.state["lamp0"]["range|brightness"], 50)
        self.assertIsNone(app.pub("lamp0", "on_off", False))
        self.client.publish.assert_called_with(BASE + "dali_da1_0_power/on", "0", qos=0, retain=False)

    def test_rules_gear_commands_never_enter_the_qos1_reconnect_queue(self):
        app = self.app()
        self.client.is_connected.return_value = False
        self.assertEqual(app.pub("lamp0", "on_off", True), "publish refused")
        self.assertEqual(self.commands(), [])
        self.client.is_connected.return_value = True
        self.client.publish.return_value.rc = 4
        self.assertEqual(app.pub("lamp2", "range", 50, "brightness"), "publish refused")
        self.assertEqual(self.commands(), [call(BASE + "dali_da3_u_level/on", "50", qos=0, retain=False)])
        self.assertEqual(app.state["lamp2"]["range|brightness"], 100)
        self.client.publish.return_value.rc = 0
        app.tick()
        self.assertEqual(len(self.commands()), 1)
        self.assertIsNone(app.pub("external", "switch", True))
        self.client.publish.assert_called_with("/devices/external/controls/switch/on", "1", qos=1, retain=False)

    def test_wrong_pair_refused_after_document_change(self):
        app = self.app()
        doc = config_store.load_devices()
        doc["devices"][0]["capabilities"][1] = doc["devices"][1]["capabilities"][1]
        config_store.save_devices(doc)
        self.assertTrue(app.pub("lamp0", "on_off", True))
        self.assertTrue(app.pub("lamp0", "range", 50, "brightness"))
        self.assertEqual(self.commands(), [])
        self.assertEqual(DeviceRegistry(doc).query_devices(["lamp0"])[0]["error_code"], "DEVICE_UNREACHABLE")
        self.assertIsNone(app.pub("lamp1", "range", 12.3, "brightness"))

    def test_rules_reject_invalid_payload_on_save_and_write(self):
        app = self.app()
        for cap, values in (("range", (True, "24", 101, -1, 0.11, 3.000000001, float("nan"))),
                            ("on_off", (2, "false", 0.1, None))):
            for value in values:
                with self.subTest(cap=cap, value=value):
                    action = dict(kind="set", device="lamp0", cap=cap, value=value)
                    result = store.apply_command(dict(name="Bad", type="scene", action=[action]), self.path)
                    self.assertFalse(result["ok"])
                    self.assertTrue(app.pub("lamp0", cap, value))
        self.assertEqual(self.commands(), [])
        self.assertFalse(store.load(self.path)["scenarios"])

    def test_catalogue_requires_configured_parent_and_own_consistent_feedback(self):
        entry = next(e for e in inventory.build_mqtt_inventory()["devices"] if e["id"] == PARENT)
        self.assertEqual(entry["wb_status"], "ready")
        self.assertTrue(entry["wb_dali_gears"])
        channels = [ch for group in entry["channels"].values() for ch in group if ch["command_supported"]]
        self.assertEqual({c["topic"] for c in channels},
                         {BASE + gear + suffix for gear in GEARS for suffix in ("_level", "_power")})
        self.assertEqual(len(channels), 6)
        for channel in channels:
            self.assertTrue(channel["web_write"])
            self.assertEqual(channel["rw"], "rw")
            self.assertIn(channel["topic"], topics.list_mqtt_topics()["topics"])
            if channel["type"] == "range":
                self.assertEqual((channel["min"], channel["max"], channel["precision"]), (0, 100, 0.1))
        for change in (dict(wb_dali_gears=1), dict(template="wb-dali3-diag"), dict(stopbits=1),
                       dict(wb_serial=123), dict(port="/dev/COM2"), dict(address=42)):
            with self.subTest(change=change):
                entry = wb_inventory.catalogue([dict(self.dev, **change)], {PARENT: self.row})[PARENT]
                self.assertFalse(entry.get("wb_dali_gears"))
        for bad in (dict(dali_da1_0_code="255"), dict(dali_da1_0_observed_at="0"),
                    dict(dali_da1_0_power="1"), dict(dali_da1_0_level="0.1"),
                    dict(dali_da1_0_level="nan"), dict(dali_da1_0_observed_at=str(time.time() + 60))):
            with self.subTest(bad=bad), patch.dict(self.values, bad):
                entry = wb_inventory.catalogue([self.dev], {PARENT: self.row})[PARENT]
                for group in ("do", "ao"):
                    self.assertEqual([c["wb_binding"]["gear"] for c in entry["channels"][group]], list(GEARS[1:]))

    def test_validation_and_uniqueness(self):
        self.provision()
        doc = self.devices.read_bytes()
        self.assertEqual(api.upsert_device(dict(light(0), id="other"))["error"], "duplicate_wb_dali")
        candidates = [dict(light(0), type="devices.types.other"),
                      dict(light(0), capabilities=light(0)["capabilities"][:1])]
        for change in (dict(inverted=True), dict(writable=False), dict(wb_binding=None),
                       dict(mqtt=BASE + "bus_1_state"), dict(mqtt=BASE + "dali_da1_0_code")):
            candidate = light(0)
            candidate["capabilities"][0].update(change)
            candidates.append(candidate)
        for i in (0, 1):
            candidate = light(0)
            candidate["capabilities"][i] = light(1)["capabilities"][i]
            candidates.append(candidate)
        candidate = light(0)
        candidate["capabilities"][1]["parameters"]["range"]["precision"] = 1
        candidates.append(candidate)
        for candidate in candidates:
            with self.subTest(candidate=candidate):
                self.assertFalse(api.upsert_device(candidate)["ok"])
                self.assertEqual(self.devices.read_bytes(), doc)
        self.assertTrue(api.upsert_device(dict(light(0), name="Renamed"))["ok"])

    def test_home_receipt_requires_a_new_sample_and_exact_arc_step(self):
        self.provision()
        registry = DeviceRegistry(config_store.load_devices(), profile="cloud")
        self.assertEqual(registry.discovery_devices("yandex"), [])
        self.assertEqual([d["id"] for d in registry.discovery_devices("cloud")], ["lamp0", "lamp1", "lamp2"])
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        publish = Mock()
        dispatcher = Dispatcher("controller", registry, publish, ledger, Mock())
        topic = BASE + "dali_da1_0_level"
        dispatcher.note_mqtt(topic, "50")
        self.assertNotIn(topic, dispatcher.observations)
        dispatcher.note_mqtt(topic, "0")
        lease = dispatcher.request("POST", "/lease", body={})[1]["lease"]["lease_id"]
        for attempt in (1, 2):
            command = dict(command_id=str(uuid.uuid4()), lease_id=lease, operation="device.control",
                           target=dict(device_id="lamp0"), capability=dict(type=LEVEL, instance="brightness"),
                           value=34.5)
            result = dispatcher.request("POST", "/commands", body=command)[1]
            self.assertEqual(result["receipt"]["status"], "published")
            publish.assert_called_once_with(topic + "/on", "34.5")
            publish.reset_mock()
            # Second pass starts from the right arc code already. A replay
            # without a later reading still cannot acknowledge this command.
            dispatcher.note_mqtt(topic, "34.6")
            self.assertEqual(ledger.get(command["command_id"])["status"], "published")
            if attempt == 1:
                self.observe(0, "87", "34.3")
                dispatcher.note_mqtt(topic, "34.3")
                self.assertEqual(ledger.get(command["command_id"])["status"], "published")
            self.observe(0, "88", "34.6")
            dispatcher.note_mqtt(topic, "34.6", retained=True)
            dispatcher.note_mqtt(topic, "34.5")
            self.assertEqual(ledger.get(command["command_id"])["status"], "published")
            dispatcher.note_mqtt(topic, "34.6")
            receipt = ledger.get(command["command_id"])
            self.assertEqual(receipt["status"], "observed")
            self.assertFalse(receipt["physical_confirmation"])

    def test_registry_filters_unobserved_or_stale_values_and_bad_requests(self):
        self.provision()
        reg = DeviceRegistry(config_store.load_devices())
        source = BASE + "dali_da1_0_level"
        self.assertEqual(reg.get_cached(source), "0")
        self.assertFalse(reg.note_mqtt(source, "255"))
        self.assertFalse(reg.note_mqtt(source, "50", retained=True))
        self.assertEqual(reg.get_cached(source), "0")
        for value in (-1, 0.11, "20", True, 50.0000001, float("inf"), 34.5):
            action = dict(type=LEVEL, state=dict(instance="brightness", value=value))
            _, sent = reg.apply_actions_tracked([dict(id="lamp0", capabilities=[action])])
            if value == 34.5:
                self.assertEqual(sent[0][:2], (source + "/on", "34.5"))
            else:
                self.assertEqual(sent, [])
            self.assertEqual(reg.get_cached(source), "0")
        self.observe(0, "88", "34.6")
        self.assertTrue(reg.note_mqtt(source, "34.6"))
        self.assertEqual(reg.get_cached(source), "34.6")
        before = wb_inventory.availability_revision()
        self.row["errors"] = {"dali_da1_0_power": "r"}
        self.cache.write_text(json.dumps(self.row))
        self.assertNotEqual(before, wb_inventory.availability_revision())
        self.assertIsNone(reg.get_cached(source))
        self.assertEqual(reg.query_devices(["lamp0"])[0]["error_code"], "DEVICE_UNREACHABLE")
        self.assertFalse(models.validate_device(light(0))[0])
