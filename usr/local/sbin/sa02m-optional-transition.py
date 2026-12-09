#!/usr/bin/python3 -I
"""Finish the panel's HomeKit/Home Connect toggle in PID 1's own cgroup."""
import configparser
import fcntl
import io
import importlib
import json
import os
import stat
from pathlib import Path
import pwd
import subprocess
import sys
import tempfile
import time


SERVICES = ('homekit', 'homeconnect')
ACTIONS = ('enable', 'disable')
SELF = '/usr/local/sbin/sa02m-optional-transition.py'


def run(args, timeout=60, **identity):
    return subprocess.run(args, check=True, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                          stdin=subprocess.DEVNULL, text=True, timeout=timeout, **identity).stdout.strip()


def config(kind, value):
    # The caller drops to www-data before entering this branch. Only that user
    # may read and replace its configuration; no service credentials are read.
    if os.geteuid() == 0:
        raise ValueError('configuration requires the web account')
    sys.path.insert(0, '/opt/sa02m-' + kind)
    mod = importlib.import_module('sa02m_' + kind + '.config')
    print(set_intent(mod, value))


def set_intent(mod, value):
    # load() intentionally treats absent or malformed INI as disabled for the
    # dashboard. A mutator may not replace that file with default settings.
    parser = configparser.ConfigParser(interpolation=None)
    path = mod.C.CONF_FILE
    with open(path, encoding='utf-8') as f:
        parser.read_file(f)
    section = mod.SECTION if hasattr(mod, 'SECTION') else mod.ACCOUNT
    if not parser.has_section(section):
        raise ValueError('missing service configuration section')
    conf = mod.load()
    if conf.unreadable:
        raise ValueError('service configuration unavailable')
    current = 'enable' if conf.enabled else 'disable'
    if value == 'read' or value == current:
        return current
    # Preserve other configured fields, including additional sections and
    # individual values for which the daemon uses a safe fallback at runtime.
    parser.set(section, 'enabled', 'true' if value == 'enable' else 'false')
    buf = io.StringIO()
    parser.write(buf)
    mod.atomic_write(path, buf.getvalue(), mode=0o640, uid=mod.user_uid(mod.C.WEB_USER),
                     gid=mod.group_gid(mod.C.DAEMON_GROUP), preserve=True)
    return value



def sync_directory(directory):
    fd = os.open(directory, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(path, record, mode):
    # Both parents are root-owned. Never open a filename in a daemon's directory.
    with tempfile.NamedTemporaryFile(mode='w', dir=path.parent, delete=False) as f:
        try:
            json.dump(record, f)
            f.flush()
            os.fchmod(f.fileno(), mode)
            os.fsync(f.fileno())
            os.replace(f.name, path)
            sync_directory(path.parent)
        finally:
            Path(f.name).unlink(missing_ok=True)


class Service:
    def __init__(self, kind):
        self.kind = kind
        self.unit = 'sa02m-' + kind + '.service'
        self.helper = '/usr/local/sbin/sa02m-' + kind + '-web-trigger.sh'
        self.pending = Path('/var/lib/sa02m-optional-transitions') / (kind + '.pending')
        self.receipt = Path('/run/sa02m-' + kind + '-panel-transition.json')

    def intent(self, value='read'):
        account = pwd.getpwnam('www-data')
        return run(['/usr/bin/python3', '-I', '-B', SELF, 'config', self.kind, value], timeout=90,
                   user=account.pw_uid, group=account.pw_gid, extra_groups=os.getgrouplist(account.pw_name, account.pw_gid),
                   env={'PATH': '/usr/bin:/bin', 'LANG': 'C.UTF-8'}, umask=0o077)

    def state(self):
        deadline = time.monotonic() + 120
        while True:
            text = run(['/usr/bin/systemctl', 'show', '-p', 'LoadState', '-p', 'ActiveState',
                        '-p', 'UnitFileState', self.unit])
            vals = dict(line.split('=', 1) for line in text.splitlines())
            if vals['ActiveState'] not in ('activating', 'deactivating', 'reloading'):
                break
            if time.monotonic() >= deadline:
                raise ValueError('service did not settle')
            time.sleep(1)
        if vals['LoadState'] not in ('loaded', 'masked') or vals['UnitFileState'] not in (
                'enabled', 'disabled', 'masked', 'enabled-runtime', 'masked-runtime'):
            raise ValueError('unsupported unit')
        if vals['ActiveState'] not in ('active', 'inactive', 'failed'):
            raise ValueError('service is changing')
        return vals['UnitFileState'], vals['ActiveState'] == 'active'

    def prepare_runtime(self, policy, action):
        # Persistent systemctl enable/disable does not clear a runtime link.
        if policy == 'masked-runtime' and action == 'enable':
            run(['/usr/bin/systemctl', 'unmask', '--runtime', self.unit])
        if policy == 'enabled-runtime':
            run(['/usr/bin/systemctl', 'disable', '--runtime', '--no-reload', self.unit])

    def change_runtime(self, action):
        run([self.helper, '--apply-service', action], timeout=180)

    def restore_runtime(self, policy, active):
        systemctl = '/usr/bin/systemctl'
        run([systemctl, 'unmask', '--runtime', '--no-reload', self.unit])
        run([systemctl, 'unmask', self.unit])
        run([systemctl, 'start' if active else 'stop', self.unit])
        run([systemctl, 'disable', '--runtime', '--no-reload', self.unit])
        run([systemctl, 'disable', '--no-reload', self.unit])
        if policy != 'disabled':
            verb = 'mask' if policy.startswith('masked') else 'enable'
            args = [systemctl, '--no-reload']
            if policy.endswith('-runtime'):
                args.append('--runtime')
            run([*args, verb, self.unit])
        if self.state() != (policy, active):
            raise ValueError('restore not confirmed')

    def report(self, action, phase):
        publish(self.receipt, {'action': action, 'phase': phase, 'until': int(time.time()) + 480}, 0o644)

    def journal_directory(self, create=False):
        directory = self.pending.parent
        if create:
            directory.mkdir(mode=0o700, exist_ok=True)
        try:
            st = directory.lstat()
        except FileNotFoundError:
            return False
        if not stat.S_ISDIR(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != 0o700:
            raise ValueError('untrusted journal directory')
        return True

    def read_pending(self):
        if not self.journal_directory():
            return None
        try:
            fd = os.open(self.pending, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except FileNotFoundError:
            return None
        with os.fdopen(fd, 'rb') as f:
            st = os.fstat(fd)
            if (not stat.S_ISREG(st.st_mode) or st.st_uid != 0 or stat.S_IMODE(st.st_mode) != 0o600 or
                    st.st_nlink != 1 or not 0 < st.st_size <= 2048):
                raise ValueError('untrusted journal record')
            journal = json.loads(f.read(2049))
            if not isinstance(journal, dict) or set(journal) != {'action', 'active', 'policy', 'previous'}:
                raise ValueError('invalid journal fields')
            return journal

    def arm(self):
        # A signed OTA may bring the template to an already installed bridge.
        # Arm the next-boot recovery before creating the first intent journal.
        run(['/usr/bin/systemctl', 'enable', '--no-reload',
             'sa02m-optional-transition-recover@' + self.kind + '.service'])
        self.journal_directory(create=True)
        sync_directory(self.pending.parent.parent)

    def save(self, previous, policy, active, action):
        publish(self.pending, {'previous': previous, 'policy': policy, 'active': active, 'action': action}, 0o600)

    def finish(self, action, phase):
        self.report(action, phase)
        self.pending.unlink()
        sync_directory(self.pending.parent)


FAILURES = (OSError, ValueError, KeyError, subprocess.SubprocessError)


def log_failure(stage, exc):
    # Include only fixed program names and return codes. Config contents and
    # subprocess output (including malformed INI values) stay out of the journal.
    label = type(exc).__name__
    if isinstance(exc, (subprocess.CalledProcessError, subprocess.TimeoutExpired)):
        label += ' ' + Path(exc.cmd[0]).name
        if isinstance(exc, subprocess.CalledProcessError):
            label += ' rc=' + str(exc.returncode)
    print('optional service ' + stage + ': ' + label, file=sys.stderr, flush=True)


def target_state(action):
    return ('enabled', True) if action == 'enable' else ('disabled', False)


def at_target(state, action):
    policy, active = state
    if action == 'disable':
        return not active and policy in ('disabled', 'masked', 'masked-runtime')
    return state == target_state(action)


def recover(service):
    try:
        journal = service.read_pending()
        if journal is None:
            return True
        action = journal['action']
        previous = journal['previous']
        policy = journal['policy']
        active = journal['active']
        if (action not in ACTIONS or previous not in ACTIONS or type(active) is not bool or
                policy not in ('enabled', 'disabled', 'masked', 'enabled-runtime', 'masked-runtime')):
            raise ValueError('invalid journal')
        # The worker may have been interrupted immediately after successful verification.
        if at_target(service.state(), action) and service.intent() == action:
            service.finish(action, 'done')
        else:
            if service.intent(previous) != previous:
                raise ValueError('configuration not restored')
            if service.state() != (policy, active):
                service.restore_runtime(policy, active)
            service.finish(action, 'failed')
    except FAILURES as exc:
        log_failure('recovery', exc)
        service.report('recovery', 'restore_failed')
        return False
    return True


def transition(service, action):
    if not recover(service):
        return 1
    try:
        service.arm()
        previous = service.intent()
        policy, active = service.state()
        if at_target((policy, active), action) and previous == action:
            service.report(action, 'done')
            return 0
        service.save(previous, policy, active, action)
        service.report(action, 'working')
        if service.intent(action) != action:
            raise ValueError('configuration not committed')
        service.prepare_runtime(policy, action)
        service.change_runtime(action)
        if not at_target(service.state(), action) or service.intent() != action:
            raise ValueError('transition not confirmed')
        service.finish(action, 'done')
        return 0
    except FAILURES as exc:
        log_failure('apply', exc)
        if not service.pending.exists():
            service.report(action, 'failed')
        else:
            recover(service)
        return 1


def main(args):
    if len(args) != 3:
        return 2
    mode, kind, action = args
    if kind not in SERVICES or action not in (*ACTIONS, 'read'):
        return 2
    if mode == 'config':
        config(kind, action)
        return 0
    if mode not in ('apply', 'recover') or os.geteuid() != 0 or (mode == 'apply' and action not in ACTIONS):
        return 2
    service = Service(kind)
    # Same root-owned inode that serializes restart/unlink/reset. CGI also
    # takes this lock while saving ancillary fields, never over a sudo call.
    with open(service.helper, 'rb') as locked:
        fcntl.flock(locked, fcntl.LOCK_EX)
        return int(not recover(service)) if mode == 'recover' else transition(service, action)


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))
