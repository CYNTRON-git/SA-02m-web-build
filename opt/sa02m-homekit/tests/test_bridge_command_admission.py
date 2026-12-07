"""Shared Alice, HomeKit and Rules command admission without any wire I/O."""

from contextlib import ExitStack
import json
from pathlib import Path
import sys
import tempfile
import unittest
from unittest.mock import Mock, patch

from sa02m_alice.client.device_registry import DeviceRegistry
from sa02m_alice.config import bridge_families, bridge_roster, inventory, topics
from sa02m_homekit import constants
from sa02m_homekit.aid_store import AidStore
from sa02m_homekit.engine import Engine, WriteRefused
# HomeKit discovery adds its own and Alice's package roots. This one test
# deliberately crosses the Rules boundary and must opt into the sibling.
RULES_ROOT = str(Path(__file__).resolve().parents[2] / "sa02m-rules")
if RULES_ROOT not in sys.path:
    sys.path.insert(0, RULES_ROOT)
from sa02m_rules import capability_binding, service  # noqa: E402


CAP = "devices.capabilities.on_off"
ALIAS = "kitchen"
POWER = "/devices/kitchen/controls/power"
ALARM = "/devices/kitchen/controls/ocp_r"
OUTSIDE = "/devices/manual/controls/power"


def row(name, kind, addr):
    return {"id":name, "type":kind, "port":"/dev/COM1", "address":addr}


def device(name, topic):
    return {"id":name, "name":name, "type":"devices.types.switch", "homekit_visible":True,
            "capabilities":[{"type":CAP, "mqtt":topic, "writable":True}]}


def action(name):
    return [{"id":name, "capabilities":[{"type":CAP,
            "state":{"instance":"on", "value":False}}]}]


class BridgeCommandAdmissionTests(unittest.TestCase):
    def setUp(self):
        stack = ExitStack()
        self.addCleanup(stack.close)
        self.root = Path(stack.enter_context(tempfile.TemporaryDirectory()))
        self.source = self.root / "bridge.yaml"
        self.index = self.root / "families.json"
        stack.enter_context(patch.object(bridge_families, "INDEX", self.index))
        stack.enter_context(patch.object(topics, "YAML_CANDIDATES", (self.source,)))
        self.doc = {"devices":[device("lamp", POWER), device("manual", OUTSIDE)]}

    def config(self, *rows):
        draft = self.source.with_suffix(".next")
        draft.write_text(json.dumps({"devices":list(rows)}))
        draft.replace(self.source)

    def collision(self, *, mixed=False):
        rows = [row(ALIAS, "led", 1), row("conflict", "template", 1)]
        if mixed:
            rows.append(row("healthy", "template", 3))
        self.config(*rows)
        prepared, refused = bridge_roster.bridge_admission(rows)
        self.assertEqual({entry["reason"] for entry in refused}, {"duplicate_modbus_address"})
        self.assertEqual([identifier for _kind, identifier in prepared], ["healthy"] if mixed else [])

    def assert_blocked(self, reader):
        self.assertEqual(reader.reason(POWER), "not_admitted")
        self.assertEqual(reader.reason(ALARM), "not_admitted")
        self.assertEqual(reader.reason(OUTSIDE), "")

    def test_all_refused_is_negative_evidence_and_roundtrips_in_redacted_index(self):
        self.collision()
        evidence = bridge_roster.admitted_families(bridge_roster.load_yaml(self.source))
        self.assertEqual(evidence.blocked, {ALIAS, "conflict"})
        self.assert_blocked(inventory.led_readonly_source())
        bridge_families.write_index(self.source, self.index)
        self.assertEqual(json.loads(self.index.read_text())["blocked"], ["conflict", ALIAS])
        with patch.object(bridge_families.os, "access", return_value=False):
            self.assert_blocked(inventory.led_readonly_source())

    def test_previous_template_never_allows_refused_led_and_fix_can_restore(self):
        self.config(row(ALIAS, "template", 1), row("healthy", "template", 3))
        warm = inventory.led_readonly_source(follow_changes=True)
        self.assertEqual(warm.reason(ALARM), "")
        self.collision(mixed=True)
        for reader in (warm, inventory.led_readonly_source()):
            self.assert_blocked(reader)
            self.assertEqual(reader.reason("/devices/healthy/controls/ocp_r"), "")
        self.config(row(ALIAS, "led", 1), row("healthy", "template", 3))
        self.assertEqual(warm.reason(POWER), "")
        self.assertEqual(warm.reason(ALARM), "read_only")

    def test_ambiguous_mqtt_id_even_on_two_valid_physical_addresses_is_blocked(self):
        self.config(row(ALIAS, "template", 1), row(ALIAS, "template", 2))
        reader = inventory.led_readonly_source()
        self.assert_blocked(reader)

    def test_rules_checks_stored_and_raw_topics_in_current_and_mixed_install(self):
        path = self.root / "devices.conf"
        path.write_text(json.dumps(self.doc))
        for mixed_install in (False, True):
            with self.subTest(mixed_install=mixed_install), ExitStack() as stack:
                if mixed_install:
                    stack.enter_context(patch.object(capability_binding, "led_readonly_source", None))
                stack.enter_context(patch.object(service, "ALICE_DEVICES", str(path)))
                self.config(row(ALIAS, "template", 1))
                client = Mock()
                rules = service.RulesApp(client, str(self.root / "rules.json"))
                self.assertEqual(rules.check_target("lamp", "on_off"), "")
                self.collision(mixed=True)
                client.reset_mock()
                self.assertEqual(rules.pub("lamp", "on_off", True), "not admitted")
                self.assertEqual(rules.pub(ALIAS, "power", True), "not admitted")
                client.publish.assert_not_called()
                self.assertIsNone(rules.pub("manual", "on_off", True))
                client.publish.assert_called_once_with(OUTSIDE + "/on", "1", qos=1, retain=False)

    def test_alice_and_homekit_refuse_cached_commands_but_retain_readback(self):
        self.config(row(ALIAS, "template", 1))
        registry = DeviceRegistry(self.doc, profile=constants.CATALOGUE_PROFILE)
        publish = Mock(return_value=True)
        engine = Engine(registry, AidStore(str(self.root / "aids.json")), publish)
        engine.rebuild()
        binding = next(spec for spec in engine.specs if spec.device_id == "lamp").services[0].bindings[0]
        engine.note_mqtt(POWER, "1", False)
        engine.note_mqtt(OUTSIDE, "1", False)
        self.collision(mixed=True)
        results, commands = registry.apply_actions(action("lamp"))
        self.assertEqual(results[0]["capabilities"][0]["error_code"], "DEVICE_UNREACHABLE")
        self.assertEqual(commands, [])
        self.assertEqual(registry.get_cached(POWER), "1")
        with self.assertLogs("sa02m_homekit.engine", "WARNING"), self.assertRaises(WriteRefused):
            engine.write("lamp", binding, False)
        publish.assert_not_called()
        engine.write("manual", binding, False)
        publish.assert_called_once_with(OUTSIDE + "/on", "0")

    def test_old_schema_and_producer_dependency_replacement_cannot_authorize(self):
        self.config(row(ALIAS, "template", 1))
        producer = self.root / "modbus_mqtt_bridge.py"
        dependency = self.root / "bridge_bus.py"
        producer.write_text("# inert revision fixture")
        dependency.write_text("# revision A")
        with patch.object(bridge_families, "PRODUCER", producer):
            bridge_families.write_index(self.source, self.index)
            current = json.loads(self.index.read_text())
            reader = inventory.led_readonly_source(follow_changes=True)
            self.assertEqual(reader.reason(POWER), "")
            legacy = dict(current, revision=[5, *current["revision"][1:]])
            self.index.write_text(json.dumps(legacy))
            with patch.object(bridge_families.os, "access", return_value=False):
                self.assertEqual(bridge_families.load_families((self.source,), topics._load_yaml), (None, True))
                for consumer in (reader, inventory.led_readonly_source()):
                    self.assertEqual(consumer.reason(POWER), "not_admitted")
                    self.assertEqual(consumer.reason(OUTSIDE), "")
            self.index.write_text(json.dumps(current))
            dependency.write_text("# revision B changes the dependency")
            with patch.object(bridge_families.os, "access", return_value=False):
                self.assertEqual(bridge_families.load_families((self.source,), topics._load_yaml), (None, True))
                self.assertEqual(reader.reason(POWER), "not_admitted")


    def test_confirmed_nested_owner_is_offline_only_at_its_own_metadata_topic(self):
        nested = "/devices/floor/kitchen/controls/power"
        parent = "/devices/floor/controls/power"
        exact_down = "/devices/floor/kitchen/meta/error"
        parent_down = "/devices/floor/meta/error"
        self.config(row("floor/kitchen", "led", 1), row("floor", "template", 2))
        guard = inventory.led_readonly_source()
        self.assertEqual(guard.reason("/devices/floor/kitchen/controls/ocp_r"), "read_only")
        self.assertEqual(guard.reason("/devices/floor/controls/ocp_r"), "")
        registry = DeviceRegistry({"devices":[device("lamp", nested), device("parent", parent)]},
                                  profile=constants.CATALOGUE_PROFILE)
        publish = Mock(return_value=True)
        engine = Engine(registry, AidStore(str(self.root / "aids.json")), publish)
        engine.rebuild()
        binding = next(spec for spec in engine.specs if spec.device_id == "lamp").services[0].bindings[0]
        self.assertIn(exact_down, registry.subscribe_topics())
        self.assertEqual(engine.devices_for(exact_down), {"lamp"})
        self.assertEqual(engine.devices_for(parent_down), {"parent"})
        for topic in (nested, parent):
            engine.note_mqtt(topic, "1", False)
        engine.note_mqtt(exact_down, "r", False)
        self.assertEqual(registry.apply_actions(action("lamp"))[1], [])
        self.assertEqual(registry.apply_actions(action("parent"))[1], [(parent + "/on", "0")])
        with self.assertLogs("sa02m_homekit.engine", "WARNING"), self.assertRaises(WriteRefused):
            engine.write("lamp", binding, False)
        publish.assert_not_called()
        engine.note_mqtt(exact_down, "", False)
        engine.note_mqtt(parent_down, "r", False)
        engine.write("lamp", binding, False)
        publish.assert_called_once_with(nested + "/on", "0")
        self.assertEqual(registry.apply_actions(action("parent"))[1], [])

    def test_owner_is_not_guessed_from_unknown_or_canonical_looking_nested_path(self):
        self.config(row("floor", "template", 2), row("led-COM2-19", "template", 3))
        outside = "/devices/floor/led-COM2-19/controls/power"
        registry = DeviceRegistry({"devices":[device("manual", outside)]})
        self.assertIsNone(registry.mqtt_owner(outside))
        self.assertEqual(registry.mqtt_owner("/devices/led-COM2-19/controls/power"), "led-COM2-19")
        self.assertEqual(inventory.led_readonly_source().reason("/devices/led-COM2-19/controls/ocp_r"), "")
        registry.note_mqtt(outside, "1")
        registry.note_mqtt("/devices/floor/meta/error", "r")
        self.assertEqual(registry.apply_actions(action("manual"))[1], [(outside + "/on", "0")])
        self.source.write_text("devices: [{id: floor/kitchen, type: template, type: led}]")
        uncertain = inventory.led_readonly_source()
        self.assertIsNone(uncertain.owner("/devices/floor/kitchen/controls/power"))
        self.assertEqual(uncertain.reason("/devices/floor/kitchen/controls/ocp_r"), "read_only")


    def assert_owned_write_refused(self, registry, binding):
        registry.note_mqtt(POWER, "1")
        registry.note_mqtt(OUTSIDE, "1")
        result, commands = registry.apply_actions(action("lamp"))
        self.assertEqual(commands, [])
        self.assertEqual(result[0]["capabilities"][0].get("error_code"), "DEVICE_UNREACHABLE")
        self.assertEqual(registry.get_cached(POWER), "1")
        self.assertEqual(registry.apply_actions(action("manual"))[1], [(OUTSIDE + "/on", "0")])
        publish = Mock(return_value=True)
        engine = Engine(registry, AidStore(str(self.root / "denied-aids.json")), publish)
        engine.rebuild()
        with self.assertLogs("sa02m_homekit.engine", "WARNING"), self.assertRaises(WriteRefused):
            engine.write("lamp", binding, False)
        publish.assert_not_called()

    def rules_app(self):
        path = self.root / "blocked-devices.conf"
        path.write_text(json.dumps(self.doc))
        with patch.object(service, "ALICE_DEVICES", str(path)):
            return service.RulesApp(Mock(), str(self.root / "blocked-rules.json"))

    def open_healthy_registry(self):
        self.config(row(ALIAS, "template", 1), row("previous", "template", 3))
        warm = DeviceRegistry(self.doc, profile=constants.CATALOGUE_PROFILE)
        engine = Engine(warm, AidStore(str(self.root / "seed-aids.json")), Mock())
        engine.rebuild()
        binding = next(spec for spec in engine.specs if spec.device_id == "lamp").services[0].bindings[0]
        self.assertEqual(warm._led_readonly.reason(POWER), "")
        return warm, binding

    def test_readable_malformed_source_does_not_restore_cached_permissions(self):
        warm, binding = self.open_healthy_registry()
        bridge_families.write_index(self.source, self.index)
        for legacy in (False, True):
            with self.subTest(legacy=legacy), ExitStack() as stack:
                if legacy:
                    stack.enter_context(patch.object(capability_binding, "led_readonly_source", None))
                self.config(row(ALIAS, "template", 1), row("previous", "template", 3))
                bridge_families.write_index(self.source, self.index)
                rules = self.rules_app()
                self.assertEqual(rules.check_target("lamp", "on_off"), "")
                # Operator can read the file; parsing, not access, failed.
                self.source.write_text("devices: [")
                self.assertEqual(bridge_families.load_families((self.source,), topics._load_yaml), (None, False))
                for registry in (warm, DeviceRegistry(self.doc, profile=constants.CATALOGUE_PROFILE)):
                    self.assert_owned_write_refused(registry, binding)
                for app in (rules, self.rules_app()):
                    self.assertEqual(app.pub("lamp", "on_off", True), "not admitted")
                    app.client.publish.assert_not_called()
                    self.assertIsNone(app.pub("manual", "on_off", True))
                # An exact, valid current configuration can release the quarantine.
                self.config(row(ALIAS, "template", 1))
                self.assertEqual(rules.check_target("lamp", "on_off"), "")
                self.assertEqual(warm._led_readonly.reason(POWER), "")

    def test_missing_driver_or_entry_dependency_cannot_approve_named_rows(self):
        warm, binding = self.open_healthy_registry()
        import bridge_led
        rows = [row(ALIAS, "led", 1), row("healthy", "template", 2)]
        for fault in ("driver", "entry"):
            with self.subTest(fault=fault), ExitStack() as stack:
                self.config(*rows)
                if fault == "driver":
                    stack.enter_context(patch.object(bridge_led, "LedPoller", side_effect=ImportError("test only")))
                    accepted, refused = bridge_roster.bridge_admission(rows)
                    self.assertEqual(accepted, [("template", "healthy")])
                    self.assertEqual(refused[0]["reason"], "driver_unavailable")
                else:
                    stack.enter_context(patch.dict(sys.modules, {"serial": None}))
                    with self.assertRaises((ImportError, SystemExit)):
                        bridge_roster.bridge_admission(rows)
                families = bridge_roster.admitted_families({"devices":rows})
                for registry in (warm, DeviceRegistry(self.doc, profile=constants.CATALOGUE_PROFILE)):
                    self.assert_owned_write_refused(registry, binding)
                self.assertTrue(families.uncertain)
                self.assertEqual(families.blocked, {ALIAS, "healthy"})
                self.assertEqual(warm._led_readonly.reason("/devices/previous/controls/power"), "not_admitted")
                self.assertEqual(warm._led_readonly.reason("/devices/healthy/controls/power"), "not_admitted")
                self.assertEqual(warm._led_readonly.reason(POWER), "not_admitted")
                self.assertEqual(warm._led_readonly.reason(OUTSIDE), "")
                for legacy in (False, True):
                    with self.subTest(legacy=legacy), ExitStack() as local:
                        if legacy:
                            local.enter_context(patch.object(capability_binding, "led_readonly_source", None))
                        rules = self.rules_app()
                        self.assertEqual(rules.pub("lamp", "on_off", True), "not admitted")
                        rules.client.publish.assert_not_called()
                        self.assertIsNone(rules.pub("manual", "on_off", True))
                bridge_families.write_index(self.source, self.index)
                with patch.object(bridge_families.os, "access", return_value=False):
                    self.assertEqual(inventory.led_readonly_source().reason(POWER), "not_admitted")
        self.assertEqual(warm._led_readonly.reason(POWER), "")  # same YAML, dependency restored
        self.assertEqual(warm._led_readonly.reason(ALARM), "read_only")


    def test_old_rules_peer_has_no_authority_without_explicit_evidence_contract(self):
        warm, _binding = self.open_healthy_registry()
        bridge_families.write_index(self.source, self.index)
        old = Mock()
        old.reason.return_value = ""
        old.evidence_version = 1
        with patch.object(capability_binding, "led_readonly_source", return_value=old), \
                patch.object(inventory, "COMMAND_EVIDENCE_VERSION", 1, create=True):
            # The fallback is the installed standalone roster implementation,
            # not the older Alice reason/refresh callable with the same shape.
            rules = self.rules_app()
            self.assertEqual(rules.check_target("lamp", "on_off"), "")
            self.collision(mixed=True)
            for candidate in (rules, self.rules_app()):
                candidate.client.publish.reset_mock()
                self.assertEqual(candidate.pub("lamp", "on_off", True), "not admitted")
                self.assertEqual(candidate.pub("kitchen", "power", True), "not admitted")
                candidate.client.publish.assert_not_called()
                self.assertIsNone(candidate.pub("manual", "on_off", True))
            self.source.write_text("devices: [")
            cold = self.rules_app()
            self.assertEqual(cold.pub("lamp", "on_off", True), "not admitted")
            self.assertEqual(cold.pub("kitchen", "power", True), "not admitted")
            cold.client.publish.assert_not_called()
            self.assertIsNone(cold.pub("manual", "power", True))
            self.config(row(ALIAS, "template", 1))
            self.assertEqual(rules.check_target("lamp", "on_off"), "")
            self.assertEqual(capability_binding._roster_reader().COMMAND_EVIDENCE_VERSION, 2)
            old.reason.assert_not_called()
        self.assertEqual(warm._led_readonly.evidence_version, 2)

    def test_no_verified_rules_reader_uses_declared_names_only_as_a_denial(self):
        self.config(row(ALIAS, "led", 3))
        with patch.object(capability_binding, "_roster_reader", return_value=None), \
                patch.object(capability_binding, "led_readonly_source", None):
            rules = self.rules_app()
            self.assertEqual(rules.pub("lamp", "on_off", True), "not admitted")
            self.assertEqual(rules.pub("kitchen", "power", True), "not admitted")
            self.source.write_text("devices: [")
            self.assertEqual(rules.pub("lamp", "on_off", True), "not admitted")
            rules.client.publish.assert_not_called()
            self.assertIsNone(rules.pub("manual", "power", True))


if __name__ == "__main__":
    unittest.main()
