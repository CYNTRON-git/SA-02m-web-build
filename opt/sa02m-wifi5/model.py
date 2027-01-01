"""Strict public control contract and passive discovery of USB 5 GHz client radios."""
import hashlib
import ipaddress
import json
import os
from pathlib import Path
import re
import stat
import tempfile

SYS = Path('/sys/bus/usb/devices')
NET = Path('/sys/class/net')
RADIO = Path('/sys/class/ieee80211')
PROFILE = Path('/var/lib/sa02m-wifi5/profile.json')
RUN = Path('/run/sa02m-wifi5')
SOCKET = '/run/sa02m-wifi5.sock'
IFACE = re.compile(r'wl[A-Za-z0-9_.-]{1,13}')
UID = re.compile('[a-f0-9]{16}')
MAC = re.compile('(?:[0-9a-f]{2}:){5}[0-9a-f]{2}')
PRIVATE = tuple(map(ipaddress.ip_network, ('10.0.0.0/8','172.16.0.0/12','192.168.0.0/16')))
CHIPS = {
    'mt76x2u': ('MediaTek MT7612U', '0e8d:7612 0b05:1833 0b05:17eb 0b05:180b 0846:9053 2357:0137 057c:8503'),
    'mt76x0u': ('MediaTek MT7610U', '148f:7610 0e8d:7610 148f:761a 2357:010b 2357:0123 0b05:17d1 0b05:17db 13b1:003e'),
    'ath9k_htc': ('Atheros AR7010', '0cf3:7010 0846:9018 083a:a704 0411:017f 0411:0197 04da:3904 0930:0a08'),
    'rt2800usb': ('Ralink RT28xx/RT35xx/RT55xx', '148f:3572 148f:3573 148f:5572'),
}
PROFILES = {pair: (driver, label) for driver,(label,ids) in CHIPS.items() for pair in ids.split()}
FIELDS = {'adapter','ssid','bssid','security','target_ip','target_port','passphrase'}


class Refusal(Exception):
    pass


def check(ok, code='invalid'):
    if not ok:
        raise Refusal(code)


def unique(pairs):
    data = dict(pairs)
    check(len(data) == len(pairs))
    return data


def decode(raw):
    try:
        data = json.loads(raw.decode('utf-8'), object_pairs_hook=unique)
    except (ValueError, RecursionError, UnicodeError):
        raise Refusal('invalid') from None
    check(type(data) is dict)
    return data


def ip(value):
    check(type(value) is str)
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        raise Refusal('invalid') from None
    check(any(address in network for network in PRIVATE))
    return address


def public_ip(value):
    check(type(value) is str)
    try:
        address=ipaddress.IPv4Address(value)
    except ValueError:
        raise Refusal('invalid') from None
    check(address.is_global and not address.is_multicast and not address.is_reserved)
    return address


def lan_network(lan,cidr):
    check(lan in ('eth0','eth1','br-sa') and type(cidr) is str)
    try:
        network=ipaddress.IPv4Network(cidr)
    except ValueError:
        raise Refusal('invalid') from None
    check(str(network)==cidr and 8<=network.prefixlen<=30 and
          any(network.subnet_of(n) for n in PRIVATE))
    return network


def selected_lans(p):
    if p.get('mode')!='gateway':
        return []
    rows=p['lans'] if 'lans' in p else [dict(iface=p.get('lan'),cidr=p.get('lan_cidr'))]
    check(type(rows) is list and 1<=len(rows)<=2)
    seen={}
    for item in rows:
        check(type(item) is dict and item.keys()=={'iface','cidr'})
        iface=item['iface']
        network=lan_network(iface,item['cidr'])
        check(iface not in seen and not any(network.overlaps(previous) for previous in seen.values()))
        check(iface!='br-sa' or len(rows)==1)
        seen[iface]=network
    return [dict(iface=k,cidr=str(seen[k])) for k in sorted(seen)]


def valid_ssid(value):
    return (type(value) is str and value.isprintable() and
            0 < len(value.encode('utf-8')) <= 32)


def profile(data):
    check(type(data) is dict)
    mode=data.get('mode','master')
    check(mode in ('master','local','gateway'))
    expected=FIELDS | {'enabled'}
    if 'mode' in data:
        expected=expected | {'mode'}
    if mode!='master':
        expected=(expected-{'target_ip','target_port'}) | {'probe_ip','probe_port'}
    if mode=='gateway':
        expected=expected | ({'lans'} if 'lans' in data else {'lan','lan_cidr'})
    check(set(data)==expected)
    check(type(data['enabled']) is bool and type(data['adapter']) is str and UID.fullmatch(data['adapter']))
    check(valid_ssid(data['ssid']))
    bssid = data['bssid']
    check(type(bssid) is str and (not bssid or (MAC.fullmatch(bssid) and
          not (int(bssid[:2],16) & 1) and bssid != '00:00:00:00:00:00')))
    check(data['security'] in ('wpa2','sae'))
    check(type(data['passphrase']) is str and re.fullmatch('[ -~]{8,63}', data['passphrase']))
    if mode=='master':
        ip(data['target_ip'])
        port=data['target_port']
    else:
        public_ip(data['probe_ip'])
        port=data['probe_port']
        if mode=='gateway':
            selected_lans(data)
    check(type(port) is int and 1<=port<=65535)
    return dict(data)


def request(data):
    check(type(data) is dict)
    action = data.get('action')
    if action == 'sharing':
        mode=data.get('mode')
        if mode=='local':
            check(set(data)=={'action','mode'})
            return action, []
        check(mode=='gateway' and set(data)=={'action','mode','lans','confirm_gateway'})
        check(data['confirm_gateway'] is True,'denied')
        return action, selected_lans(data)
    if action == 'connect':
        obj=dict(data)
        del obj['action']
        check('enabled' not in obj)
        if obj.get('mode')=='gateway':
            check(obj.pop('confirm_gateway',None) is True, 'denied')
        return action, profile(dict(obj,enabled=True))
    if action == 'scan':
        check(set(data)=={'action','adapter'} and type(data['adapter']) is str and UID.fullmatch(data['adapter']))
        return action, data['adapter']
    check(set(data)=={'action'} and action in ('status','pause','resume','forget'))
    return action, None


def load(path=PROFILE):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd,'rb') as f:
        info = os.fstat(f.fileno())
        check(stat.S_ISREG(info.st_mode) and info.st_uid == os.geteuid() and
              info.st_nlink==1 and stat.S_IMODE(info.st_mode)==0o600 and info.st_size<=2048,'denied')
        return profile(decode(f.read(2049)))


def save(data, path=PROFILE):
    if data is None:
        path.unlink(missing_ok=True)
    else:
        payload = json.dumps(profile(data), ensure_ascii=False).encode()
        fd, name = tempfile.mkstemp(dir=path.parent,prefix='.profile-')
        try:
            with os.fdopen(fd,'wb') as f:
                os.fchmod(f.fileno(),0o600)
                f.write(payload)
                f.flush()
                os.fsync(f.fileno())
            os.replace(name,path)
        finally:
            Path(name).unlink(missing_ok=True)
    dfd = os.open(path.parent, os.O_DIRECTORY|os.O_RDONLY)
    try:
        os.fsync(dfd)
    finally:
        os.close(dfd)


def read(p):
    try:
        return p.read_text(encoding='ascii').strip()
    except (OSError, UnicodeError):
        return ''


def scan(root=SYS, net=NET, phys=RADIO):
    found = []
    if not root.is_dir():
        return found
    for usb in sorted(root.glob('[0-9]*-*')):
        if ':' in usb.name:
            continue
        pair = read(usb/'idVendor')+':'+read(usb/'idProduct')
        if pair not in PROFILES:
            continue
        driver, label = PROFILES[pair]
        serial = read(usb/'serial')
        serial = serial if re.fullmatch(r'[A-Za-z0-9._-]{3,96}',serial) and serial.strip('0') else usb.name
        ident = hashlib.sha256((pair+'/'+serial).encode()).hexdigest()[:16]
        links = []
        try:
            parent = usb.resolve(strict=True)
            for nic in net.glob('wl*'):
                if not IFACE.fullmatch(nic.name):
                    continue
                device = (nic/'device').resolve(strict=True)
                if parent not in device.parents:
                    continue
                phy = (nic/'phy80211').resolve(strict=True)
                if (not re.fullmatch(r'phy[0-9]+',phy.name) or
                        (phys/phy.name).resolve(strict=True)!=phy or
                        (phy/'device').resolve(strict=True)!=device or
                        (device/'driver').resolve(strict=True).name != driver):
                    continue
                index=read(nic/'ifindex')
                if re.fullmatch('[1-9][0-9]{0,7}',index):
                    links.append((nic.name,phy.name,int(index)))
        except OSError:
            links=[]
        iface,phy,index = links[0] if len(links)==1 else ('','',0)
        found.append(dict(id=ident,name=label+' · '+pair,driver=driver,iface=iface,phy=phy,index=index,
                          generation=read(usb/'devnum'),issue='' if iface else 'ambiguous' if links else 'driver'))
    for d in found:
        if sum(a['id']==d['id'] for a in found)>1:
            d['issue']='ambiguous'
    return found


def freq5(mhz):
    return type(mhz) is int and 5000 <= mhz < 5900


def channels(text):
    return sorted({int(freq) for freq,flags in
                   re.findall(r'(?m)^\s*\* (\d+)(?:[.]0+)? MHz \[\d+\]([^\n]*)', text)
                   if freq5(int(freq)) and 'disabled' not in flags.lower()})


def ssid_text(s):
    # iw and wpa_cli escape non-ASCII bytes. Do not interpret arbitrary backslash expressions.
    raw=bytearray()
    for token in re.findall(r'\\x[0-9a-fA-F]{2}|\\\\|.',s):
        if token.startswith('\\x') and len(token)==4:
            raw.append(int(token[2:],16))
        else:
            raw.extend(('\\' if token=='\\\\' else token).encode('utf8'))
    try:
        return raw.decode('utf8')
    except UnicodeError:
        return ''


def networks(text, frequencies):
    rows={}
    for block in re.split(r'(?m)^BSS ',text)[1:]:
        bssid=block[:17].lower()
        def value(pattern):
            match=re.search(pattern,block,re.MULTILINE)
            return match.group(1) if match else ''
        freq=value(r'^\s*freq: (\d+)(?:[.]0+)?$')
        signal=value(r'^\s*signal: (-?\d+(?:\.\d+)?) dBm')
        name=ssid_text(value(r'^\s*SSID: (.*)$'))
        if not (MAC.fullmatch(bssid) and freq and int(freq) in frequencies and
                freq5(int(freq)) and valid_ssid(name) and signal and -128<=float(signal)<=0):
            continue
        rsn=block.partition('\n\tRSN:')[2]
        rsn=rsn.split('\n\tWPA:')[0]
        auth=re.search(r'Authentication suites: ([^\n]*)',rsn)
        modes=auth.group(1).split() if auth and 'CCMP' in rsn else []
        security='sae' if 'SAE' in modes else 'wpa2' if 'PSK' in modes else 'unsupported'
        rows[bssid]=dict(ssid=name,bssid=bssid,freq=int(freq),signal=round(float(signal)),security=security)
    return sorted(rows.values(),key=lambda r:-r['signal'])[:48]
