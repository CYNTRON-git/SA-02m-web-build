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

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'sa02m-radio'))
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
        c.request('POST',path,dumps(body),{'Content-Type':'application/json'})
        response = c.getresponse()
        data = response.read(READ_LIMIT+1)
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


def room():
    text = Path('/proc/meminfo').read_text()
    return int(re.search(r'MemAvailable:\s*([0-9]+)',text)[1])//1024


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
        self.proc = self.reader = self.pending = None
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
        self.proc = await asyncio.create_subprocess_exec(str(ENGINE/'bin/node'),
            '--max-old-space-size=70','--max-semi-space-size=2',str(ENGINE/'bridge.mjs'),
            '--storage',str(storage),'--interface',lan,'--port','5540',user=account.pw_uid,
            group=account.pw_gid,extra_groups=[],env=env,cwd=storage,
            stdin=asyncio.subprocess.PIPE,stdout=asyncio.subprocess.PIPE,stderr=asyncio.subprocess.DEVNULL,
            limit=16384)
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
                result = await asyncio.wait_for(self.pending, 150 if op=='start' else 12)
                if result.get('ok') is not True:
                    raise Denied(result.get('error') if result.get('error') in
                                 ('interface','storage','busy','limit','empty','inactive') else 'sdk')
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

    async def refresh(self):
        data = await asyncio.to_thread(home,{'op':'snapshot'})
        self.rows = {r['key']:r for r in data['devices']}
        self.revision = data['revision']
        self.stamp = time.monotonic()

    def snapshot(self):
        return [self.rows[k] for k in self.cfg['keys'] if k in self.rows]

    def report(self, catalog=False):
        items = [dict(key=k,kind=r['kind'],name=r['name'],online=r['online'])
                 for k,r in self.rows.items()] if catalog else None
        return dict(ok=True, **self.cfg, state=self.state,error=self.error,installed=ready(),
                    commissioned=self.meta.get('commissioned',False),window=self.meta.get('window',False),
                    count=self.meta.get('count',0),endpoints=self.meta.get('endpoints',{}),
                    **({'devices':items} if catalog else {}))

    async def write(self, engine, msg):
        key, target = msg['key'],msg['values']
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

    async def tick(self):
        if not self.cfg['enabled'] or time.monotonic()<self.retry:
            return
        async with self.lock:
            if not self.cfg['enabled'] or self.pending:
                return
            try:
                validate_lan(self.cfg['lan'])
                await self.refresh()
                if not self.engine:
                    check(ready(),'dependencies')
                    check(room()>=160,'memory')
                    self.state='starting'
                    self.active.touch()
                    self.engine = Engine(self)
                    await self.engine.launch(self.cfg['lan'],self.storage)
                    op='start'
                else:
                    op='sync'
                reply=await self.engine.request(op, devices=self.snapshot())
                self.metadata(reply)
                self.state,self.error,self.retry,self.delay='online','',0,4
            except Exception as exc:
                await self.stop()
                self.state='error'
                self.error=str(exc) if isinstance(exc,Denied) else 'unavailable'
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
    for sig in (signal.SIGTERM,signal.SIGINT):
        loop.add_signal_handler(sig,stop.set)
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
                await ctrl.tick()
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
