"""Single-flight PMG24 maintenance. A USB discovery never sends data to a radio."""
import asyncio
import fcntl
import hashlib
import os
import stat
import json
from pathlib import Path
import secrets
import time

import pmg24
from network import Refusal, configuration, controller, stable_port
from service import encode, require, unique

LOCK = Path('/run/sa02m-pmg24.lock')
WINDOW = 600
CODES = {'identity', 'backup', 'not_formed', 'busy', 'connection', 'verify',
         'unavailable', 'mismatch', 'not_empty', 'timeout', 'dependencies'}


def physical(row):
    return (row.get('variant') == 'sonoff' and row.get('protocol') == 'zigbee'
            and row.get('name', '').lower() == 'sonoff dongle plus mg24'
            and row.get('persistent') is True and not row.get('multipan'))


def store(path, data):
    # Interrupted attempts must not leave a reusable approval or a partial file.
    # A dedicated random temporary name avoids aliasing profile.tmp/backup.tmp.
    try:
        raw = encode(data)
        require(0 < len(raw) <= 2**21, 'backup')
        staged = path.with_name('.' + path.name + '.' + secrets.token_hex(12))
        fd = os.open(staged, os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW | os.O_WRONLY, 0o600)
        try:
            with os.fdopen(fd, 'wb') as stream:
                stream.write(raw)
                stream.flush()
                os.fsync(stream.fileno())
            require(read_private(staged) == data, 'backup')
            os.replace(staged, path)
            directory = os.open(path.parent, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            staged.unlink(missing_ok=True)
        require(read_private(path) == data, 'backup')
    except (ValueError, TypeError, OSError, RecursionError):
        raise Refusal('backup') from None


async def serial_call(function, *args, **kwargs):
    # Cancelling a coroutine does not stop a subprocess in an executor thread.
    # Keep the physical reservation until that thread has actually finished.
    task = asyncio.create_task(asyncio.to_thread(function, *args, **kwargs))
    try:
        return await asyncio.shield(task)
    except asyncio.CancelledError:
        while not task.done():
            try:
                await asyncio.shield(task)
            except asyncio.CancelledError:
                continue
            except Exception:
                break
        if not task.cancelled():
            task.exception()
        raise


def digest(content):
    return hashlib.sha256(json.dumps(content, sort_keys=True, allow_nan=False,
                                     separators=(',', ':')).encode()).hexdigest()


def snapshot(doc, uid):
    # Keep pre-checksum backups readable. All newly created snapshots are sealed
    # against accidental corruption; access control remains the private directory.
    from zigpy.backups import NetworkBackup
    try:
        require(type(doc) is dict and doc.get('adapter') == uid and
                type(doc.get('ready')) is bool and type(doc.get('saved')) is int and
                0 < doc['saved'] < 2**40 and type(doc.get('data')) is dict, 'backup')
        if 'sha256' in doc:
            require(doc['sha256'] == digest(doc['data']), 'backup')
        stored = NetworkBackup.from_dict(doc['data'])
        require(stored.is_complete() and stored.node_info.nwk == 0 and
                doc['data']['node_info']['logical_type'] == 'coordinator' and
                all(child in stored.network_info.nwk_addresses for child in stored.network_info.children),
                'backup')
        return stored
    except Exception:
        raise Refusal('backup') from None


def counter_safe(saved):
    counter = saved.network_info.network_key.tx_counter
    return isinstance(counter, int) and not isinstance(counter, bool) and 0 <= counter <= 0xffffffff-10000


def valid_version(info):
    if not isinstance(info, dict):
        return False
    try:
        return pmg24._reading(info) == info
    except pmg24.Error:
        return False


def read_private(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NONBLOCK | os.O_NOFOLLOW)
    except FileNotFoundError:
        return None
    except OSError:
        raise Refusal('backup') from None
    with os.fdopen(fd, 'rb') as f:
        st = os.fstat(fd)
        require(stat.S_ISREG(st.st_mode) and st.st_nlink == 1 and st.st_uid==os.getuid()
                and stat.S_IMODE(st.st_mode)==0o600 and 0 < st.st_size <= 2**21, 'backup')
        raw = f.read(st.st_size+1)
        require(len(raw)==st.st_size,'backup')
        try:
            return json.loads(raw, object_pairs_hook=unique)
        except (ValueError, RecursionError):
            raise Refusal('backup') from None


async def zigbee(address, baud, filename, restore=False, empty_ok=False):
    """Use bellows for the same EUI only. Never allow writing a custom IEEE."""
    from zigpy.backups import NetworkBackup
    from zigpy.exceptions import NetworkNotFormed

    port = stable_port(address)
    cls = controller("ember")
    cfg = configuration(None, port, None)
    cfg['database_path'] = None
    cfg['device']['baudrate'] = baud
    app = await cls.new(cfg, start_radio=False)
    try:
        require(stable_port(address) == port, 'identity')
        await app.connect()
        ieee, = await app._ezsp.getEui64()
        try:
            current = await app.backups.create_backup(load_devices=True)
        except NetworkNotFormed as exc:
            require(str(exc) == "Node is not part of a network", 'mismatch')
            current = None
        if restore:
            require(current is None, 'not_empty')
            doc = read_private(filename)
            saved = snapshot(doc, address['id'])
            require(doc['ready'], 'backup')
            require(saved.is_complete() and saved.node_info.ieee == ieee and
                    saved.node_info.nwk == 0 and stable_port(address) == port, 'identity')
            require(counter_safe(saved), 'backup')
            # A lost response can mean the radio already programmed its counters.
            # Consume the permit before writing and retain the backup for diagnosis.
            # Bellows can try an EUI rewrite after resetting the NCP, even when
            # the initial IEEE matched. Never authorize identity migration here.
            async def deny_eui_change(*args, **kwargs):
                raise Refusal('identity')

            async def preserve_eui():
                # Bellows normally clears a custom IEEE during network reset.
                # Retain it on this adapter and reject any changed radio.
                require((await app._ezsp.getEui64())[0] == ieee, 'identity')

            app._ezsp.write_custom_eui64 = deny_eui_change
            app._ezsp.reset_custom_eui64 = preserve_eui
            store(filename, dict(doc, ready=False))
            require(stable_port(address) == port, 'identity')
            await preserve_eui()
            # Keep a pristine reference: bellows can mutate the nested state
            # passed to write_network_info while rebuilding network settings.
            await app.backups.restore_backup(NetworkBackup.from_dict(json.loads(encode(doc['data']))),
                                             counter_increment=10000)
            fresh = await app.backups.create_backup(load_devices=True)
            original, restored = saved.network_info, fresh.network_info
            saved_trust = original.stack_specific.get('ezsp', {}).get('hashed_tclk')
            require(fresh.is_complete() and fresh.is_compatible_with(saved)
                    and original.network_key.seq == restored.network_key.seq
                    and (saved_trust is None or
                         saved_trust == restored.stack_specific.get('ezsp', {}).get('hashed_tclk'))
                    and all(child in restored.children and
                            original.nwk_addresses[child] == restored.nwk_addresses.get(child)
                            for child in original.children if child in original.nwk_addresses)
                    and fresh.network_info.network_key.tx_counter >= saved.network_info.network_key.tx_counter + 10000
                    and all(any(live.partner_ieee == old.partner_ieee and live.key == old.key
                                for live in fresh.network_info.key_table) for old in saved.network_info.key_table),
                    'verify')
            current = fresh
        if current is None:
            require(empty_ok, 'not_formed')
            return False
        require(current.is_complete() and current.node_info.ieee == ieee
                and current.node_info.nwk == 0, 'backup')
        content = current.as_dict()
        clone = NetworkBackup.from_dict(json.loads(json.dumps(content)))
        require(clone.is_complete() and current.is_compatible_with(clone), 'backup')
        require(stable_port(address) == port, 'identity')
        if empty_ok:
            # A backup that can no longer advance its counter must not authorize
            # erasing the coordinator. Manual backup remains useful for diagnosis.
            require(counter_safe(clone), 'backup')
        previous = read_private(filename)
        if previous is not None:
            old = snapshot(previous, address['id'])
            require(old.node_info.ieee == ieee, 'identity')
        record = dict(adapter=address['id'], saved=int(time.time()), data=content,
                      ready=True, sha256=digest(content))
        snapshot(record, address['id'])
        store(filename, record)
        return True
    finally:
        await app.shutdown()


class Maintenance:
    def __init__(self, hub, lock=LOCK):
        self.hub = hub
        self.lock = lock
        self.task = None
        self.resource = ''
        self.stopping = False
        self.job = {}
        self.checked = {}
        self.staged = None
        self.cache = {}

    def files(self, row):
        stem = self.hub.directory / row['id']
        return stem.with_suffix('.pmg'), stem.with_suffix('.backup')

    def info(self, row):
        key = row['id']
        if key not in self.cache:
            try:
                config, backup = self.files(row)
                info, saved = read_private(config), read_private(backup)
                valid = snapshot(saved, key) if saved is not None else None
                self.cache[key] = dict(firmware=info if valid_version(info) else None,
                                       saved=saved['saved'] if saved else None,
                                       restorable=bool(valid and saved['ready'] and counter_safe(valid)))
            except (ValueError, OSError, Refusal, AttributeError, RecursionError):
                self.cache[key] = dict(firmware=None, saved=None, restorable=False, error='backup')
        return self.cache[key]

    def public(self):
        if self.staged and self.staged['until'] <= time.monotonic():
            self.staged = None
        rows = {}
        for row in self.hub.usb:
            if physical(row):
                checked = self.checked.get(row['id'])
                rows[row['id']] = dict(self.info(row),verified=bool(
                    checked and checked[0]==row and time.monotonic()<checked[1]))
        return {'available':pmg24.available(),'job':dict(self.job),'adapters':rows}

    def current(self, row):
        require(row in self.hub.probe(), 'changed')

    def lookup(self, req):
        candidates = [r for r in self.hub.inventory() if physical(r) and r['id'] == req.get('adapter')]
        require(len(candidates) == 1, 'identity')
        row, = candidates
        require(row['generation'] and row['generation'] == req.get('generation'), 'changed')
        require(not row['issue'] and row['port'], 'busy')
        owners = [self.hub, *self.hub.slots.values()]
        members = {a['id'] for a in self.hub.usb if a['resource'] == row['resource']}
        require(not any(o.selected in members or (o.port and o.port['resource'] == row['resource'])
                        for o in owners), 'busy')
        return row

    def request(self, req, payload=None):
        try:
            require(not self.stopping,'busy')
            action = req.get('operation')
            if action == 'catalog' and set(req) == {'action','operation'}:
                images = pmg24.catalog()
                for image in images:
                    # These two snapshots use disjoint filenames except MultiPAN 115200.
                    image['source'] = 'latest' if (image['version'].startswith('9.') or
                        image['role']=='thread' and image['baud']==115200 or
                        image['role']=='multipan' and image['baud']!=115200) else 'main'
                return {'ok':True, 'images':images}
            require(not self.resource, 'busy')
            require(type(action) is str)
            require(pmg24.available(), 'dependencies')
            row = self.lookup(req)
            fields = {'action','operation','adapter','generation'}
            uid = row['id']
            checked = self.checked.get(uid)
            if action != 'probe':
                require(checked and row == checked[0] and time.monotonic() < checked[1], 'probe')
            if action == 'stage':
                self.staged = None
                require(set(req) == fields | {'size'} and type(payload) is bytes
                        and req['size'] == len(payload))
                image = pmg24.identify(payload)
                self.staged = dict(token=secrets.token_hex(16), image=image, data=payload,
                                   row=row, until=time.monotonic()+WINDOW)
                return {'ok':True, 'ticket':self.staged['token'], 'image':image}
            if action == 'flash':
                require(set(req)==fields|{'ticket','sha256','confirm'} and req['confirm'] is True)
                require(self.staged and self.staged['row'] == row and time.monotonic() < self.staged['until']
                        and self.staged['token'] == req['ticket'] and
                        self.staged['image']['sha256'] == req['sha256'], 'changed')
            elif action == 'restore':
                require(set(req) == fields | {'confirm'} and req['confirm'] is True)
                require(self.info(row)['restorable'], 'backup')
            else:
                require(action in ('probe','backup') and set(req) == fields)
            if action in ('backup','restore'):
                require(checked[2]['role'] == 'ember', 'unsupported')
            lock = os.fdopen(os.open(self.lock, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), 'rb')
            try:
                st = os.fstat(lock.fileno())
                if not (stat.S_ISREG(st.st_mode) and st.st_nlink == 1
                        and st.st_uid in (0, os.getuid()) and not st.st_mode & 0o022):
                    raise OSError('untrusted lock')
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                lock.close()
                raise Refusal('busy') from None
            staged, self.staged = self.staged, None
            self.resource = row['resource']
            self.job = dict(id=uid, generation=row['generation'], state=action, error='')
            self.task = asyncio.create_task(self.run(action, row, checked, staged, lock))
            return {'ok':True}
        except (Refusal, pmg24.Error) as exc:
            return {'ok':False,'error':str(exc)}
        except OSError:
            return {'ok':False,'error':'dependencies'}

    async def run(self, action, row, checked, staged, lock):
        profile, backup = self.files(row)
        uid = row['id']
        try:
            self.current(row)
            self.checked.pop(uid, None)
            current = await serial_call(pmg24.probe, row['port'], identity=row)
            require(valid_version(current), 'unrecognized')
            self.current(row)
            if action != 'probe':
                require(current == checked[2], 'changed')
            if action in ('backup','restore') or (action == 'flash' and current['role']=='ember'):
                self.job['state'] = 'restore' if action=='restore' else 'backup'
                async with asyncio.timeout(75):
                    has_network = await zigbee(row, current['baud'], backup, action=='restore', action=='flash')
                require(type(has_network) is bool and (has_network or action == 'flash'), 'backup')
                if has_network:
                    # Recheck after app.shutdown. Never write if the persisted backup
                    # was changed, lost or marked unfit before the UART was freed.
                    doc = read_private(backup)
                    saved = snapshot(doc, uid)
                    require(doc['ready'] and (action != 'flash' or counter_safe(saved)), 'backup')
            if action == 'flash':
                self.current(row)
                self.job['state'] = 'writing'
                # A process restart never replays a write, even after an unplug.
                store(profile, {'interrupted':True})
                current = await serial_call(pmg24.flash, row['port'], staged['data'],
                                            staged['image']['sha256'], before=current, identity=row)
                current = pmg24.verified(current, staged['image'])
            self.current(row)
            store(profile, current)
            self.checked[uid] = (row, time.monotonic()+WINDOW, current)
            self.job.update(state='done', result=action)
        except (Refusal,pmg24.Error) as exc:
            self.job.update(state='error',error=str(exc) if str(exc) in CODES|pmg24.ERRORS else 'failed')
        except asyncio.CancelledError:
            self.job.update(state='error', error='changed')
            raise
        except TimeoutError:
            self.job.update(state='error',error='timeout')
        except Exception:
            self.job.update(state='error',error='failed')
        finally:
            self.cache.pop(uid, None)
            self.resource = ''
            lock.close()
