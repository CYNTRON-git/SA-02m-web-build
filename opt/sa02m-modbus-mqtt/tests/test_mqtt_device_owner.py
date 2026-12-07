#!/usr/bin/env python3
"""Real admission and publisher registry; no broker, sockets or worker threads."""

import sys
import unittest
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import bridge_mqtt
import bridge_serial
import modbus_mqtt_bridge as bridge


def led(device_id, address, **extra):
    return {"id": device_id, "type": "led", "port": "/dev/COM2", "baudrate": 9600, "address": address, **extra}


def power_topic(device_id):
    return f"/devices/{device_id}/controls/power/on"


class TestMqttDeviceOwner(unittest.TestCase):
    def compose(self, rows):
        wire = mock.Mock()
        with (mock.patch.object(bridge_mqtt.mqtt, "Client", return_value=wire),
              mock.patch.object(bridge, "_pollers", []),
              mock.patch.object(bridge_serial, "get_port", side_effect=AssertionError("serial accessed")),
              mock.patch("socket.socket", side_effect=AssertionError("socket opened")),
              mock.patch("threading.Thread.start", side_effect=AssertionError("worker started"))):
            pub = bridge_mqtt.MQTTPublisher({"availability": False})
            groups, fmb, refused = bridge.compose_pollers(rows, pub)
            for group in groups.values():
                for poller in group:
                    poller.setup()
            before_reconnect = list(wire.message_callback_add.call_args_list)
            wire.reset_mock()
            pub._on_connect(wire, None, {}, 0)
            after_reconnect = list(wire.message_callback_add.call_args_list)
        devices = [(poller.device_id, poller.address) for group in groups.values() for poller in group]
        return devices, fmb, refused, pub, before_reconnect, after_reconnect

    def assert_power_owners(self, state, expected_ids):
        devices, _fmb, _refused, pub, installed, reinstalled = state
        self.assertEqual(list(pub.device_online_snapshot(include_unknown=True)), [d for d, _ in devices])
        for device_id in expected_ids:
            topic = power_topic(device_id)
            self.assertIn(topic, pub._subscriptions)
            for registrations in (installed, reinstalled):
                self.assertEqual([call.args[1] for call in registrations if call.args[0] == topic],
                                 [pub._subscriptions[topic]])
        for registrations in (installed, reinstalled):
            self.assertEqual({call.args[0] for call in registrations if call.args[0].endswith("/power/on")},
                             {power_topic(device_id) for device_id in expected_ids})

    def test_exact_id_refuses_both_units_in_both_orders_without_affecting_parent(self):
        for left, right in ((3, 4), (4, 3)):
            with self.subTest(order=(left, right)):
                state = self.compose([led("floor/kitchen", left), led("floor", 5),
                                      led("floor/kitchen", right), led(" floor/kitchen", 6)])
                devices, fmb, refused, _pub, _installed, _reinstalled = state
                self.assertEqual(devices, [("floor", 5), (" floor/kitchen", 6)])
                self.assertEqual(refused, [
                    {"index": i, "id": "floor/kitchen", "reason": "duplicate_mqtt_device_id"}
                    for i in (0, 2)
                ])
                self.assertEqual([fmb["/dev/COM2:9600"]._devices[unit]["id"]
                                  for unit in (5, 6)], ["floor", " floor/kitchen"])
                self.assertNotIn(left, fmb["/dev/COM2:9600"]._devices)
                self.assertNotIn(right, fmb["/dev/COM2:9600"]._devices)
                self.assert_power_owners(state, ["floor", " floor/kitchen"])

    def test_numeric_id_and_its_literal_string_share_exactly_one_wire_id(self):
        state = self.compose([led(17, 3), led("17", 4), led("017", 5)])
        self.assertEqual(state[0], [("017", 5)])
        self.assertEqual(state[2], [
            {"index": 0, "id": 17, "reason": "duplicate_mqtt_device_id"},
            {"index": 1, "id": "17", "reason": "duplicate_mqtt_device_id"},
        ])
        self.assert_power_owners(state, ["017"])

    def test_a_fresh_publisher_after_restart_does_not_inherit_the_previous_owner_and_unique_config_recovers(self):
        name = "floor/kitchen"
        row = led(name, 3)
        initial = self.compose([row])
        conflicting = self.compose([row, led(name, 4, port="/dev/COM3")])
        fixed = self.compose([row, led("floor/utility", 4, port="/dev/COM3")])
        self.assert_power_owners(initial, [name])
        self.assertEqual(conflicting[0], [])
        self.assertEqual(conflicting[1], {})
        self.assert_power_owners(conflicting, [])
        self.assertNotIn(power_topic(name), conflicting[3]._subscriptions)
        self.assertEqual(fixed[0], [(name, 3), ("floor/utility", 4)])
        self.assertEqual(fixed[2], [])
        self.assert_power_owners(fixed, [name, "floor/utility"])

    def test_existing_physical_duplicate_and_invalid_driver_refusals_are_not_reclassified(self):
        # Same-unit rows still fail for their physical conflict. A malformed
        # row that cannot be constructed is not an admitted MQTT producer.
        state = self.compose([led("a", 3), led("b", 3), led("safe", 4),
                              {**led("safe", 5), "type": "not-a-driver"}])
        self.assertEqual(state[0], [("safe", 4)])
        self.assertEqual(state[2], [
            {"index": 0, "id": "a", "reason": "duplicate_modbus_address"},
            {"index": 1, "id": "b", "reason": "duplicate_modbus_address"},
            {"index": 3, "id": "safe", "reason": "invalid_poller_config"},
        ])
        self.assert_power_owners(state, ["safe"])


if __name__ == "__main__":
    unittest.main()
