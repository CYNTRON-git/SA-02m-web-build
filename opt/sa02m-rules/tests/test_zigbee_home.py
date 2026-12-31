"""Zigbee inventory → real saved device → Rules, Home, Alice and HomeKit."""

import json
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
import uuid
from unittest.mock import Mock, patch

OPT = Path(__file__).resolve().parents[2]
sys.path[:0] = [str(OPT / p) for p in ("sa02m-rules", "sa02m-alice", "sa02m-homekit")]
from sa02m_rules import service, store
from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.common import config_store
from sa02m_alice.home.dispatcher import Dispatcher
from sa02m_alice.home.ledger import Ledger
from sa02m_alice.config import api, inventory, topics
from sa02m_homekit import projection
from sa02m_homekit.aid_store import AidStore
from sa02m_homekit.engine import Engine, WriteRefused

MID = "zb_0011223344556677_1"
BASE = "/devices/" + MID + "/controls/"
POWER = BASE + "power"
LEVEL = BASE + "brightness"
COMMAND = "/sa02m-radio/" + MID + "/controls/"
WILL = "/devices/zb_coordinator/meta/error"
ON = "devices.capabilities.on_off"
RANGE = "devices.capabilities.range"


def lamp():
    return dict(name="Hall", id="hall", type="devices.types.light", capabilities=[
        dict(type=ON, mqtt=POWER, parameters={"instance": "on"}),
        dict(type=RANGE, mqtt=LEVEL, parameters=dict(instance="brightness", unit="unit.percent",
                                                     range=dict(min=0, max=100, precision=1)))])


class TestRadioHome(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name)
        self.devices = root / "alice/devices.json"
        self.devices.parent.mkdir()
        self.scenes = str(root / "rules/scenarios.json")
        store.save({"scenarios": []}, self.scenes)
        self.snapshot = root / "home.json"
        self.yaml = root / "bridge.yaml"
        self.yaml.write_text('{"devices":[]}')
        for mocked in (
                patch.dict(os.environ, SA02M_RADIO_HOME=str(self.snapshot),
                           SA02M_ALICE_DEVICES=str(self.devices), SA02M_MQTT_LIVE_CACHE=str(root)),
                patch.object(config_store.C, "DEVICES_CONF", str(self.devices)),
                patch.object(service, "ALICE_DEVICES", str(self.devices)),
                patch.object(topics, "YAML_CANDIDATES", (self.yaml,)),
                patch.object(topics, "_load_yaml", lambda path: json.loads(Path(path).read_text())),
                patch.object(topics, "_controller_device_id", return_value="controller"),
                patch.object(inventory.bridge_families, "INDEX", root / "index"),
                patch.object(inventory, "_homeconnect_entries", return_value=[]),
                patch.object(inventory, "_audio_installed", return_value=False)):
            mocked.start()
            self.addCleanup(mocked.stop)
        self.values = dict(power=0, brightness=36, temperature=21.5, battery=92)
        self.row = dict(id=MID, online=True, name="Hall", model="Lamp", controls=list(self.values),
                        values=self.values, observed={k: time.time() for k in self.values})
        self.refresh()

    def refresh(self, *extra):
        new = self.snapshot.with_suffix(".tmp")
        new.write_text(json.dumps(dict(version=1, devices=[self.row, *extra])))
        new.replace(self.snapshot)

    def provision(self):
        result = api.upsert_device(lamp())
        self.assertTrue(result["ok"], result)
        return config_store.load_devices()

    def test_projection_is_bounded_and_another_producer_cannot_alias_a_radio(self):
        def radios():
            return [d for d in inventory.build_mqtt_inventory()["devices"] if d["type"] == "zigbee"]

        self.row["controls"] += ["linkquality", "color_temp", "+/on", "#", "../bad"]
        self.refresh(dict(self.row, id="zb_0011223344556677_0"), dict(self.row, id="../foo"))
        self.assertEqual([d["id"] for d in radios()], [MID])
        self.assertEqual({t for t in topics.list_mqtt_topics()["topics"] if MID in t},
                         {BASE + name for name in self.values})
        self.refresh(self.row)
        self.assertEqual(radios(), [])
        self.refresh()
        self.yaml.write_text(json.dumps(dict(devices=[dict(id=MID, type="template")])))
        self.assertEqual(radios(), [])
        self.yaml.write_text('{"devices":[]}')
        for content in (b"bad", b"[" * 4096, b'{"version":1,"devices":[]}'+b" " * 524288):
            self.snapshot.write_bytes(content)
            self.assertEqual(radios(), [])
        self.refresh()
        target = self.snapshot.rename(self.snapshot.with_name("copy"))
        self.snapshot.symlink_to(target)
        self.assertEqual(radios(), [])

    def test_source_validation_and_visibility(self):
        for change in (dict(mqtt=POWER + "/on"), dict(mqtt=BASE + "temperature"),
                       dict(mqtt=LEVEL), dict(mqtt=BASE + "not_in_inventory")):
            device = lamp()
            device["capabilities"][0].update(change)
            self.assertFalse(api.upsert_device(device)["ok"], change)
        doc = self.provision()
        private = DeviceRegistry(doc)
        self.assertNotIn(POWER, private.subscribe_topics())
        self.assertEqual(private.catalogue_items(), [])
        reg = DeviceRegistry(doc, profile="cloud")
        self.assertEqual(reg.discovery_devices("yandex"), [])
        self.assertEqual(len(reg.discovery_devices("cloud")), 1)
        self.assertEqual(projection.project(reg.catalogue_items(), {}).accessories, [])
        doc["devices"][0].update(homekit_visible=True, alice_visible=True)
        reg = DeviceRegistry(doc)
        self.assertEqual(len(reg.discovery_devices("yandex")), 1)
        spec, = projection.project(reg.catalogue_items(), {}).accessories
        self.assertIn("Lightbulb", [s.service for s in spec.services])

    def test_homekit_write_is_private_and_offline_rejected(self):
        doc = self.provision()
        doc["devices"][0]["homekit_visible"] = True
        registry = DeviceRegistry(doc, profile="homekit")
        publish = Mock(return_value=True)
        bridge = Engine(registry, AidStore(str(self.devices.with_name("aids.json"))), publish)
        bridge.rebuild()
        bridge.note_mqtt(POWER, "0", True)
        bridge.note_mqtt(LEVEL, "36", True)
        setter = next(b for b in bridge.specs[0].services[0].bindings if b.char == "Brightness")
        bridge.write("hall", setter, 55)
        publish.assert_called_once_with(COMMAND + "brightness/on", "55")
        self.assertEqual(registry.get_cached(LEVEL), "36")
        bridge.note_mqtt(WILL, "r", False)
        with self.assertRaises(WriteRefused):
            bridge.write("hall", setter, 19)
        self.assertEqual(publish.call_count, 1)

    def test_sensor_conversions_and_sleepy_device(self):
        self.values.update(contact=1, pressure=101.3)
        self.row.update(controls=list(self.values), observed={k: time.time() for k in self.values})
        self.refresh()
        result = api.upsert_device(dict(name="Room", type="devices.types.sensor", alice_visible=True,
            properties=[
                dict(type="devices.properties.float", mqtt=BASE+"pressure", scale=7.50062,
                     parameters=dict(instance="pressure", unit="unit.pressure.mmhg")),
                dict(type="devices.properties.event", mqtt=BASE+"contact",
                     parameters=dict(instance="open", events=[dict(value="opened"), dict(value="closed")]))]))
        self.assertTrue(result["ok"], result)
        clock = Mock(return_value=100)
        reg = DeviceRegistry(config_store.load_devices(), clock=clock)
        reg.note_mqtt(BASE+"pressure", "101.3")
        reg.note_mqtt(BASE+"contact", "1")
        clock.return_value = 20000
        props = reg.query_devices()[0]["properties"]
        self.assertEqual([p["state"]["value"] for p in props], [round(101.3 * 7.50062, 3), "opened"])
        self.values.pop("pressure")
        self.refresh()
        self.assertEqual(len(reg.query_devices()[0]["properties"]), 1)

    def test_registry_drops_spoof_and_only_reports_live_observations(self):
        reg = DeviceRegistry(self.provision(), profile="cloud")
        self.assertIn(WILL, reg.subscribe_topics())
        self.assertFalse(reg.note_mqtt(POWER, "1"))
        self.assertIsNone(reg.get_cached(POWER))
        reg.note_mqtt(POWER, "0", retained=True)
        reg.note_mqtt(LEVEL, "36", retained=True)

        def commands(value):
            _, sent = reg.apply_actions_tracked([dict(id="hall", capabilities=[
                dict(type=RANGE, state=dict(instance="brightness", value=value))])])
            return [row[:2] for row in sent]

        self.assertEqual(commands(37), [(COMMAND + "brightness/on", "37")])
        for value in (-1, True, 0.1, 101):
            self.assertEqual(commands(value), [])
        self.assertEqual(reg.get_cached(LEVEL), "36")
        reg.note_mqtt(WILL, "r")
        self.assertEqual(commands(37), [])
        self.assertEqual(reg.query_devices()[0]["error_code"], "DEVICE_UNREACHABLE")
        reg.note_mqtt(WILL, "")
        self.assertTrue(commands(37))
        self.row["online"] = False
        self.refresh()
        self.assertEqual(commands(37), [])
        self.row["online"] = True
        self.refresh()
        os.utime(self.snapshot, (1, 1))
        self.assertEqual(commands(37), [])

    def test_rules_drops_unconfirmed_values_and_never_echoes_a_command(self):
        self.provision()
        broker = Mock()
        broker.publish.return_value.rc = 0
        app = service.RulesApp(broker, self.scenes)
        app._apply_message(POWER, "0", retain=True)
        broker.reset_mock()
        self.assertIsNone(app.pub("hall", "on_off", True))
        broker.publish.assert_called_once_with(COMMAND + "power/on", "1", qos=0, retain=False)
        app._apply_message(POWER, "1")
        app._apply_message("/devices/hall/controls/on_off", "1")
        self.assertIs(app.state["hall"]["on_off"], False)
        self.values["power"] = 1
        self.refresh()
        app._apply_message(POWER, "1")
        self.assertIs(app.state["hall"]["on_off"], True)
        app._apply_message(LEVEL + "/meta/error", "r")
        self.assertTrue(app.pub("hall", "range", 54, "brightness"))
        app._apply_message(LEVEL + "/meta/error", "")
        self.assertIsNone(app.pub("hall", "range", 54, "brightness"))
        app._apply_message(WILL, "r")
        # Engine.forget_state keeps a None marker so level comparisons see unknown.
        self.assertIsNone(app.state["hall"]["on_off"])
        self.assertTrue(app.pub("hall", "on_off", False))
        app._apply_message(WILL, "")
        self.assertTrue(app.pub(MID, "power", True))
        broker.publish.return_value.rc = 1
        self.assertTrue(app.pub("hall", "on_off", True))

    def test_reconnect_replays_seed_rules_without_retriggering_even_after_forget(self):
        self.provision()
        self.row["observed"]["power"] = time.time() - 3600
        self.refresh()
        app = service.RulesApp(Mock(), self.scenes)
        with patch.object(app.engine, "on_state", wraps=app.engine.on_state) as dispatch:
            app._apply_message(POWER, "0", retain=True)
            for fault in (WILL, "/devices/" + MID + "/meta/error", POWER + "/meta/error"):
                app._apply_message(fault, "r")
                self.assertIsNone(app.state["hall"]["on_off"])
                app._apply_message(fault, "")
                # A retained publication reaches existing subscribers as a live packet.
                app._apply_message(POWER, "0", retain=False)
                self.assertIs(app.state["hall"]["on_off"], False)
                dispatch.assert_not_called()
            self.values["power"] = 1
            self.row["observed"]["power"] = time.time()
            self.refresh()
            app._apply_message(POWER, "1")
            dispatch.assert_any_call("hall", "on_off", True)
            dispatch.reset_mock()
            app._apply_message(WILL, "r")
            app._apply_message(WILL, "")
            app._apply_message(POWER, "1")
            dispatch.assert_not_called()
            self.assertIs(app.state["hall"]["on_off"], True)

    def test_replay_cannot_refresh_home_quality_or_radio_evidence(self):
        registry = DeviceRegistry(self.provision(), profile="cloud")
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        adapter = Mock(spec=["features", "revision", "scenarios"])
        adapter.features.return_value = {}
        adapter.scenarios.return_value = None
        home = Dispatcher("board", registry, Mock(), ledger, adapter)
        stamp = time.time() - 3600
        self.row["observed"].update(power=stamp, brightness=stamp)
        self.refresh()
        home.note_mqtt(POWER, "0", retained=True)
        home.note_mqtt(LEVEL, "36", retained=True)
        home.note_mqtt(WILL, "r")
        home.note_mqtt(WILL, "")
        home.note_mqtt(POWER, "0")
        reading = home.snapshot()["devices"][0]["capabilities"][0]
        self.assertEqual(reading["observed_at"], stamp)
        self.assertNotEqual(reading["quality"], "live")
        self.assertFalse(reading["can_control"])
        self.row["observed"]["power"] = time.time()
        self.refresh()
        home.note_mqtt(POWER, "0")
        reading = home.snapshot()["devices"][0]["capabilities"][0]
        self.assertEqual(reading["observed_at"], self.row["observed"]["power"])
        self.assertEqual(reading["quality"], "live")
        self.assertTrue(reading["can_control"])

    def test_home_ledger_requires_later_matching_radio_observation(self):
        registry = DeviceRegistry(self.provision(), profile="cloud")
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        publish = Mock()
        home = Dispatcher("board", registry, publish, ledger, Mock())
        home.note_mqtt(LEVEL, "36", retained=True)
        home.note_mqtt(BASE + "uptime_s", "12")
        lease = home.request("POST", "/lease", body={})[1]["lease"]["lease_id"]
        command = dict(command_id=str(uuid.uuid4()), lease_id=lease, operation="device.control",
                       target=dict(device_id="hall"), capability=dict(type=RANGE, instance="brightness"), value=36)
        result = home.request("POST", "/commands", body=command)[1]
        self.assertEqual(result["receipt"]["status"], "published")
        publish.assert_called_once_with(COMMAND + "brightness/on", "36")
        home.note_mqtt(LEVEL, "36")
        self.assertEqual(ledger.get(command["command_id"])["status"], "published")
        self.row["observed"]["brightness"] = time.time()
        self.refresh()
        home.note_mqtt(LEVEL, "36", retained=True)
        self.assertEqual(ledger.get(command["command_id"])["status"], "published")
        home.note_mqtt(LEVEL, "36")
        self.assertEqual(ledger.get(command["command_id"])["status"], "observed")

    def _radio_home(self, prefix):
        self.row["id"] = prefix + MID[2:]
        self.refresh()
        device = lamp()
        for cap in device["capabilities"]:
            cap["mqtt"] = cap["mqtt"].replace(MID, self.row["id"])
        result = api.upsert_device(device)
        self.assertTrue(result["ok"], result)
        data = config_store.load_devices()
        data["devices"][0].update(homekit_visible=True, alice_visible=True)
        return data

    def test_zwave_receipts_require_exact_quantized_readback(self):
        reg = DeviceRegistry(self._radio_home("zw"), profile="cloud")
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        publish = Mock()
        home = Dispatcher("board", reg, publish, ledger, Mock())
        level = LEVEL.replace(MID, self.row["id"])
        home.note_mqtt(level, "36")
        lease = home.request("POST", "/lease", body={})[1]["lease"]["lease_id"]
        for requested, actual in ((0, 0), (1, 1), (49, 49), (50, 51), (51, 51), (100, 100)):
            with self.subTest(requested=requested):
                cid = str(uuid.uuid4())
                cmd = dict(command_id=cid, lease_id=lease, operation="device.control",
                           target=dict(device_id="hall"), capability=dict(type=RANGE, instance="brightness"),
                           value=requested)
                self.assertEqual(home.request("POST", "/commands", body=cmd)[1]["receipt"]["status"],
                                 "published")
                publish.assert_called_with("/sa02m-radio/" + self.row["id"] + "/controls/brightness/on",
                                           str(requested))
                for report in (actual - 1 if actual else 1, actual):
                    self.values["brightness"] = report
                    self.row["observed"]["brightness"] = time.time()
                    self.refresh()
                    home.note_mqtt(level, str(report))
                    self.assertEqual(ledger.get(cid)["status"], "observed" if actual == report else "published")

    def test_zigbee_brightness_is_not_rounded_to_zwave_scale(self):
        ledger = Ledger(":memory:")
        self.addCleanup(ledger.close)
        home = Dispatcher("board", DeviceRegistry(self.provision(), profile="cloud"), Mock(), ledger, Mock())
        home.note_mqtt(LEVEL, "36")
        lease = home.request("POST", "/lease", body={})[1]["lease"]["lease_id"]
        cid = str(uuid.uuid4())
        cmd = dict(command_id=cid, lease_id=lease, operation="device.control", target=dict(device_id="hall"),
                   capability=dict(type=RANGE, instance="brightness"), value=50)
        self.assertEqual(home.request("POST", "/commands", body=cmd)[1]["receipt"]["status"], "published")
        for report in (51, 50):
            self.values["brightness"] = report
            self.row["observed"]["brightness"] = time.time()
            self.refresh()
            home.note_mqtt(LEVEL, str(report))
            self.assertEqual(ledger.get(cid)["status"], "observed" if report == 50 else "published")

    def test_zwave_private_route_for_homekit_alice_and_rules(self):
        data = self._radio_home("zw")
        mid = self.row["id"]
        power, level = POWER.replace(MID, mid), LEVEL.replace(MID, mid)
        command = COMMAND.replace(MID, mid)
        reg = DeviceRegistry(data)
        self.assertIn(power, reg.subscribe_topics())
        reg.note_mqtt(power, "0")
        reg.note_mqtt(level, "36")
        _, tx = reg.apply_actions([dict(id="hall", capabilities=[
            dict(type=RANGE, state=dict(instance="brightness", value=50))])])
        self.assertEqual(tx, [(command + "brightness/on", "50")])
        self.assertEqual(reg.get_cached(level), "36")
        hap = DeviceRegistry(data, profile="homekit")
        send = Mock(return_value=True)
        kit = Engine(hap, AidStore(str(self.devices.with_name("aids.json"))), send)
        kit.rebuild()
        kit.note_mqtt(power, "0", False)
        kit.note_mqtt(level, "36", False)
        setter = next(b for b in kit.specs[0].services[0].bindings if b.char == "Brightness")
        kit.write("hall", setter, 50)
        send.assert_called_once_with(command + "brightness/on", "50")
        self.assertEqual(hap.get_cached(level), "36")
        broker = Mock()
        broker.publish.return_value.rc = 0
        rules = service.RulesApp(broker, self.scenes)
        rules._apply_message(power, "0", retain=True)
        broker.reset_mock()
        self.assertIsNone(rules.pub("hall", "on_off", True))
        broker.publish.assert_called_once_with(command + "power/on", "1", qos=0, retain=False)
        self.assertTrue(rules.pub(mid, "power", True))
        self.assertIs(rules.state["hall"]["on_off"], False)
        kit.take_updates()
        kit.note_mqtt(WILL, "r", False)
        self.assertEqual(kit.devices_for(WILL), {"hall"})
        self.assertEqual([(did, online) for did, _values, online in kit.take_updates()], [("hall", False)])
        with self.assertRaises(WriteRefused):
            kit.write("hall", setter, 51)
        self.assertEqual(send.call_count, 1)

    def test_ble_read_only_and_cloud_export_opt_in(self):
        from sa02m_alice.config import zigbee
        self.row["id"] = "ble_0000000000000001_1"
        mid = self.row["id"]
        base = "/devices/" + mid + "/controls/"
        self.refresh()
        entries = [d for d in inventory.build_mqtt_inventory()["devices"] if d["type"] == "ble"]
        self.assertEqual([item["port"] for item in entries], ["Bluetooth LE"])
        self.assertEqual({c["topic"] for c in entries[0]["channels"]["other"]},
                         {base + "temperature", base + "battery"})
        self.assertTrue(all(c["command_supported"] is False for c in entries[0]["channels"]["other"]))
        device = lamp()
        for cap in device["capabilities"]:
            cap["mqtt"] = cap["mqtt"].replace(MID, mid)
        self.assertFalse(api.upsert_device(device)["ok"])
        self.assertTrue(inventory.led_readonly_source()(base + "power"))
        self.assertFalse(zigbee.valid_action(base + "power", 1))
        self.assertFalse(zigbee.observed(base + "power"))
        item = dict(name="Air", id="air", type="devices.types.sensor", properties=[
            dict(type="devices.properties.float", mqtt=base+"temperature",
                 parameters=dict(instance="temperature", unit="unit.temperature.celsius"))])
        self.assertTrue(api.upsert_device(item)["ok"])
        doc = config_store.load_devices()
        self.assertFalse(doc["devices"][0]["alice_visible"])
        self.assertNotIn(base + "temperature", DeviceRegistry(doc).subscribe_topics())
        registry = DeviceRegistry(doc, profile="cloud")
        self.assertFalse(registry.note_mqtt(base+"temperature", "300"))
        registry.note_mqtt(base+"temperature", "21.5")
        self.assertEqual(registry.query_devices()[0]["properties"][0]["state"]["value"], 21.5)
        self.assertFalse(projection.project(registry.catalogue_items(), {}).accessories)
        doc["devices"][0].update(homekit_visible=True, alice_visible=True)
        enabled = DeviceRegistry(doc)
        self.assertIn(base + "temperature", enabled.subscribe_topics())
        self.assertTrue(projection.project(enabled.catalogue_items(), {}).accessories)
        broker = Mock()
        rules = service.RulesApp(broker, self.scenes)
        self.assertTrue(rules.pub(mid, "power", True))
        self.row["online"] = False
        self.refresh()
        self.assertEqual(registry.query_devices()[0]["error_code"], "DEVICE_UNREACHABLE")

    def test_rejects_unadmitted_and_secure_channels_in_radio_snapshot(self):
        from sa02m_alice.config import zigbee
        hidden = dict(self.row, id="ble_0022113344556677_1", saved=False)
        protected = dict(self.row, id="zw_0022113344556677_1", secure=True)
        self.refresh(hidden, protected)
        self.assertEqual(set(zigbee.inventory()), {MID})
        for entry in hidden, protected:
            path = "/devices/" + entry["id"] + "/controls/"
            self.assertFalse(zigbee.observed(path + "temperature", "21.5"))
            self.assertFalse(zigbee.online(path + "uptime_s"))
            self.assertFalse(zigbee.valid_binding(dict(lamp()["capabilities"][0], mqtt=path + "power")))
