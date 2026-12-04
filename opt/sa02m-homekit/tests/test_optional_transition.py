"""Both optional services use this PID 1 worker, including its recovery journal."""
import importlib.util
import configparser
import json
import os
import sys
from pathlib import Path
import tempfile
import unittest
from unittest import mock


ROOT = Path(__file__).resolve().parents[3]
SPEC = importlib.util.spec_from_file_location('optional_transition', ROOT / 'usr/local/sbin/sa02m-optional-transition.py')
worker = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(worker)


class Sandbox(worker.Service):
    def __init__(self, kind, base):
        super().__init__(kind)
        self.pending = base / (kind + '.pending')
        self.receipt = base / (kind + '.report')
        self.flag = 'disable'
        self.policy = 'disabled'
        self.active = False
        self.fail = None
        self.calls = []

    def read_pending(self):
        return json.loads(self.pending.read_text()) if self.pending.exists() else None

    def arm(self):
        self.calls.append('arm')

    def intent(self, value='read'):
        if value != 'read':
            self.flag = value
        return self.flag

    def state(self):
        return self.policy, self.active

    def prepare_runtime(self, policy, action):
        self.calls.append((policy, action))

    def change_runtime(self, action):
        self.calls.append(action)
        self.policy = 'enabled' if action == 'enable' else 'disabled'
        if self.fail == 'interrupted':
            raise KeyboardInterrupt()
        if self.fail:
            raise OSError('unit refused')
        self.active = action == 'enable'

    def restore_runtime(self, policy, active):
        if self.fail == 'restore':
            raise OSError('manager unavailable')
        self.policy, self.active = policy, active

    @property
    def phase(self):
        return json.loads(self.receipt.read_text())['phase']


class OptionalTransitionTests(unittest.TestCase):
    def test_success_failure_interruption_and_restart_for_both(self):
        for kind in worker.SERVICES:
            with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                service = Sandbox(kind, Path(tmp))
                for action in ('enable', 'enable', 'disable'):
                    self.assertEqual(worker.transition(service, action), 0)
                    self.assertEqual(service.state(), worker.target_state(action))
                    self.assertFalse(service.pending.exists())
                self.assertEqual(service.calls.count('enable'), 1)
                service.fail = 'start'
                self.assertEqual(worker.transition(service, 'enable'), 1)
                self.assertEqual((service.flag, service.state(), service.phase), ('disable', ('disabled', False), 'failed'))
                service.fail = 'interrupted'
                with self.assertRaises(KeyboardInterrupt):
                    worker.transition(service, 'enable')
                self.assertTrue(service.pending.exists())
                self.assertEqual(service.flag, 'enable')
                # The next process/boot has lost all transient state. Only the
                # root-owned durable journal knows what the original policy was.
                service.receipt.unlink()
                service.fail = 'restore'
                self.assertFalse(worker.recover(service))
                self.assertEqual(service.phase, 'restore_failed')
                self.assertTrue(service.pending.exists())
                service.fail = None
                self.assertTrue(worker.recover(service))
                self.assertEqual((service.flag, service.state()), ('disable', ('disabled', False)))
                self.assertEqual(worker.transition(service, 'enable'), 0)
                service.fail = 'interrupted'
                with self.assertRaises(KeyboardInterrupt):
                    worker.transition(service, 'disable')
                self.assertTrue(worker.recover(service))
                self.assertEqual((service.flag, service.state()), ('enable', ('enabled', True)))

    def test_config_preserves_unrelated_values_and_rejects_damaged_files(self):
        with mock.patch.object(sys, 'path', [str(ROOT / ('opt/sa02m-' + k)) for k in worker.SERVICES] + sys.path):
            for kind in worker.SERVICES:
                mod = __import__('sa02m_' + kind + '.config', fromlist=['config'])
                section = mod.SECTION if kind == 'homekit' else mod.ACCOUNT
                with self.subTest(kind=kind), tempfile.TemporaryDirectory() as tmp:
                    conf = Path(tmp) / 'config'
                    original = f'[{section}]\nenabled = false\nclient_id = OPERATOR_TEST_VALUE\ninterface = future-board\n[other]\nvalue = 0%\n'
                    conf.write_text(original)
                    with mock.patch.object(mod.C, 'CONF_FILE', str(conf)), mock.patch.object(mod, 'user_uid', return_value=os.getuid()), mock.patch.object(mod, 'group_gid', return_value=os.getgid()):
                        for action in ('enable', 'disable'):
                            self.assertEqual(worker.set_intent(mod, action), action)
                            text = conf.read_text()
                            self.assertIn('client_id = OPERATOR_TEST_VALUE', text)
                            self.assertIn('interface = future-board', text)
                            self.assertIn('value = 0%', text)
                            self.assertEqual(mod.load().enabled, action == 'enable')
                        for bad in (b'\xff', b'broken INI\n', b'[unrelated]\nkey=x\n'):
                            conf.write_bytes(bad)
                            with self.assertRaises((ValueError, UnicodeError, configparser.Error)):
                                worker.set_intent(mod, 'enable')
                            self.assertEqual(conf.read_bytes(), bad)
                        conf.write_text(original)
                        with mock.patch('builtins.open', side_effect=PermissionError()):
                            with self.assertRaises(PermissionError):
                                worker.set_intent(mod, 'enable')
                        self.assertEqual(conf.read_text(), original)

    def test_symlink_and_permissive_journal_directory_are_refused_before_read(self):
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            victim = base / 'other'
            victim.mkdir()
            (victim / 'homekit.pending').write_text('{"action":"enable"}')
            journal = base / 'journal'
            journal.symlink_to(victim)
            service = worker.Service('homekit')
            service.pending = journal / 'homekit.pending'
            with self.assertRaises(ValueError):
                service.read_pending()
            journal.unlink()
            journal.mkdir(mode=0o755)
            with self.assertRaises(ValueError):
                service.read_pending()
            self.assertEqual((victim / 'homekit.pending').read_text(), '{"action":"enable"}')

    def test_config_child_retains_web_identity_without_inherited_environment(self):
        account = mock.Mock(pw_name='www-data', pw_uid=33, pw_gid=33)
        with mock.patch.object(worker.pwd, 'getpwnam', return_value=account), \
                mock.patch.object(worker.os, 'getgrouplist', return_value=[33, 199]), \
                mock.patch.object(worker, 'run', return_value='disable') as execute:
            service = worker.Service('homeconnect')
            self.assertEqual(service.intent(), 'disable')
            execute.assert_called_once_with(
                ['/usr/bin/python3', '-I', '-B', worker.SELF, 'config', 'homeconnect', 'read'],
                user=33, group=33, extra_groups=[33, 199], umask=0o077, timeout=90,
                env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'})

    def test_runtime_links_and_masked_repeat(self):
        real = worker.Service('homeconnect')
        for policy, action, flags in (
                ('enabled-runtime', 'disable', ['disable', '--runtime', '--no-reload']),
                ('enabled-runtime', 'enable', ['disable', '--runtime', '--no-reload']),
                ('masked-runtime', 'enable', ['unmask', '--runtime'])):
            with self.subTest(policy=policy, action=action), mock.patch.object(worker, 'run') as invoke:
                real.prepare_runtime(policy, action)
                invoke.assert_called_once_with(['/usr/bin/systemctl', *flags, real.unit])
        for policy in ('masked', 'masked-runtime'):
            with self.subTest(policy=policy), tempfile.TemporaryDirectory() as tmp:
                service = Sandbox('homekit', Path(tmp))
                service.policy = policy
                self.assertEqual(worker.transition(service, 'disable'), 0)
                self.assertEqual(service.policy, policy)
                self.assertNotIn('disable', service.calls)

    def test_completed_transition_survives_lost_ack(self):
        with tempfile.TemporaryDirectory() as tmp:
            service = Sandbox('homekit', Path(tmp))
            service.save('disable', 'disabled', False, 'enable')
            service.intent('enable')
            service.change_runtime('enable')
            self.assertTrue(worker.recover(service))
            self.assertEqual(service.phase, 'done')
            self.assertFalse(service.pending.exists())
