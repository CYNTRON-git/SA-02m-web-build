from pathlib import Path
import contextlib, json, tempfile, sys, os, unittest
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[2]/'opt/sa02m-wifi5'))
import model, linux, service
D=dict(id='0123456789abcdef',iface='wlan0',index=18,issue='',name='MediaTek',phy='phy1',generation='21',driver='mt76x2u')
BASE=dict(adapter=D['id'],enabled=True,ssid='sim',security='wpa2',passphrase='test only',bssid='')
WAN=dict(BASE,mode='local',probe_ip='1.1.1.1',probe_port=443)
LAN=dict(WAN,mode='gateway',lan='eth1',lan_cidr='192.168.77.0/24')
def links(addr='192.168.77.1'):
    return [dict(ifname='eth1',flags=['UP'],addr_info=[dict(scope='global',family='inet',local=addr,prefixlen=24)])]
class Checks(unittest.TestCase):
 def setUp(self):
    self.temp=tempfile.TemporaryDirectory()
    self.addCleanup(self.temp.cleanup)
    self.root=Path(self.temp.name)
    for key in ('RUN','CONF','CONTROL','LEASE','OWNER'):
        self.enterContext(patch.object(linux,key,self.root if key=='RUN' else self.root/key))
    self.sta=linux.Station(D)
    self.sta.profile=LAN
    self.sta.addr='10.22.33.44'
    self.sta.router='10.22.33.1'
    self.sta.claim=True
    self.commands=[]
    self.ips=links()
    self.sel=[D]
    self.enterContext(patch.object(linux,'scan',side_effect=lambda:self.sel))
    self.enterContext(patch.object(linux,'addresses',side_effect=lambda:self.ips))
    self.enterContext(patch.object(linux,'run',side_effect=self.run_cmd))
    self.enterContext(patch.object(Path,'read_text',return_value="1"))
 def run_cmd(self,*args,**kw):
    self.commands.append((args,kw))
    if 'link' in args and 'show' in args:return json.dumps([dict(ifindex=D['index'],ifname=D['iface'])])
    if 'tables' in args:return 'table inet '+linux.table(D)+'\n'
    return ''
 def test_live_lan_route_recheck(self):
    self.sta.share(True)
    self.assertTrue(self.sta.shared)
    self.ips=links('192.168.99.1')
    with self.assertRaises(model.Refusal):
        self.sta.share(True)
 def test_conflicting_defaults(self):
    doc=dict(iface='wlan0',ip='10.1.22.4',mask='255.255.255.0',seconds='600',routers=['10.1.22.1'])
    for dst in ('default','0.0.0.0/0','128.0.0.0/1','0.0.0.0/1','10.1.22.0/25'):
        with self.subTest(dst=dst),self.assertRaises(model.Refusal):
            linux.internet_lease(doc,D['iface'],LAN,[dict(dev='eth0',dst=dst)],self.ips)
    self.assertEqual(linux.internet_lease(doc,D['iface'],LAN,[],self.ips),('10.1.22.4',600,'10.1.22.1'))
 def test_lan_bad_owner(self):
    self.ips=links('192.168.76.1')
    with self.assertRaises(model.Refusal):self.sta.share(True)
    self.assertFalse(self.sta.shared)
 def test_nft_atomic_rollback(self):
    self.sta.share(True)
    self.assertEqual(1,len(self.commands))
    self.sta.share(False)
    self.assertEqual(2,len(self.commands))
    for (args,kw),expected in zip(self.commands,[True,False]):
        data=kw['data']
        self.assertEqual(data.startswith(b'delete table inet sa02m_w5_'),True)
        self.assertNotIn(b'flush',data)
        self.assertEqual(b'masquerade' in data,expected)
 def test_profile_corruption(self):
    obj={k:v for k,v in LAN.items() if k!='enabled'}
    with self.assertRaises(model.Refusal):model.request(dict(action='connect',**obj))
    self.assertEqual(model.request(dict(action='connect',confirm_gateway=True,**obj))[1],LAN)
    for key,value in [('target_ip','192.168.5.1'),('probe_ip','127.0.0.1'),('lan','wlan0'),('lan_cidr','0.0.0.0/0'),('enabled',False),('probe_port',True)]:
        with self.subTest(field=key),self.assertRaises(model.Refusal):
            model.request(dict(obj,action='connect',confirm_gateway=True,**{key:value}))
 def test_rejection_does_not_reactivate_replaced_old_usb(self):
    rows=[D.copy()]
    actions=[]
    class Stub:
        def __init__(s,d):s.d=d
        def connect(s,p):
            actions.append((s.d['generation'],p['ssid']))
            if p['ssid']=='new':
                rows[0]=dict(D,index=19,generation='22')
                raise model.Refusal('identity')
            return s.health()
        def health(s):return dict(ip='10.1.22.4',adapter=s.d['id'])
        def close(s):pass
    ctl=service.Controller(driver=Stub,inspect=lambda:rows,clock=lambda:10,fetch=lambda:WAN,store=lambda v:None,settle=lambda _:None)
    ctl.step()
    ctl.submit(dict({k:v for k,v in WAN.items() if k!='enabled'},action='connect',ssid='new'))
    ctl.step()
    print('after physical swap in candidate:',actions,ctl.info['state'],ctl.info['error'])
    self.assertNotIn(('22','sim'),actions)
 def test_deferred_cleanup_after_claim_failure(self):
    # down failed due to transient link enumeration. No child and no active gateway permitted.
    class F:
        def __init__(s,d):s.attempts=0
        def connect(s,p):return s.health()
        def health(s):return dict(ip='10.1.22.4',adapter=D['id'])
        def close(s):
            s.attempts+=1
            if s.attempts<=1:raise model.Refusal('timeout')
    now=[0]
    ctl=service.Controller(driver=F,inspect=lambda:[D],clock=lambda:now[0],fetch=lambda:WAN,store=lambda v:None,settle=lambda _:None)
    ctl.step()
    ctl.submit({'action':'pause'})
    ctl.step()
    now[0]=20
    ctl.step()
    print('pause transient cleanup',ctl.info['state'],ctl.saved['enabled'],bool(ctl.link))
    self.assertFalse(ctl.link)
 def test_controller_teardown_no_storage(self):
    class F:
        shared=False
        def __init__(s,d):s.on=False
        def connect(s,p):s.on=True;return s.health()
        def health(s):return dict(ip='10.1.22.4',adapter=D['id'])
        def share(s,on):s.shared=on
        def close(s):s.on=False;s.shared=False
    def failed_save(p):
        raise OSError('test read-only')
    ctl=service.Controller(driver=F,inspect=lambda:[D],clock=lambda:1,fetch=lambda:LAN,store=failed_save,settle=lambda _:None)
    ctl.step()
    ctl.submit({'action':'pause'})
    ctl.step()
    print('pause with fsync error:',ctl.info['state'],ctl.info['error'],bool(ctl.link),ctl.link and ctl.link.shared)
    self.assertFalse(ctl.link and ctl.link.shared)
if __name__=='__main__':unittest.main(verbosity=2)
