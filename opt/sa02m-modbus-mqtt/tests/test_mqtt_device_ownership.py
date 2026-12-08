"""A MQTT identity is one writer, independently of Modbus routing."""
import unittest
from unittest.mock import Mock, patch

from test_template_poller import bridge
import sa02m_telemetry


class MqttDeviceOwnership(unittest.TestCase):
    def test_strings_and_numeric_aliases_do_not_register_on_different_ports(self):
        pub = Mock()
        pub.bridge_id = "status-custom"
        rows = [
            dict(id=42, type="dtv", port="/dev/COM2", address=12),
            dict(id="42", type="dtv", port="/dev/COM1", address=28),
            dict(id="status-custom", type="dtv", port="/dev/COM3", address=13),
            dict(id="sa02m-audio", type="dtv", port="/dev/COM4", address=9),
            dict(id="only-one", type="dtv", port="/dev/COM5", address=1),
        ]
        with patch.object(bridge, "_pollers", []), self.assertLogs("bridge", level="ERROR"):
            buses, fmb, refused = bridge.compose_pollers(rows, pub)
        pub.register_device.assert_called_once_with("only-one")
        self.assertEqual([x["reason"] for x in refused],
                         ["duplicate_mqtt_device_id"] * 2 + ["reserved_mqtt_device_id"] * 2)
        self.assertEqual(len(buses), 1)
        self.assertEqual(len(fmb), 1)

    def test_runtime_catches_board_status_collision_before_opening_broker(self):
        with (patch.object(bridge, "load_config", return_value={"mqtt":{"bridge_device_id":"board-A"}}),
              patch.object(bridge.signal, "signal"),
              patch.object(sa02m_telemetry, "get_device_id", return_value="board-A"),
              patch.object(bridge, "MQTTPublisher") as publisher,
              self.assertRaisesRegex(ValueError, "reserved")):
            bridge.main()
        publisher.assert_not_called()

    def test_malformed_row_cannot_register_or_disable_another_valid_producer(self):
        rows = [dict(id="clash",type="unknown"), dict(id="clash",type="dtv",address=2)]
        admitted, refused = bridge.prepare_poller_registration(rows, Mock())
        self.assertEqual(list(admitted), [1])
        self.assertEqual([r["reason"] for r in refused], ["invalid_poller_config"])
