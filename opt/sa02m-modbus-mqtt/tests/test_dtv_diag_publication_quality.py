"""A working peer read must not conceal a failed individual DTV channel."""
import unittest
from unittest.mock import Mock
from test_template_poller import bridge


class DtvDiagnosticQuality(unittest.TestCase):
    def test_one_bad_read_retains_old_sample_with_quality_while_peer_works(self):
        pub = Mock()
        p = bridge.DTVPoller({"id":"diag", "channels":{"sys":[{"key":"serial", "enabled":False}]}}, pub)
        failed = False
        def bank(unit, reg, count):
            if failed and reg == 123:
                raise TimeoutError("no synthetic sample")
            return [330 if reg == 123 else 255]
        bus = Mock()
        bus.read_input_registers.side_effect = bank
        p.get_port = lambda:bus
        p._poll_diag()
        pub.pub_control.assert_any_call("diag","mcu_vdd","3.3")
        pub.reset_mock()
        failed = True
        for _ in range(5):
            p._poll_diag()
        self.assertTrue(p._online)
        pub.pub_error.assert_any_call("diag", "mcu_vdd", "r")
        self.assertFalse(any(c.args[1]=="mcu_vdd" for c in pub.pub_control.call_args_list))
        pub.pub_control.assert_any_call("diag","mcu_temp","25.5")
        failed = False
        p._poll_diag()
        pub.pub_control.assert_any_call("diag","mcu_vdd","3.3")
        pub.pub_error.assert_called_with("diag","mcu_temp","")
        pub.pub_error.assert_any_call("diag","mcu_vdd","")
