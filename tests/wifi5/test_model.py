"""Wireless client data contracts, including the actual iw 6.7 output on armhf."""
from pathlib import Path
import os
import stat
import sys
import tempfile
import unittest
sys.path.insert(0,str(Path(__file__).resolve().parents[2]/'opt/sa02m-wifi5'))
import model
import linux
from model import Refusal
import lease

P = dict(adapter="1"*16,ssid="Лаборатория",passphrase="fixture only",security="wpa2",
         bssid="",target_ip="10.45.1.2",target_port=8883,enabled=True)


class Contract(unittest.TestCase):
    def test_accept_5g_only(self):
        self.assertEqual(model.channels("""
            * 2412 MHz [1] (20.0 dBm)
            * 5180.0 MHz [36] (20.0 dBm)
            * 5180.0 MHz [36] (20.0 dBm)
            * 5200 MHz [40] (17.0 dBm)
            * 5240.5 MHz [48] (20.0 dBm)
            * 5260 MHz [52] (disabled)
            * 5955 MHz [1] (23.0 dBm)
            """),[5180,5200])
        auth="\tRSN:\t * Version: 1\n\t\t * Pairwise ciphers: CCMP\n\t\t * Authentication suites: PSK SAE\n"
        def ap(index,freq,signal,name):
            return ("BSS 02:00:00:11:22:0%d(on wlan0)\n\tfreq: %s\n\tsignal: %s dBm\n\tSSID: %s\n"
                    % (index,freq,signal,name))
        raw=ap(1,"5180.0","-60.00",r"\xd0\xa1\xd0\x90")+auth+ap(2,2412,-10,'Home')+auth+ap(3,5200,-35,"Office")
        data=model.networks(raw,[5180,5200])
        self.assertEqual([(r['ssid'],r['security']) for r in data],[('Office','unsupported'),('СА','sae')])

    def test_ownership(self):
        with tempfile.TemporaryDirectory() as folder:
            p=Path(folder)/'config'
            model.save(P,p)
            self.assertEqual(model.load(p),P)
            self.assertEqual(stat.S_IMODE(p.stat().st_mode),0o600)
            p.chmod(0o644)
            with self.assertRaises(Refusal):model.load(p)
            p.chmod(0o600)
            alias=p.with_suffix('.link')
            os.link(p,alias)
            with self.assertRaises(Refusal):model.load(p)
            alias.unlink()
            alias.symlink_to(p)
            with self.assertRaises(OSError):model.load(alias)
            model.save(None,p)
            self.assertIsNone(model.load(p))

    def test_forbidden(self):
        for args in (dict(ssid=''),dict(ssid='a\nb'),dict(ssid='й'*17),dict(target_ip='127.0.0.1'),
                     dict(target_ip='8.8.8.8'),dict(target_ip='169.254.1.1'),dict(target_ip='::1'),
                     dict(passphrase='1234567'),dict(passphrase='text\nextra'),dict(target_port=True),
                     dict(bssid='ff:ff:ff:ff:ff:ff'),dict(security='open'),dict(extra=1)):
            with self.subTest(args=list(args)),self.assertRaises(Refusal):
                model.profile(dict(P,**args))
        with self.assertRaises(Refusal):model.decode(b'{"action":"forget","action":"scan"}')
        with self.assertRaises(Refusal):model.request(dict(action='scan',adapter=P['adapter'],iface='eth0'))

    def test_usb_only(self):
        with tempfile.TemporaryDirectory() as d:
            root=Path(d)
            usb=root/'usb'
            net=root/'net'
            phy=root/'phy'
            port=usb/'1-2'
            port.mkdir(parents=True)
            for key,val in dict(idVendor='0e8d',idProduct='7612',devnum='5',serial='Stick1').items():
                (port/key).write_text(val)
            self.assertEqual(model.scan(usb,net,phy)[0]['issue'],'driver')
            dev=port/'1-2:1.0'
            dev.mkdir()
            (root/'mt76x2u').mkdir()
            (dev/'driver').symlink_to(root/'mt76x2u')
            (phy/'phy9').mkdir(parents=True)
            (phy/'phy9/device').symlink_to(dev)
            nic=net/'wlx000000000001'
            nic.mkdir(parents=True)
            (nic/'device').symlink_to(dev)
            (nic/'phy80211').symlink_to(phy/'phy9')
            (nic/'ifindex').write_text('22')
            self.assertEqual(model.scan(usb,net,phy)[0]['index'],22)
            nic.rename(net/'eth0')
            self.assertEqual(model.scan(usb,net,phy)[0]['issue'],'driver')
            (port/'idProduct').write_text('0000')
            self.assertEqual(model.scan(usb,net,phy),[])

    def test_dhcp_profile_rejects_foreign_routes_and_resolver(self):
        record=lease.lease(dict(reason='BOUND',interface='wlan4',new_ip_address='10.45.1.20',
                       new_subnet_mask='255.255.255.0',new_dhcp_lease_time='300',
                       new_routers='10.45.1.254',new_domain_name_servers='10.45.1.254'))
        self.assertEqual(set(record),{'ip','mask','iface','seconds'})
        assign=lambda routes:linux.assignment(record,'wlan4',P['target_ip'],routes,[])
        self.assertEqual(assign([{'dst':'default','dev':'eth0'}]),('10.45.1.20',300))
        for dst in ['10.45.1.0/24','10.0.0.0/8','10.45.1.2']:
            with self.assertRaisesRegex(Refusal,'conflict'):assign([dict(dst=dst,dev='eth0')])
        for change in (dict(iface='eth0'),dict(ip='10.45.1.2'),dict(mask='255.0.255.0'),
                       dict(ip='10.45.1.255'),dict(seconds=10),dict(ip='10.45.2.1')):
            with self.assertRaises(Refusal):
                linux.assignment(dict(record,**change),'wlan4',P['target_ip'],[],[])
        self.assertEqual(lease.lease({'reason':'EXPIRE'}),{})

    def test_cgnat_public_and_private_wan(self):
        for prefix in ('100.64.12','10.45.2','203.0.113'):
            doc=dict(iface='wlan5',ip=prefix+'.20',mask='255.255.255.0',seconds='300',routers=[prefix+'.1'])
            self.assertEqual(linux.internet_lease(doc,'wlan5',{'mode':'local'},[],[]),
                             (prefix+'.20',300,prefix+'.1'))
            for router in ('127.0.0.1','0.0.0.0','224.1.1.1','169.254.0.1','::1'):
                with self.assertRaises(Refusal):
                    linux.internet_lease(dict(doc,routers=[router]),'wlan5',{'mode':'local'},[],[])

    def test_configuration_and_filters(self):
        p=linux.config(P,[5180,5200])
        self.assertIn('ssid='+P['ssid'].encode().hex(),p)
        self.assertIn('key_mgmt=WPA-PSK',p)
        self.assertIn('freq_list=5180 5200',p)
        self.assertNotIn('2412',p)
        self.assertIn('ieee80211w=2',linux.config(dict(P,security='sae'),[5180]))
        with self.assertRaises(Refusal):linux.config(P,[2412])
        for name in ('lo','eth0','wlan;bad','wlan0\n'):
            with self.assertRaises(Refusal):
                linux.fence(dict(iface=name,id=P['adapter']),None,1)
        rules=linux.fence(dict(iface='wlan4',id=P['adapter']),P['target_ip'],8883)
        self.assertIn(b'ip daddr 10.45.1.2 tcp dport 8883 accept',rules)
        self.assertIn(b'ct state established accept',rules)
        self.assertNotIn(b'flush',rules)
        self.assertNotIn(b'masquerade',rules)
