"""True supervisor and restricted child with a temporary Home API fixture, no real equipment."""
import asyncio
import contextlib
import copy
import os
import pwd
import sys
import threading
import time
from pathlib import Path
if not (__debug__ and os.geteuid()==0 and Path('/.dockerenv').is_file() and Path.cwd()==Path('/lab')):
    raise SystemExit("Restricted to the disposable Docker lab")

BASE=Path('/lab/opt')
for directory in ('sa02m-alice','sa02m-alice/tests','sa02m-devices','sa02m-rules','sa02m-radio','sa02m-export'):
    sys.path.insert(0,str(BASE/directory))
import control
import test_home_api as fixture
from sa02m_alice.home.server import Server
from matter_link import Link
from network import Refusal

def setup():
    from pyroute2 import IPRoute
    with IPRoute() as ip:
        assert [i.get_attr('IFLA_IFNAME') for i in ip.get_links()]==['lo']
        ip.link('add',ifname='br-sa',kind='bridge')
        br,=ip.link_lookup(ifname='br-sa')
        ip.link('set',index=br,ifalias='sa02m-bridge-v1')
        for name in ('eth0','eth1'):
            ip.link('add',ifname=name,kind='dummy')
            n,=ip.link_lookup(ifname=name)
            ip.link('set',index=n,master=br)
            ip.link('set',index=n,state='up')
        ip.link('set',index=br,state='up')
        ip.addr('add',index=br,address='192.0.2.1',prefixlen=24)
    for _ in range(50):
        try:
            control.validate_lan('br-sa')
            break
        except ValueError:
            time.sleep(.10)
    control.validate_lan('br-sa')
    print('PASS kernel br-sa / eth0 + eth1 / automatic link-local only')

async def run():
    control.validate_lan('br-sa')
    test=fixture.HomeTest()
    test.setUp()
    cfg=copy.deepcopy(fixture.DOC)
    test.adapter.consistent_read=contextlib.nullcontext
    test.adapter.catalog=lambda name:cfg[name]
    def publish(topic,payload):
        assert topic==fixture.TOPIC+'/on'
        test.sent.append((topic,payload))
        if test.simulate:
            threading.Timer(.05,lambda:test.api.note_mqtt(fixture.TOPIC,payload)).start()
    test.simulate=True
    test.api.publisher=publish
    control.ENGINE=BASE/'sa02m-matter-bridge'
    control.ENGINE_USER='nobody'
    assert control.ready() and pwd.getpwnam('nobody').pw_uid>0
    for d,mode in [(control.ROOT,0o711),(control.RUNTIME,0o755),(Path('/run/sa02m-home'),0o700)]:
        d.mkdir(mode=mode)
        d.chmod(mode)
    Path('/run/sa02m-pmg24.lock').touch(mode=0o600)
    link=Link(lambda *_:None,lambda:None)
    c=control.Controller()
    with Server('/run/sa02m-home/api.sock',test.api) as srv:
        worker=threading.Thread(target=srv.serve_forever,kwargs={'poll_interval':.01})
        worker.start()
        try:
            await link.open(None)
            assert not await link.call('start_listening')
            catalog=await c.submit({'action':'catalog'})
            assert catalog.get('attestation')=='test'
            assert len(catalog['devices'])==1
            row=catalog['devices'][0]
            assert row['online'] and row['kind']=='light'
            key=row['key']
            report=await c.submit(dict(action='save',keys=[key],lan='br-sa',enabled=True,revision=catalog['revision']))
            await c.tick()
            assert c.state=='online',c.error
            assert c.engine.proc.pid>0
            assert next(l for l in Path(f'/proc/{c.engine.proc.pid}/status').read_text().splitlines() if l.startswith('Uid:')).split()[1]=='65534'
            print('PASS supervisor, Home RPC over AF_UNIX, child uid=65534, bound br-sa')
            assert not c.report()['window'] and not c.report()['commissioned']
            assert not await link.call('discover',timeout=45)
            print('PASS no commissionable device before explicit open')
            # Keep status callable even if the original web client is gone.
            assert not (await c.submit(dict(action='status')))['window']
            qr=await c.submit(dict(action='open',revision=report['revision']))
            assert qr['window'] and qr['code'].isdigit()
            assert 'code' not in await c.submit(dict(action='status'))
            devices=await link.call('discover',timeout=42)
            assert len(devices)==1
            assert all(a.startswith('fe80:') and a.endswith('%br-sa') or a=='192.0.2.1' for a in devices[0]['addresses'])
            commissioned=await link.call('commission_with_code',dict(code=qr['code'],network_only=True,discovery_timeout_s=15),timeout=60)
            await c.tick()
            assert c.report()['commissioned'] and not c.report()['window']
            print('PASS private discovery + official commissioning')
            async def tick():
                while True:
                    await asyncio.sleep(.75)
                    await c.tick()
            ticker=asyncio.create_task(tick())
            async def command(op):
                await link.call('device_command',dict(node_id=commissioned['node_id'],endpoint_id=2,
                                cluster_id=6,command_name=op,payload={}),timeout=10)
            async def read():
                result=await link.call('read',dict(node_id=commissioned['node_id'],
                                    attribute_paths=['2/6/0'],fabric_filtered=True),timeout=9)
                return result['attributes']['2/6/0']
            assert await read() is False
            await command('On')
            assert len(test.sent)==1 and await read() is True
            print('PASS remote Matter On -> dispatcher -> simulated MQTT command -> live confirmation')
            test.simulate=False
            before=time.monotonic()
            try:
                await command('Off')
            except Refusal:
                pass
            else:raise AssertionError('Missing acknowledgement was accepted')
            assert time.monotonic()-before<10
            assert len(test.sent)==2 and await read() is True
            print('PASS missing MQTT confirmation rejected, no replay or false change')
            ticker.cancel()
            await asyncio.gather(ticker,return_exceptions=True)
            await c.stop()
            assert not c.active.exists()
            restarted=control.Controller()
            c=restarted
            await c.tick()
            assert c.report()['commissioned'] and c.report()['endpoints']=={key:2}
            assert await read() is True
            result=await c.submit(dict(action='save',keys=[],lan='br-sa',enabled=False,revision=c.cfg['revision']))
            assert result['state']=='off' and not c.active.exists() and c.storage.is_dir()
            await c.submit(dict(action='reset',revision=c.cfg['revision']))
            assert not c.storage.exists()
            print('PASS restart, fabric continuity, explicit disable and reset')
        finally:
            await c.stop()
            await link.close()
            srv.shutdown()
            worker.join(1)
            test.tearDown()
if __name__=='__main__':
    if sys.argv[1:]==['setup']:setup()
    elif sys.argv[1:]==['run']:asyncio.run(run())
    else:raise SystemExit(2)
