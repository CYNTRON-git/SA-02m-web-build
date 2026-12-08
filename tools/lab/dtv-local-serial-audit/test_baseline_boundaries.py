"""Reproduce the 1.0.8.2 boundaries, not release gates for future code."""
import os
from pathlib import Path
import sys
import tempfile
import time
import unittest
from unittest.mock import Mock, patch

MODULE = Path(__file__).resolve().parents[3] / 'opt' / 'sa02m-modbus-mqtt'
sys.path.insert(0, str(MODULE))
from bridge_dtv_ce import DTVPoller
import bridge_mqtt as bm
import mqtt_live_snapshot as snap

ID = 'audit-fixture-dtv'
PIN = 0x80ff0001


def _dtv():
    return DTVPoller({'id': ID, 'port': '/dev/COM4', 'address': 12, 'type': 'dtv'}, Mock())


class BaselineEvidence(unittest.TestCase):
    def test_poller_has_no_serial_channel_or_read(self):
        p = _dtv()
        with patch.object(p, 'read_input_registers', return_value=[330]) as read:
            p._publish_meta()
            p._poll_diag()
        self.assertNotIn((p.address, 270, 2), [c.args for c in read.call_args_list])
        self.assertNotIn('serial', [c.args[1] for c in p.pub.pub_control.call_args_list])
        self.assertNotIn('serial', [c.args[1] for c in p.pub.pub_control_meta.call_args_list])

    def test_successful_generic_read_marks_device_online_before_identity_validation(self):
        p = _dtv()
        p._online = False
        port = Mock()
        port.read_input_registers.return_value = [2, 0x80ff]
        with patch.object(p, 'get_port', return_value=port), patch.object(bm.DeviceLiveCache, 'set_online'):
            words = p.read_input_registers(p.address, 270, 2)
        self.assertNotEqual(words[0] | words[1] << 16, PIN)
        self.assertIs(p._online, True)
        p.pub.device_online.assert_called_once_with(p.device_id, True)
        port.read_input_registers.assert_called_once_with(p.address, 270, 2)

    def test_diagnostic_timeout_feeds_shared_device_backoff(self):
        p = _dtv()
        p._online = True
        p._fail_threshold = 1
        port = Mock()
        port.read_input_registers.side_effect = TimeoutError()
        with patch.object(p, 'get_port', return_value=port), patch.object(bm.DeviceLiveCache, 'set_online'):
            with self.assertRaises(TimeoutError):
                p.read_input_registers(p.address, 270, 2)
        self.assertFalse(p._online)
        self.assertTrue(p.in_backoff())

    def test_other_sensor_refreshes_file_without_refreshing_serial(self):
        cache = bm.DeviceLiveCache
        with tempfile.TemporaryDirectory() as tmp, patch.object(bm, 'LIVE_CACHE_DIR', Path(tmp)), \
                patch.object(snap, 'CACHE_DIR', Path(tmp)), patch.object(cache, '_controls', {}), \
                patch.object(cache, '_online', {}):
            cache.set_online(ID, True)
            cache.set_control(ID, 'serial', str(PIN))
            cache.flush_file(ID)
            fp = Path(tmp) / (ID + '.json')
            ago = time.time() - 600
            os.utime(fp, (ago, ago))
            self.assertIsNone(snap.read_cache_file(ID))
            cache.set_control(ID, 'temp_hdc1080', '21.5')
            cache.flush_file(ID)
            out = snap.read_cache_file(ID)
            self.assertTrue(out['ok'])
            self.assertEqual(out['controls']['serial'], str(PIN))
            self.assertNotIn('serial_sample_time', out)

    def test_missing_local_file_enters_broker_fallback(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(snap, 'CACHE_DIR', Path(tmp)), \
                patch.object(snap, 'snapshot_paho', return_value={'source': 'mqtt'}) as fallback:
            self.assertEqual(snap.snapshot(ID)['source'], 'mqtt')
            fallback.assert_called_once_with(ID)


if __name__ == '__main__':
    unittest.main()
