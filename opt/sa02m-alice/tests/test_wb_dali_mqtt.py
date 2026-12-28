"""No socket. The captured Paho call decides whether a command can be replayed."""
from pathlib import Path
import sys
import unittest
from unittest.mock import Mock, call

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from sa02m_alice.client.mqtt_link import MqttLink
from sa02m_alice.client.reload_watch import RetainedGrace


class DaliMQTT(unittest.TestCase):
    def test_only_the_six_gear_commands_are_nonretained_qos_zero(self):
        client = Mock()
        client.is_connected.return_value = True
        client.publish.return_value.rc = 0
        link = MqttLink("unused", 1883, topics=lambda: (), grace=RetainedGrace(), grace_s=1,
                        on_message=Mock(), client_factory=lambda _: client).connect()
        self.addCleanup(link.close)
        client.on_connect(client, None, {}, 0)
        base = "/devices/lights/controls/"
        for gear in ("dali_da1_0", "dali_da1_1", "dali_da3_u"):
            for kind in ("power", "level"):
                topic = base + gear + "_" + kind + "/on"
                link.publish_command(topic, "1")
                client.publish.assert_called_with(topic, "1", qos=0, retain=False)
        for name in ("relay_1", "dali_da1_0_power_extra", "dali_da1_2_power"):
            topic = base + name + "/on"
            link.publish_command(topic, "1")
            client.publish.assert_called_with(topic, "1", qos=1, retain=False)
        client.publish.reset_mock()
        topic = base + "dali_da1_0_level/on"
        client.is_connected.return_value = False
        with self.assertRaises(ConnectionError):
            link.publish_command(topic, "40")
        client.publish.assert_not_called()
        client.is_connected.return_value = True
        client.publish.return_value.rc = 4
        with self.assertRaises(ConnectionError):
            link.publish_command(topic, "40")
        client.on_disconnect(client, None, 0)
        client.on_connect(client, None, {}, 0)
        self.assertEqual(client.publish.call_args_list, [call(topic, "40", qos=0, retain=False)])
