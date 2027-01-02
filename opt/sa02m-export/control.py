"""Local bridge supervisor. The network child never receives the Home socket or root."""
import asyncio
import contextlib
import http.client
import json
import os
from pathlib import Path
import pwd
import re
import secrets
import shutil
import signal
import socket
import struct
import sys
import time
import uuid

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'sa02m-radio'))
import identity
from multipan import guard, validate_lan, unique
sys.path.append(str(Path(__file__).resolve().parent / 'vendor'))

ROOT = Path('/var/lib/sa02m-export')
RUNTIME = Path('/run/sa02m-export')
ENGINE = Path('/opt/sa02m-matter-bridge')
ENGINE_USER = 'sa02m-export'
KEY = re.compile('[0-9a-f]{24}')
LAN = ('eth0','eth1','br-sa')
KINDS = ('light','outlet','dimmer','contact','motion','leak','humidity','temperature','illuminance')
READ_LIMIT = 524288


class Denied(Exception):
    pass


def check(flag, code='invalid'):
    if not flag:
        raise Denied(code)


def dumps(obj):
    return json.dumps(obj, ensure_ascii=False, allow_nan=False, separators=(',',':')).encode()


class HomeConnection(http.client.HTTPConnection):
    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX)
        self.sock.settimeout(self.timeout)
        self.sock.connect('/run/sa02m-home/api.sock')
        _, uid, _ = struct.unpack('3i', self.sock.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
        check(uid == 0,'identity')


def home(body, timeout=6):
    with contextlib.closing(HomeConnection('localhost',timeout=timeout)) as c:
        path = '/internal/home/v1/matter' if 'op' in body else '/internal/home/v1'
        try:
            c.request('POST',path,dumps(body),{'Content-Type':'application/json'})
            response = c.getresponse()
            data = response.read(READ_LIMIT+1)
        except (OSError,http.client.HTTPException):
            # A peer may refuse before the request body arrives. No retry:
            # on a write the outcome is then unknown.
            raise Denied('home') from None
        check(len(data)<=READ_LIMIT and response.status in (200,202),'home')
        result = json.loads(data, object_pairs_hook=unique)
        check(result.get('ok') is True,'home')
        return result


def control_request(method, path):
    return {'method':method,'path':path,'query':{},'body':None}


def command(key, target, revision, call=home):
    # Never resubmit after a timeout or if the outcome is unknown.
    until = time.monotonic()+5.45
    lease = call(control_request('POST','/lease'), 1)['lease']
    cid = str(uuid.uuid4())
    record = call(dict(op='write',key=key,values=target,revision=revision,command_id=cid,
                       lease_id=lease['lease_id']), 3)['receipt']
    while record['status'] in ('accepted','dispatch_started','published') and time.monotonic()<until:
        time.sleep(.16)
        record = call(control_request('GET','/commands/'+cid), .7)['receipt']
    check(record.get('command_id')==cid and record['status']=='observed'
          and record.get('confirmation')=='mqtt_state' and time.monotonic()<until,'unconfirmed')
    after = call({'op':'snapshot'}, max(.15,until-time.monotonic()))
    check(time.monotonic()<until and after.get('revision')==revision,'unconfirmed')
    entry = next((r for r in after['devices'] if r['key']==key), None)
    check(entry and entry['online'] and all(entry['values'].get(k)==v for k,v in target.items()),'unconfirmed')
    return entry['values']


def validate(cfg):
    check(isinstance(cfg,dict) and set(cfg)=={'enabled','keys','lan','revision'})
    keys = cfg['keys']
    check(type(cfg['enabled']) is bool and cfg['lan'] in LAN)
    check(isinstance(keys,list) and len(keys)<=32 and all(type(k) is str and KEY.fullmatch(k) for k in keys))
    check(len(keys)==len(set(keys)) and (keys or not cfg['enabled']))
    check(type(cfg['revision']) is str and re.fullmatch('[0-9a-f]{16}',cfg['revision']))
    return cfg


def save(path, cfg):
    tmp = path.with_suffix('.new')
    with tmp.open('wb') as f:
        os.fchmod(f.fileno(),0o600)
        f.write(dumps(validate(cfg)))
        f.flush()
        os.fsync(f.fileno())
    os.replace(tmp, path)
    fd = os.open(path.parent,os.O_RDONLY|os.O_DIRECTORY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def ready():
    return all((ENGINE/p).is_file() for p in ('bridge.mjs','model.mjs','bin/node','node_modules/@matter/main/package.json'))


def launch_budget(available, current, maximum, anonymous):
    # MemoryMax includes the already running Python owner. Count only this
    # unit's charged anonymous pages, never file cache or another process.
    if 0 < maximum <= 145*1024**2 and 0 < current < maximum:
        available += max(0,min(current,anonymous,16*1024**2))
    return available//1024**2


def room():
    text = Path('/proc/meminfo').read_text()
    available=int(re.search(r'MemAvailable:\s*([0-9]+)',text)[1])*1024
    try:
        path=Path('/proc/self/cgroup').read_text().strip().removeprefix('0::/').strip('/')
        check(bool(re.fullmatch(r'system[.]slice/[A-Za-z0-9@_.-]+[.]service',path)))
        group=Path('/sys/fs/cgroup')/path
        own=Path('/proc/self/status').read_text()
        private=int(re.search(r'RssAnon:\s*([0-9]+)',own)[1])*1024
        stats=dict(line.split() for line in (group/'memory.stat').read_text().splitlines())
        return launch_budget(available,int((group/'memory.current').read_text()),
                             int((group/'memory.max').read_text()),min(private,int(stats['anon'])))
    except (OSError,ValueError,KeyError,TypeError,Denied):
        return available//1024**2


def qr_image(payload):
    # Use the locally installed QR encoder only. Never send a code to a URL.
    try:
        import segno
        check(type(payload) is str and re.fullmatch(r'MT:[A-Z0-9. $%*+:/-]{8,130}', payload),'code')
        return [''.join(map(str,row)) for row in segno.make(payload, error='m',micro=False).matrix]
    except ImportError:
        return []


class Engine:
    def __init__(self, owner):
        self.owner = owner
        self.mode = None
        self.proc = self.reader = self.pending = None
        self.keys = set()
        self.seq = self.last_token = 0
        self.writes = set()
        self.io = asyncio.Lock()

    async def launch(self, lan, storage):
        account = pwd.getpwnam(ENGINE_USER)
        check(account.pw_uid > 0 and account.pw_gid > 0,'permission')
        storage.mkdir(mode=0o700,exist_ok=True)
        check(not storage.is_symlink() and not storage.stat().st_mode & 0o077,'storage')
        os.chown(storage,account.pw_uid,account.pw_gid)
        env = dict(HOME=str(storage),PATH='/usr/bin:/bin',LD_LIBRARY_PATH='/opt/sa02m-lts/lib')
        try:
            with identity.credentials() as (mode, descriptors):
                self.mode = mode
                options = ['--attestation',mode]
                if descriptors:
                    options.extend(['--credential-fd', str(descriptors[0])])
                self.proc = await asyncio.create_subprocess_exec(str(ENGINE/'bin/node'),
                    *identity.NODE_FLAGS,str(ENGINE/'bridge.mjs'), *options,
                    '--storage',str(storage),'--interface',lan,'--port','5540',pass_fds=descriptors,user=account.pw_uid,
                    group=account.pw_gid,extra_groups=[],env=env,cwd=storage,
                    stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
                    limit=16384)
        except (identity.Invalid,OSError,ValueError):
            raise Denied('attestation') from None
        self.reader = asyncio.create_task(self.receive())

    async def send(self, data):
        check(self.proc and self.proc.returncode is None,'offline')
        self.proc.stdin.write(dumps(data)+b'\n')
        await asyncio.wait_for(self.proc.stdin.drain(),2)

    async def request(self, op, **args):
        async with self.io:
            self.seq += 1
            self.pending = asyncio.get_running_loop().create_future()
            try:
                await self.send(dict(id=self.seq, op=op, **args))
                # Endpoint registration on ARM takes substantially longer than
                # updating a reading. Only a structural change gets this allowance.
                keys = {d['key'] for d in args['devices']} if op in ('start','sync') else self.keys
                changed = len(self.keys.symmetric_difference(keys))
                limit = 220 if op=='start' else min(110,12+changed*3) if op=='sync' else 12
                result = await asyncio.wait_for(self.pending,limit)
                if result.get('ok') is not True:
                    raise Denied(result.get('error') if result.get('error') in
                                 ('interface','storage','busy','limit','empty','inactive','attestation') else 'sdk')
                check(result.get('attestation') == self.mode,'attestation')
                self.keys = keys
                return result
            finally:
                self.pending = None

    async def ack(self, msg):
        token = msg['token']
        try:
            values = await self.owner.write(self,msg)
            answer = dict(op='ack',ok=True,token=token,values=values)
        except Exception:
            answer = dict(op='ack',ok=False,token=token)
        with contextlib.suppress(Exception):
            await self.send(answer)

    async def receive(self):
        try:
            while line := await self.proc.stdout.readline():
                msg = json.loads(line,object_pairs_hook=unique)
                if msg.get('op')=='write':
                    check(type(msg.get('token')) is int and set(msg)=={'op','key','values','token'})
                    if msg['token']<=self.last_token:
                        continue
                    self.last_token=msg['token']
                    if self.writes:
                        await self.send(dict(op='ack',ok=False,token=msg['token']))
                    else:
                        task = asyncio.create_task(self.ack(msg))
                        self.writes.add(task)
                        task.add_done_callback(self.writes.discard)
                else:
                    check(msg.get('id')==self.seq and self.pending and not self.pending.done())
                    self.pending.set_result(msg)
        except Exception:
            if self.proc.returncode is None:
                self.proc.terminate()
        finally:
            if self.pending and not self.pending.done():
                self.pending.set_exception(Denied('sdk'))

    async def close(self):
        if self.proc and self.proc.returncode is None:
            self.proc.stdin.close()
            try:
                await asyncio.wait_for(self.proc.wait(),8)
            except TimeoutError:
                self.proc.kill()
                await self.proc.wait()
        if self.reader:
            await asyncio.gather(self.reader,*self.writes,return_exceptions=True)


class Controller:
    def __init__(self, root=ROOT, runtime=RUNTIME):
        self.path=root/'config.json'
        self.active=runtime/'active'
        self.storage=root/'fabric'
        self.cfg=validate(json.loads(self.path.read_bytes(),object_pairs_hook=unique)) if self.path.exists() else dict(
            enabled=False,keys=[],lan='eth0',revision='0'*16)
        self.rows, self.meta = {}, {}
        self.stamp = self.retry = 0
        self.revision = self.error = ''
        self.engine = None
        self.state = 'starting' if self.cfg['enabled'] else 'off'
        self.delay = 4
        self.lock = asyncio.Lock()
        self.views = asyncio.Lock()
        self.reload = asyncio.Event()
        self.changing = False
        self.pending = False
        self.boot = None
        self.begun = None
        self.unseen = None
        self.last_valid = 0
        self.refresh_lock = asyncio.Lock()

    @staticmethod
    def authorization():
        mode = identity.status()
        check(mode in ('test','production'),'attestation')
        return mode

    async def refresh(self):
        async with self.refresh_lock:
            data = await asyncio.to_thread(home,{'op':'snapshot'})
            self.rows = {r['key']:r for r in data['devices']}
            self.revision = data['revision']
            self.stamp = time.monotonic()

    def snapshot(self, *, offline=False):
        records = [self.rows[k] for k in self.cfg['keys'] if k in self.rows]
        if offline:
            return [dict(row,online=False,values={}) for row in records]
        return records

    def report(self, catalog=False):
        items = [dict(key=k,kind=r['kind'],name=r['name'],online=r['online'])
                 for k,r in self.rows.items()] if catalog else None
        elapsed=int(time.monotonic()-self.begun) if self.begun is not None else 0
        # Until a new sync completes, a revoked endpoint is no longer part of this list.
        exposed={k:v for k,v in self.meta.get('endpoints',{}).items() if k in self.cfg['keys']}
        return dict(ok=True, **self.cfg, state=self.state,error=self.error,installed=ready(),
                    attestation=identity.status(),starting_seconds=max(0,elapsed),cancellable=self.boot is not None,
                    commissioned=self.meta.get('commissioned',False),window=self.meta.get('window',False),
                    count=len(exposed),endpoints=exposed,
                    **({'devices':items} if catalog else {}))

    async def write(self, engine, msg):
        key, target = msg['key'],msg['values']
        check(self.engine is not None and self.engine is engine,'denied')
        mode=self.authorization()
        if isinstance(engine.mode,str):
            check(engine.mode==mode,'attestation')
        check(self.state=='online' and self.engine is engine and not self.pending and not self.changing
              and self.cfg['enabled'] and key in self.cfg['keys'] and time.monotonic()-self.stamp<12,'denied')
        row = self.rows.get(key)
        check(row and row['online'] and row['kind'] in ('light','outlet','dimmer'),'offline')
        check(type(target) is dict and ((set(target)=={'power'} and type(target['power']) is bool)
              or (set(target)=={'brightness'} and type(target['brightness']) is int
                  and row['kind']=='dimmer' and 0<=target['brightness']<=100)),'denied')
        self.pending = True
        try:
            return await asyncio.to_thread(command,key,target,self.revision)
        finally:
            self.pending = False
            self.reload.set()

    async def stop(self):
        engine,self.engine = self.engine,None
        self.meta = {}
        self.unseen = self.begun = None
        if engine:
            await engine.close()
        self.active.unlink(missing_ok=True)
        self.state='off'

    async def submit(self, msg):
        check(type(msg) is dict)
        if msg=={'action':'status'}:
            return self.report()
        if msg=={'action':'catalog'}:
            async with self.views:
                if time.monotonic()-self.stamp>4 or not self.stamp:
                    await self.refresh()
            return self.report(True)
        if self.boot is not None and msg.get('action')=='cancel_start':
            check(set(msg)=={'action','revision'} and msg['revision']==self.cfg['revision'],'changed')
            check(self.cfg['enabled'] and self.state=='starting','busy')
            # Persist before cancellation. SIGTERM, reboot or a second request cannot
            # restart an engine whose boot the user explicitly cancelled.
            with guard():
                new = dict(self.cfg,enabled=False,revision=secrets.token_hex(8))
                save(self.path,new)
                self.cfg = new
            self.boot.cancel()
            self.reload.set()
            return self.report()
        check(not self.lock.locked() and not self.pending,'busy')
        async with self.lock:
            check(not self.pending,'busy')
            self.changing=True
            try:
                return await self.change(msg)
            finally:
                self.changing=False

    async def change(self,msg):
        check(msg.get('revision')==self.cfg['revision'],'changed')
        if msg.get('action')=='save':
            check(msg.keys()=={'action','enabled','keys','lan','revision'})
            cfg = validate({k:v for k,v in msg.items() if k!='action'})
            if cfg['enabled']:
                self.authorization()
                check(ready(),'dependencies')
                await self.refresh()
                check(all(k in self.rows for k in cfg['keys']),'changed')
            else:
                check(set(cfg['keys']) <= (self.rows.keys()|set(self.cfg['keys'])),'changed')
            with guard():
                if cfg['enabled']:
                    try:
                        validate_lan(cfg['lan'])
                    except (ValueError,OSError):
                        raise Denied('interface') from None
                    check(self.engine or room()>=160,'memory')
                cfg['revision'] = secrets.token_hex(8)
                save(self.path,cfg)
                old,self.cfg = self.cfg,cfg
            if self.engine and (old['lan']!=cfg['lan'] or not cfg['enabled']):
                await self.stop()
            self.state = 'starting' if cfg['enabled'] else 'off'
            self.retry,self.delay,self.error=0,4,''
            self.reload.set()
            return self.report()
        check(msg.keys()=={'action','revision'})
        if msg['action']=='reset':
            check(not self.cfg['enabled'] and not self.engine,'busy')
            check(not self.storage.is_symlink() and shutil.rmtree.avoids_symlink_attacks,'storage')
            if self.storage.exists():
                shutil.rmtree(self.storage)
            self.cfg = dict(self.cfg,revision=secrets.token_hex(8))
            save(self.path,self.cfg)
            return self.report()
        check(msg['action'] in ('open','close'))
        if msg['action']=='open':
            self.authorization()
        check(self.engine and self.state=='online','offline')
        try:
            return await self.window(msg['action'])
        except BaseException:
            # A timed-out response may leave a commissioner accepting an unseen code.
            if msg['action']=='open' and self.engine:
                try:
                    closed=await self.engine.request('close')
                    check(closed.get('window') is False,'code')
                    self.metadata(closed)
                except Exception:
                    await self.stop()
            raise

    async def window(self,action):
        reply=await self.engine.request(action,**({'seconds':180} if action=='open' else {}))
        if reply.get('window') is not (action=='open'):
            if action=='close':
                await self.stop()
            raise Denied('code')
        self.metadata(reply)
        if action=='open':
            code = reply.get('code')
            check(type(code) is str and re.fullmatch(r'[0-9]{11,21}',code),'code')
            return dict(self.report(),code=code,qr=qr_image(reply.get('qr')))
        return self.report()

    def metadata(self, reply):
        points = reply.get('endpoints',{})
        check(type(points) is dict and len(points)<=32 and
              all(k in self.cfg['keys'] and type(v) is int and 2<=v<=65534 for k,v in points.items()),'sdk')
        check(len(set(points.values()))==len(points) and reply.get('count')==len(points),'sdk')
        self.meta=dict(count=len(points),endpoints=points,window=reply.get('window') is True,
                       commissioned=reply.get('commissioned') is True)

    async def unavailable(self):
        # A slow Home snapshot must not drop an existing fabric. Immediately
        # invalidate all readings and reject commands during a short interruption.
        if not self.engine or not self.last_valid or time.monotonic()-self.last_valid>=90:
            raise Denied('home')
        self.state,self.error='error','home'
        self.stamp=0
        if self.meta.get('window'):
            await self.window('close')
        if self.unseen is None:
            self.unseen=time.monotonic()
            self.metadata(await self.engine.request('sync',devices=self.snapshot(offline=True)))
        self.retry=time.monotonic()+min(15,self.delay)
        self.delay=min(15,self.delay*2)

    async def tick(self):
        if not self.cfg['enabled'] or time.monotonic()<self.retry:
            return
        async with self.lock:
            if not self.cfg['enabled'] or self.pending:
                return
            try:
                mode=self.authorization()
                validate_lan(self.cfg['lan'])
                if self.engine and isinstance(self.engine.mode,str):
                    check(self.engine.mode==mode,'attestation')
                try:
                    await self.refresh()
                except (OSError,Denied,TimeoutError,http.client.HTTPException):
                    await self.unavailable()
                    return
                if not self.engine:
                    check(ready(),'dependencies')
                    check(room()>=160,'memory')
                    self.state,self.error='starting',''
                    self.begun=time.monotonic()
                    with guard():
                        validate_lan(self.cfg['lan'])
                        self.active.touch()
                    self.engine = Engine(self)
                    await self.engine.launch(self.cfg['lan'],self.storage)
                    # Long ARM startup: never present the launch-time values as live.
                    self.boot=asyncio.create_task(self.engine.request('start',devices=self.snapshot(offline=True)))
                    try:
                        result=await self.boot
                        # cancel_start may win while the completed task's wakeup
                        # is still in the event loop. Never sync a revoked boot.
                        if not self.cfg['enabled']:
                            await self.stop()
                            return
                        self.metadata(result)
                    except asyncio.CancelledError:
                        if self.cfg['enabled']:
                            raise
                        await self.stop()
                        return
                    finally:
                        self.boot=None
                        self.begun=None
                    validate_lan(self.cfg['lan'])
                    check(self.authorization()==mode,'attestation')
                    await self.refresh()
                items=self.snapshot()
                if self.state=='starting' and self.begun is None and self.last_valid:
                    self.begun=time.monotonic()
                    self.boot=asyncio.create_task(self.engine.request('sync',devices=items))
                    try:
                        reply=await self.boot
                    except asyncio.CancelledError:
                        if self.cfg['enabled']:
                            raise
                        await self.stop()
                        return
                    finally:
                        self.boot=None
                        self.begun=None
                    if not self.cfg['enabled']:
                        await self.stop()
                        return
                    if time.monotonic()-self.stamp>4:
                        await self.refresh()
                        reply=await self.engine.request('sync',devices=self.snapshot())
                else:
                    reply=await self.engine.request('sync',devices=items)
                self.metadata(reply)
                self.unseen=None
                self.last_valid=time.monotonic()
                self.state,self.error,self.retry,self.delay='online','',0,4
            except Exception as exc:
                await self.stop()
                self.state='error'
                self.error=(str(exc) if isinstance(exc,Denied) else
                            'timeout' if isinstance(exc,TimeoutError) else 'unavailable')
                self.retry=time.monotonic()+self.delay
                self.delay=min(120,self.delay*2)

async def serve():
    check(os.getuid()==0 and os.environ.get('LISTEN_PID')==str(os.getpid()) and
          os.environ.get('LISTEN_FDS')=='1','denied')
    ctrl=Controller()
    # Bound the number of requests that can induce a new Home snapshot.
    slots=asyncio.Semaphore(4)
    stop=asyncio.Event()
    loop=asyncio.get_running_loop()
    def shutdown():
        stop.set()
        ctrl.reload.set()
        if ctrl.boot:
            ctrl.boot.cancel()
    for sig in (signal.SIGTERM,signal.SIGINT):
        loop.add_signal_handler(sig,shutdown)
    idle=time.monotonic()+12
    async def client(reader,writer):
        nonlocal idle
        idle=time.monotonic()+12
        try:
            peer=writer.get_extra_info('socket')
            _,uid,_=struct.unpack('3i',peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            check(uid in (0,pwd.getpwnam('www-data').pw_uid),'denied')
            data=await asyncio.wait_for(reader.readuntil(b'\n'),2)
            async with asyncio.timeout(16), slots:
                reply=await ctrl.submit(json.loads(data,object_pairs_hook=unique))
        except Denied as exc:
            reply=dict(ok=False,error=str(exc))
        except Exception:
            reply=dict(ok=False,error='unavailable')
        try:
            writer.write(dumps(reply)+b'\n')
            await asyncio.wait_for(writer.drain(),2)
        finally:
            writer.close()

    server=await asyncio.start_unix_server(client,sock=socket.socket(fileno=3),limit=4096,backlog=8)
    try:
        async with server:
            while not stop.is_set():
                ctrl.reload.clear()
                try:
                    await ctrl.tick()
                except asyncio.CancelledError:
                    if not stop.is_set():
                        raise
                if stop.is_set():
                    break
                if not ctrl.cfg['enabled'] and time.monotonic()>=idle:
                    break
                try:
                    await asyncio.wait_for(ctrl.reload.wait(),4)
                except TimeoutError:
                    pass
    finally:
        await ctrl.stop()


if __name__=='__main__':
    asyncio.run(serve())
