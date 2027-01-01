"""Single-owner 5 GHz STA. Keep the wired management plane and DNS independent."""
import contextlib
import ipaddress
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time

from model import selected_lans, lan_network, public_ip, RUN, IFACE, MAC, Refusal, check, channels, ip, profile, scan, networks

IP='/usr/sbin/ip'
IW='/usr/sbin/iw'
NFT='/usr/sbin/nft'
WPA='/usr/sbin/wpa_supplicant'
CLI='/usr/sbin/wpa_cli'
DHCP='/usr/sbin/dhclient'
HOOK='/opt/sa02m-wifi5/lease.py'
CONF=RUN/'station.conf'
CONTROL=RUN/'ctrl'
LEASE=RUN/'dhcp.json'
OWNER=RUN/'owned.json'
ENV=dict(PATH='/usr/sbin:/usr/bin:/sbin:/bin',LANG='C',LC_ALL='C')


def run(*args, data=None, timeout=5, code='failed'):
    try:
        p=subprocess.run(args, input=data, capture_output=True, timeout=timeout, env=ENV)
    except subprocess.TimeoutExpired:
        raise Refusal('timeout') from None
    except OSError:
        raise Refusal('dependencies') from None
    check(p.returncode==0,code)
    return p.stdout.decode('utf8',errors='replace')


def spawn(*args):
    # Keep children inside the systemd cgroup. Never pass credentials via argv.
    return subprocess.Popen(args, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                            stderr=subprocess.DEVNULL, env=ENV)


def private_write(path, text):
    temp=path.with_suffix('.new')
    with os.fdopen(os.open(temp, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_TRUNC,0o600),'w') as f:
        f.write(text)
    temp.replace(path)


def config(p, freqs):
    p=profile(p)
    check(freqs and all(type(x) is int and 5000<=x<5900 for x in freqs),'unsupported')
    # One quoted, single-line PSK. wpa_supplicant treats text between
    # first and final quote literally. SSID is always raw hex.
    mode='SAE' if p['security']=='sae' else 'WPA-PSK'
    lines=['ctrl_interface='+str(CONTROL),'update_config=0','p2p_disabled=1','sae_pwe=2',
           'network={','ssid='+p['ssid'].encode().hex(),'scan_ssid=1',
           'freq_list='+' '.join(map(str,freqs)),'scan_freq='+' '.join(map(str,freqs)),
           'proto=RSN','key_mgmt='+mode,'pairwise=CCMP','group=CCMP',
           'ieee80211w='+('2' if mode=='SAE' else '1'),'psk="'+p['passphrase']+'"']
    if p['bssid']:
        lines.append('bssid='+p['bssid'])
    return '\n'.join(lines+['}',''])


def table(d):
    check(IFACE.fullmatch(d['iface']) and re.fullmatch('[a-f0-9]{16}',d['id']),'identity')
    return 'sa02m_w5_'+d['id']


def fence(d, target, port):
    name=table(d)
    iface=d['iface']
    check(type(port) is int and 1<=port<=65535)
    # One private nft table. A scan has neither a DHCP nor a TCP exception.
    permit_in=permit_out=''
    if target:
        host=ip(target)
        permit_in=f'udp sport 67 udp dport 68 accept\nip saddr {host} tcp sport {port} ct state established accept\n'
        permit_out=f'udp sport 68 udp dport 67 accept\nip daddr {host} tcp dport {port} accept\n'
    return (f'table inet {name} {{\n'
            f'chain incoming {{ type filter hook input priority -25; policy accept; iifname "{iface}" jump rx; }}\n'
            f'chain outgoing {{ type filter hook output priority -25; policy accept; oifname "{iface}" jump tx; }}\n'
            f'chain transit {{ type filter hook forward priority -25; policy accept; iifname "{iface}" drop; oifname "{iface}" drop; }}\n'
            f'chain rx {{\n{permit_in}drop\n}}\nchain tx {{\n{permit_out}drop\n}}\n}}\n').encode()


def internet_fence(d,lan='',cidr='',*,selected=None):
    """Own table only. Policy for unrelated interfaces is deliberately unchanged."""
    name=table(d)
    wifi=d['iface']
    check(bool(lan)==bool(cidr))
    check(selected is None or not lan)
    rows=selected if selected is not None else ([dict(iface=lan,cidr=cidr)] if lan else [])
    check(type(rows) is list)
    forward=('iifname "eth0" oifname "eth1" drop\n'
             'iifname "eth1" oifname "eth0" drop\n')
    nat=''
    if rows:
        if any(isinstance(row,dict) and row.get('iface')=='br-sa' for row in rows):
            forward+='iifname "br-sa" oifname "br-sa" accept\n'
        nat='chain outbound_nat { type nat hook postrouting priority srcnat; policy accept;\n'
        reserved='{ 0.0.0.0/8, 10.0.0.0/8, 100.64.0.0/10, 127.0.0.0/8, 169.254.0.0/16, 172.16.0.0/12, 192.168.0.0/16, 224.0.0.0/4, 240.0.0.0/4 }'
        for row in selected_lans(dict(mode='gateway',lans=rows)):
            lan,network=row['iface'],row['cidr']
            forward+=(f'iifname "{lan}" oifname "{wifi}" ip daddr {reserved} drop\n'
                      f'iifname "{lan}" oifname "{wifi}" ip saddr {network} ct state new,established,related accept\n'
                      f'iifname "{wifi}" oifname "{lan}" ip daddr {network} ct state established,related accept\n'
                      f'iifname "{lan}" drop\noifname "{lan}" drop\n')
            nat+=f'iifname "{lan}" oifname "{wifi}" ip saddr {network} counter masquerade\n'
        nat+='}\n'
    return (f'table inet {name} {{\n'
            f'chain incoming {{ type filter hook input priority -25; policy accept;\n'
            f'iifname "{wifi}" udp sport 67 udp dport 68 accept\n'
            f'iifname "{wifi}" meta nfproto ipv4 ct state established,related accept\n'
            f'iifname "{wifi}" drop\n}}\n'
            f'chain outgoing {{ type filter hook output priority -25; policy accept; '
            f'oifname "{wifi}" meta nfproto ipv6 drop; }}\n'
            f'chain transit {{ type filter hook forward priority -25; policy accept;\n'
            f'{forward}iifname "{wifi}" drop\noifname "{wifi}" drop\n}}\n'
            f'{nat}}}\n').encode()


def lease_ip(value):
    check(type(value) is str,'dhcp')
    try:
        addr=ipaddress.IPv4Address(value)
    except ValueError:
        raise Refusal('dhcp') from None
    check(not (addr.is_multicast or addr.is_link_local or addr.is_reserved or
               addr.is_loopback or addr.is_unspecified or int(addr)<1<<24),'dhcp')
    return addr


def assignment(doc, iface, target, routes, addresses, wan=False):
    check(doc.get('iface')==iface,'identity')
    try:
        local=(lease_ip if wan else ip)(doc['ip'])
        subnet=ipaddress.IPv4Network((str(local),doc['mask']),strict=False)
        seconds=int(doc['seconds'])
    except (KeyError, ValueError, TypeError, Refusal, AttributeError):
        raise Refusal('dhcp') from None
    dest=(lease_ip if wan else ip)(target)
    check(60<=seconds<=2**32-1 and 8<=subnet.prefixlen<=30,'dhcp')
    reserved=(subnet.network_address, subnet.broadcast_address)
    check(dest in subnet and local not in reserved and dest not in reserved and dest!=local,'conflict')
    for channel in addresses:
        if channel['ifname']==iface:
            continue
        for entry in channel.get('addr_info',[]):
            if entry.get('family')=='inet':
                existing=ipaddress.IPv4Interface((entry['local'],entry['prefixlen'])).network
                check(not subnet.overlaps(existing),'conflict')
    for route in routes:
        if route.get('dev')!=iface and route.get('dst','default')!='default':
            check(not subnet.overlaps(ipaddress.IPv4Network(route['dst'],strict=False)),'conflict')
    return str(local),seconds


WAN_METRIC=600


def addresses():
    return json.loads(run(IP,'-j','-4','addr','list'))


def ports(addrs):
    result=[]
    for dev in addrs:
        iface=dev.get('ifname')
        if iface not in ('eth0','eth1','br-sa') or dev.get('master') or 'UP' not in dev.get('flags',[]):
            continue
        ipv4=[r for r in dev['addr_info'] if r.get('family')=='inet' and r.get('scope')=='global']
        if len(ipv4)!=1:
            continue
        item=ipv4[0]
        local=ipaddress.IPv4Interface((item['local'],item['prefixlen']))
        cidr=str(local.network)
        try:
            lan_network(iface,cidr)
        except Refusal:
            continue
        result.append(dict(iface=iface,ip=str(local.ip),cidr=cidr))
    return result


def lans():
    try:
        from etherlink import current_lans
        return current_lans(ports(addresses()))
    except (Refusal,ValueError,KeyError,OSError):
        return []


def gateway_check(p,iface,addrs):
    current=ports(addrs)
    check((Path('/proc/sys/net/ipv4/conf')/iface/'forwarding').read_text().strip()=='1',
          'dependencies')
    allowed=[]
    for selected in selected_lans(p):
        lan=selected['iface']
        if not any(row['iface']==lan and row['cidr']==selected['cidr'] for row in current):
            continue
        try:
            if (Path('/proc/sys/net/ipv4/conf')/lan/'forwarding').read_text().strip()=='1':
                allowed.append(selected)
        except OSError:
            continue
    check(allowed,'conflict')
    return allowed


def internet_lease(doc,iface,p,routes,addrs):
    # Local router and client addresses must be unicast on the same subnet.
    check(type(doc.get('routers')) is list and len(doc['routers'])==1,'dhcp')
    router=str(lease_ip(doc['routers'][0]))
    local,seconds=assignment(doc,iface,router,routes,addrs,wan=True)
    # This A40i profile has no IPv4 policy tables. Do not displace a
    # management default, a VPN split default or another uplink.
    for route in routes:
        if route.get('dev')!=iface and route.get('dst') in ('default','0.0.0.0/0','0.0.0.0/1','128.0.0.0/1'):
            check(False,'conflict')
    if p['mode']=='gateway':
        gateway_check(p,iface,addrs)
    return local,seconds,router


def lan_guard(profile, device=None):
    """Fail closed for a commissioned LAN, even if another uplink takes over.

    A guard is kept through USB removal and pause. Only a deliberate forget
    or successful switch of profile releases this dedicated Ethernet segment.
    """
    lock=RUN/'lan-owner.json'
    segments=selected_lans(profile or {})
    if not segments and not lock.exists():
        return
    key='sa02m_w5_lan'
    exists='table inet '+key in run(NFT,'list','tables').splitlines()
    if exists:
        check(lock.is_file(),'conflict')
    rules=f'delete table inet {key}\n' if exists else ''
    if segments:
        ports=[item['iface'] for item in segments]
        rules+=f'table inet {key} {{\nchain isolation {{ type filter hook forward priority -35; policy accept;\n'
        for lan in ports:
            if lan=='br-sa':
                rules+='iifname "br-sa" oifname "br-sa" accept\n'
            if device is not None:
                check(IFACE.fullmatch(device['iface']) and type(device['index']) is int and device['index']>0,'identity')
                rules+=(f'iifname "{lan}" oif {device["index"]} oifname "{device["iface"]}" accept\n'
                        f'oifname "{lan}" iif {device["index"]} iifname "{device["iface"]}" accept\n')
            rules+=f'iifname "{lan}" drop\noifname "{lan}" drop\n'
        rules+='}\n}\n'
        private_write(lock,json.dumps(dict(lans=ports)))
    if rules:
        run(NFT,'-f','-',data=rules.encode(),code='conflict')
    if not segments:
        lock.unlink(missing_ok=True)


def is_current(device):
    return device in scan()


def clear_owned():
    if not OWNER.exists():
        return
    owned=json.loads(OWNER.read_bytes())
    d=owned['device']
    name=table(d)
    local=owned.get('ip')
    # Duplicate serial numbers can make a live endpoint ambiguous. A missing
    # match in scan() is not proof that the kernel has removed the interface.
    interfaces=json.loads(run(IP,'-j','link','show'))
    if any(item['ifindex']==d['index'] for item in interfaces):
        matches=[item for item in scan() if all(item[key]==d[key] for key in
                 ('iface','index','id','phy','generation','driver'))]
        check(len(matches)==1,'identity')
        run(IP,'link','set','dev',d['iface'],'down')
        if local:
            if owned.get('router'):
                with contextlib.suppress(Refusal):
                    run(IP,'-4','route','del','default','via',str(lease_ip(owned['router'])),
                        'dev',d['iface'],'metric',str(WAN_METRIC))
            if owned.get('target_ip'):
                with contextlib.suppress(Refusal):
                    run(IP,'-4','route','del',str(ip(owned['target_ip']))+'/32',
                        'dev',d['iface'],'scope','link','src',str(lease_ip(local)))
            with contextlib.suppress(Refusal):
                run(IP,'-4','addr','del',str(lease_ip(local))+'/32','dev',d['iface'])
    # Delete only the recorded table after the interface has been released.
    if 'table inet '+name in run(NFT,'list','tables').splitlines():
        run(NFT,'delete','table','inet',name)
    OWNER.unlink(missing_ok=True)
    for f in (CONF,LEASE,RUN/'lease.db',RUN/'client.pid',CONTROL/d['iface']):
        f.unlink(missing_ok=True)


class Station:
    def __init__(self, device):
        self.d=device
        self.iface=device['iface']
        self.children=[]
        self.profile=None
        self.addr=None
        self.lease_stamp=None
        self.expires=0
        self.router=None
        self.shared=False
        self.shared_lans=[]
        self.claim=False

    def share(self,enable):
        self.valid()
        p=self.profile
        check(p.get('mode')=='gateway')
        chosen=gateway_check(p,self.iface,addresses()) if enable else []
        if self.shared_lans==chosen:
            return
        spec=internet_fence(self.d,selected=chosen)
        # Delete and create in one atomic netlink batch. Never flush unrelated tables.
        run(NFT,'-f','-',data=('delete table inet '+table(self.d)+'\n').encode()+spec,code='conflict')
        self.shared_lans=chosen
        self.shared=enable

    def reconfigure(self,p):
        # Same uplink, existing sockets, new per-LAN admission only.
        self.valid()
        check(self.router and self.profile.get('mode') in ('local','gateway'),'unsupported')
        chosen=selected_lans(p)
        if chosen:
            check(gateway_check(p,self.iface,addresses())==chosen,'conflict')
        rules=internet_fence(self.d,selected=chosen)
        run(NFT,'-f','-',data=('delete table inet '+table(self.d)+'\n').encode()+rules,code='conflict')
        self.profile=p
        self.shared_lans=chosen
        self.shared=bool(chosen)

    def valid(self):
        check(is_current(self.d),'identity')

    def own(self, target=None):
        d=self.d
        check(not d['issue'],d['issue'])
        self.valid()
        iface=self.iface
        links=json.loads(run(IP,'-j','link','show','dev',iface))
        check(len(links)==1 and links[0]['ifindex']==d['index'] and 'UP' not in links[0]['flags'],'busy')
        check(not json.loads(run(IP,'-j','addr','show','dev',iface))[0]['addr_info'],'busy')
        check(not Path('/run/wpa_supplicant',iface).exists(),'busy')
        check(not Path('/run/NetworkManager/NetworkManager.pid').exists(),'busy')
        check(not Path('/etc/network/interfaces.d',iface+'.conf').exists(),'busy')
        check('type managed' in run(IW,'dev',iface,'info'),'unsupported')
        self.freqs=channels(run(IW,'phy',d['phy'],'info'))
        check(self.freqs,'unsupported')
        check(not OWNER.exists(),'busy')
        check('table inet '+table(d) not in run(NFT,'list','tables').splitlines(),'busy')
        private_write(OWNER,json.dumps(dict(device=d)))
        self.claim=True
        if target and target.get('mode','master')!='master':
            spec=internet_fence(d)
        else:
            spec=fence(d,target['target_ip'] if target else None,target['target_port'] if target else 1)
        run(NFT,'-f','-',data=spec,code='dependencies')
        self.valid()
        run(IP,'link','set','dev',iface,'up',code='driver')
        with contextlib.suppress(Refusal):
            run(IW,'dev',iface,'set','power_save','off')

    def discover(self):
        self.own()
        text=run(IW,'dev',self.iface,'scan','freq',*map(str,self.freqs),'flush','passive',timeout=20,code='driver')
        self.valid()
        return networks(text,self.freqs)

    def link(self):
        self.valid()
        check(self.children and self.children[0].poll() is None,'authentication')
        status=run(CLI,'-p',str(CONTROL),'-i',self.iface,'status',code='authentication')
        data=dict(line.split('=',1) for line in status.splitlines() if '=' in line)
        check(data.get('wpa_state')=='COMPLETED','authentication')
        check(data.get('freq','').isdigit() and int(data['freq']) in self.freqs,'unsupported')
        mac=data.get('bssid','').lower()
        check(MAC.fullmatch(mac) and self.profile['bssid'] in ('',mac),'identity')
        check(data.get('pairwise_cipher')=='CCMP' and data.get('key_mgmt') in
              (('SAE',) if self.profile['security']=='sae' else ('WPA2-PSK','WPA-PSK')),'authentication')
        return mac,int(data['freq'])

    def connect(self,p):
        self.profile=profile(p)
        self.own(p)
        CONTROL.mkdir(mode=0o700,exist_ok=True)
        private_write(CONF,config(p,self.freqs))
        self.children.append(spawn(WPA,'-Dnl80211','-i',self.iface,'-c',str(CONF)))
        end=time.monotonic()+24
        while True:
            try:
                self.link()
                break
            except Refusal as exc:
                if str(exc)!='authentication' or self.children[0].poll() is not None or time.monotonic()>end:
                    raise
                time.sleep(.5)
        CONF.unlink(missing_ok=True)
        LEASE.unlink(missing_ok=True)
        wan=p.get('mode','master')!='master'
        extra=', routers' if wan else ''
        private_write(RUN/'dhclient.conf',f'timeout 18;\nretry 10;\nrequest subnet-mask, dhcp-lease-time{extra};\n')
        self.children.append(spawn(DHCP,'-4','-d','-1','-q','-e','SA02M_WAN='+str(int(wan)),'-cf',str(RUN/'dhclient.conf'),
                                   '-lf',str(RUN/'lease.db'),'-pf',str(RUN/'client.pid'),'-sf',HOOK,self.iface))
        end=time.monotonic()+21
        while not LEASE.exists() or LEASE.read_bytes().strip()==b'{}':
            check(self.children[1].poll() is None and time.monotonic()<end,'dhcp')
            time.sleep(.25)
        self.renew()
        return self.health()

    def renew(self):
        self.valid()
        check(self.children[1].poll() is None and LEASE.is_file(),'dhcp')
        stamp=LEASE.stat().st_mtime_ns
        if stamp==self.lease_stamp:
            check(time.monotonic()<self.expires,'dhcp')
            return
        doc=json.loads(LEASE.read_bytes())
        routes=json.loads(run(IP,'-j','-4','route','list','table','all'))
        addresses=json.loads(run(IP,'-j','-4','addr','list'))
        router=None
        if self.profile.get('mode','master')=='master':
            local,seconds=assignment(doc,self.iface,self.profile['target_ip'],routes,addresses)
        else:
            local,seconds,router=internet_lease(doc,self.iface,self.profile,routes,addresses)
            check(self.router in (None,router),'dhcp')
        check(not self.addr or local==self.addr,'dhcp')
        if not self.addr:
            self.valid()
            private_write(OWNER,json.dumps(dict(device=self.d,ip=local,router=router,
                                               target_ip=self.profile.get("target_ip"))))
            run(IP,'-4','addr','add',local+'/32','dev',self.iface,code='conflict')
            if router:
                run(IP,'-4','route','add','default','via',router,'dev',self.iface,'onlink',
                    'src',local,'metric',str(WAN_METRIC),code='conflict')
                self.router=router
            else:
                run(IP,'-4','route','add',self.profile['target_ip']+'/32','dev',self.iface,
                    'scope','link','src',local,code='conflict')
            self.addr=local
        self.expires=time.monotonic()+seconds
        self.lease_stamp=stamp

    def probe(self):
        started=time.monotonic()
        try:
            with socket.socket(socket.AF_INET,socket.SOCK_STREAM) as sock:
                sock.settimeout(2)
                sock.setsockopt(socket.SOL_SOCKET,socket.SO_BINDTODEVICE,self.iface.encode()+b'\x00')
                sock.bind((self.addr,0))
                if self.router:
                    addr=str(public_ip(self.profile['probe_ip']))
                    route=json.loads(run(IP,'-j','-4','route','get',addr,code='unreachable'))
                    check(len(route)==1 and route[0]['dev']==self.iface and
                          route[0].get('gateway')==self.router,'conflict')
                    sock.connect((addr,self.profile['probe_port']))
                else:
                    sock.connect((self.profile['target_ip'],self.profile['target_port']))
        except OSError:
            raise Refusal('unreachable') from None
        return round((time.monotonic()-started)*1000,2)

    def health(self):
        run(NFT,'list','table','inet',table(self.d),code='conflict')
        bssid,freq=self.link()
        self.renew()
        info=run(IW,'dev',self.iface,'link',code='driver')
        def value(pattern):
            found=re.search(pattern,info)
            return float(found[1]) if found else None
        return dict(adapter=self.d['id'],iface=self.iface,ssid=self.profile['ssid'],
                    bssid=bssid,freq=freq,ip=self.addr,signal=value(r'signal: (-?\d+) dBm'),
                    bitrate=value(r'tx bitrate: ([0-9.]+) MBit/s'),latency_ms=self.probe(),
                    route_metric=WAN_METRIC if self.router else None,shared=self.shared,
                    shared_lans=[r['iface'] for r in self.shared_lans])

    def close(self):
        for proc in reversed(self.children):
            if proc.poll() is None:
                proc.terminate()
                try:
                    proc.wait(timeout=3)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait(timeout=3)
        self.children.clear()
        if self.claim:
            clear_owned()
            self.claim=False
