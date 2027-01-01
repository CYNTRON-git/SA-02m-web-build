from pathlib import Path
from unittest.mock import patch
import os,json,tempfile,unittest,sys
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'opt/sa02m-wifi5'))
import service,model,linux,lease
DEV=dict(iface='wlan0',driver='mt76x2u',generation='41',id='e'*16,phy='phy4',index=55,issue='',name='Test')
APKEY="synthetic only"
REQ=dict(action='connect',adapter=DEV['id'],ssid='Test',security='wpa2',bssid='',passphrase=APKEY)
WAN=dict(REQ,mode='local',probe_ip='1.1.1.1',probe_port=443)
GATE=dict(WAN,mode='gateway',lan='eth1',lan_cidr='192.168.45.0/24',confirm_gateway=True)
MASTER=dict(REQ,mode='master',target_ip='10.92.0.2',target_port=8883)
class Process:
 def __init__(self):self.alive=True
 def poll(self):return None if self.alive else 0
 def wait(self,timeout):assert not self.alive
 def terminate(self):self.alive=False

class Flow(unittest.TestCase):
 def setUp(self):
    tmp=tempfile.TemporaryDirectory()
    self.addCleanup(tmp.cleanup)
    root=Path(tmp.name)
    for key in ('RUN','CONF','LEASE','OWNER','CONTROL'):
      self.enterContext(patch.object(linux,key,root if key=='RUN' else root/key))
    self.commands=[]
    self.processes=[]
    self.network_data=[]
    self.rows=[DEV]
    self.observed=[]
    self.time=0
    self.matches=True
    self.file=root/'config.json'
    self.routes=[]
    self.addr=[]
    self.nt=None
    self.guard=None
    self.denied=False
    self.fail_guard=False
    self.on=False
    self.fail_probe=False
    self.fake_iface='wlan0'
    self.usb_connected=True
    self.freq=5180
    self.skip_lease=False
    test=self
    class Sock:
        def __init__(self,*args):pass
        def __enter__(self):return self
        def __exit__(self,*args):pass
        def settimeout(self,t):assert t<=3
        def setsockopt(self,l,k,v):assert v==b'wlan0\0'
        def bind(self,address):assert address==('10.92.0.33',0)
        def connect(self,address):
            if test.fail_probe:raise TimeoutError('offline')
            test.network_data.append(address)
    self.enterContext(patch.object(linux,'run',side_effect=self.command))
    self.enterContext(patch.object(linux,'scan',side_effect=lambda:self.rows))
    self.enterContext(patch.object(linux,'spawn',side_effect=self.spawn))
    self.enterContext(patch.object(linux.socket,'socket',Sock))
    self.enterContext(patch.object(linux.socket,'SO_BINDTODEVICE',25,create=True))
    self.enterContext(patch.object(linux.time,'monotonic',side_effect=lambda:self.time))
    self.enterContext(patch.object(linux.time,'sleep',side_effect=self.advance))
    self.enterContext(patch.object(Path,'read_text',return_value='1'))
    self.controller=service.Controller(inspect=lambda:self.rows,settle=self.advance,store=lambda v:model.save(v,self.file),
              fetch=lambda:model.load(self.file),clock=lambda:self.time)
 def advance(self,delta):self.time+=delta
 def command(self,*argv,**kw):
    self.commands.append(tuple(argv))
    self.assertNotIn(APKEY,str(argv))
    if argv[0]==linux.IP:
        if 'show' in argv and 'link' in argv:
            return json.dumps([dict(ifindex=55,ifname='wlan0',flags=['UP'] if self.on else [])])
        if 'link' in argv and 'set' in argv:
            self.assertEqual(argv[4],'wlan0')
            self.on=argv[-1]=='up'
            return ''
        if 'addr' in argv and ('list' in argv or 'show' in argv):
            output=[dict(ifname='wlan0',flags=['UP'] if self.on else [],addr_info=self.addr[:])]
            if 'list' in argv:
                output.append(dict(ifname='eth1',flags=['UP'],addr_info=[dict(family='inet',scope='global',local='192.168.45.1',prefixlen=24)]))
            return json.dumps(output)
        if 'route' in argv and 'get' in argv:
            return json.dumps([dict(dev='wlan0',gateway='10.92.0.1')])
        if 'route' in argv and 'list' in argv:return json.dumps(self.routes)
        if 'route' in argv and 'add' in argv:
            self.assertIn('wlan0',argv);self.assertNotIn('eth0',argv)
            self.routes.append(dict(dst=argv[4],dev='wlan0'))
            return ''
        if 'addr' in argv and 'add' in argv:
            self.assertEqual(argv[4],'10.92.0.33/32')
            self.addr.append(dict(family='inet',scope='global',local='10.92.0.33',prefixlen=32))
            return ''
        if 'route' in argv and 'del' in argv:
            self.assertIn('wlan0',argv)
            self.routes=[r for r in self.routes if r['dev']!='wlan0']
            return ''
        if 'addr' in argv and 'del' in argv:self.addr=[];return ''
        raise AssertionError(argv)
    if argv[0]==linux.IW:
        if argv[1]=='phy':return '* 2412.0 MHz [1] (20 dBm)\n* 5180.0 MHz [36] (17 dBm)'
        if argv[-1]=='link':return 'signal: -56 dBm\ntx bitrate: 433.3 MBit/s'
        if argv[-1]=='info':return 'type managed'
        return ''
    if argv[0]==linux.CLI:
        return 'freq='+str(self.freq)+'\nbssid=02:04:05:06:07:08\nwpa_state=COMPLETED\nkey_mgmt=WPA2-PSK\npairwise_cipher=CCMP\n'
    if argv[0]==linux.NFT:
        if argv[1]=='list':
            out=('table inet '+linux.table(DEV)+'\n' if self.nt else '')+('table inet sa02m_w5_lan\n' if self.guard else '')
            if 'table' in argv:
                if argv[-1] not in out:raise model.Refusal('conflict')
            return out
        if argv[1]=='delete':
            self.assertEqual(argv[-1],linux.table(DEV))
            self.nt=None
            return ''
        self.assertEqual(argv[1:],('-f','-'))
        stream=kw['data']
        self.assertNotIn(b'flush',stream)
        if b'table inet sa02m_w5_lan' in stream:
            if self.fail_guard:raise model.Refusal('conflict')
            if b'delete table inet sa02m_w5_lan' in stream:
                assert self.guard
            self.guard=stream if b'chain isolation' in stream else None
        else:
            self.nt=stream
        return ''
    raise AssertionError(argv)
 def spawn(self,*argv):
    self.assertNotIn(APKEY,str(argv))
    if argv[0]==linux.DHCP:
        wan='SA02M_WAN=1' in argv
        self.assertIn('-sf',argv)
        self.assertEqual(argv[argv.index('-sf')+1],linux.HOOK)
        self.assertEqual(argv[-1],'wlan0')
        doc=lease.lease(dict(reason='BOUND',SA02M_WAN='1' if wan else '0',interface=self.fake_iface,new_ip_address='10.92.0.33',new_subnet_mask='255.255.255.0',
                             new_dhcp_lease_time='600',new_routers='10.92.0.1',new_domain_name_servers='10.92.0.10'))
        if not self.skip_lease:linux.LEASE.write_bytes(json.dumps(doc).encode())
    elif argv[0]==linux.WPA:
        self.assertIn(b'freq_list=5180',linux.CONF.read_bytes())
        self.assertNotIn(b'2412',linux.CONF.read_bytes())
    else:raise AssertionError(argv)
    p=Process();self.processes.append(p);return p
 def tx(self,msg):
    self.assertTrue(self.controller.submit(msg)['ok'])
    self.controller.step()
    s=self.controller.submit({'action':'status'})
    self.assertNotIn(APKEY,str(s))
    self.assertFalse(s['busy'])
    return s
 def released(self):
    self.assertIsNone(self.nt)
    self.assertFalse(self.on)
    self.assertFalse(self.addr)
    self.assertFalse(linux.OWNER.exists())
    self.assertFalse(linux.CONF.exists())
    self.assertTrue(all(p.poll() is not None for p in self.processes))
 def test_net_transition_master_local_gateway_pause(self):
    for profile in (MASTER,WAN,GATE,MASTER,GATE,WAN):
        result=self.tx(profile)
        self.assertEqual(result['state'],'online',result['error'])
        self.assertEqual(result['active']['shared'],profile['mode']=='gateway')
        self.assertEqual('masquerade' in str(self.nt),profile['mode']=='gateway')
        self.assertEqual(len(self.routes),1)
        self.assertEqual(self.routes[0]['dst'],'10.92.0.2/32' if profile['mode']=='master' else 'default')
    self.assertEqual(len(self.network_data),12)
    self.tx(dict(action='pause'))
    self.released()
 def test_ethernet_default_survives(self):
    before=[dict(dev='eth0',dst='default',metric=10)]
    self.routes=before.copy()
    for profile in (WAN,GATE):
        result=self.tx(profile)
        self.assertEqual(result['error'],'conflict')
        self.assertEqual(before,self.routes)
        self.released()
    self.assertEqual(self.tx(MASTER)['state'],'online')
    self.tx(dict(action='pause'))
    self.assertEqual(before,self.routes)
    self.released()
 def test_gateway_refused_if_dns_router_conflict(self):
    self.fake_iface='eth0'
    self.assertEqual(self.tx(GATE)['error'],'identity')
    self.released()
 def test_no_24ghz_fallback(self):
    self.freq=2412
    self.assertEqual(self.tx(GATE)['error'],'unsupported')
    self.released()
 def test_timeout_then_reactivate(self):
    self.assertEqual(self.tx(GATE)['state'],'online')
    self.advance(20)
    self.fail_probe=True
    self.controller.step()
    self.assertNotIn(b'masquerade',self.nt)
    self.assertIsNone(self.controller.info['active'])
    self.advance(5)
    self.fail_probe=False
    self.controller.step()
    self.assertIn(b'masquerade',self.nt)
    self.assertTrue(self.controller.info['active']['shared'])
    self.tx(dict(action='pause'))
    self.released()
 def test_dhcp_timeout(self):
    self.skip_lease=True
    self.assertEqual(self.tx(GATE)['error'],'dhcp')
    self.released()
 def test_busy_guard_during_commit(self):
    result=self.tx(GATE)
    self.assertTrue(result['active']['shared'])
    self.fail_guard=True
    result=self.tx(dict(action='pause'))
    self.assertFalse(result['active'])
    self.assertNotIn(b'masquerade',self.nt or b'')
    self.assertFalse(self.on)
    self.fail_guard=False
    self.advance(25)
    self.controller.step()
    self.assertIsNotNone(self.guard)
    self.assertNotIn(b'accept\n',self.guard)
    self.released()
 def test_profile_rollback_when_storage_fails(self):
    self.assertTrue(self.tx(GATE)['active']['shared'])
    def fail(value):raise OSError('simulated I/O fault')
    self.controller.store=fail
    result=self.tx(WAN)
    self.assertTrue(result['active']['shared'],result)
    self.assertTrue(self.nt and b'masquerade' in self.nt)
    self.assertTrue(self.guard and b'oif 55' in self.guard)
    result=self.tx(dict(action='pause'))
    self.assertFalse(result['active'])
    self.assertTrue(self.guard and b'oif 55' not in self.guard)
    self.assertFalse(self.nt)
    self.released()
 def test_prolonged_guard_stress(self):
    total=200
    for n in range(total):
        result=self.tx(GATE)
        self.assertTrue(result['active']['shared'])
        self.assertIn(b'masquerade',self.nt)
        self.assertIn(b'oif 55',self.guard)
        self.fail_probe=True
        self.advance(20)
        self.controller.step()
        self.assertIsNone(self.controller.info['active'])
        self.assertNotIn(b'masquerade',self.nt)
        for _ in range(2):
            self.advance(4)
            self.controller.step()
        self.assertIsNone(self.controller.link)
        self.assertNotIn(b'oif 55',self.guard)
        self.assertFalse(linux.OWNER.exists())
        self.assertFalse(linux.CONF.exists())
        self.assertFalse(self.nt)
        self.assertEqual(len([p for p in self.processes if p.alive]),0)
        self.fail_probe=False
        self.advance(130)
        self.controller.step()
        self.assertTrue(self.controller.info['active']['shared'], self.controller.info)
        self.assertTrue(self.guard)
        result=self.tx(dict(action='pause'))
        self.assertFalse(result['active'])
        self.assertTrue(self.guard)
        self.assertNotIn(b'oif 55',self.guard)
        self.assertFalse(self.nt)
        result=self.tx(dict(action='forget'))
        self.assertIsNone(result['profile'])
        self.assertIsNone(self.guard)
        self.released()
    print('guard_stress',total,'releases',len(self.processes),'tcp',len(self.network_data),'simulated commands',len(self.commands))
if __name__=='__main__':unittest.main(verbosity=2)
