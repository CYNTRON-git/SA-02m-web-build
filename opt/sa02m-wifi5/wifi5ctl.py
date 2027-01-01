#!/usr/bin/python3.12 -IB
"""Root terminal client for boards without a trusted direct HTTPS endpoint."""
import argparse
import getpass
import json
import os
import socket
import sys


def main():
    if os.geteuid()!=0:
        raise SystemExit("Run on the controller as administrator.")
    parser=argparse.ArgumentParser(description=__doc__)
    sub=parser.add_subparsers(dest='action',required=True)
    for name in ('status','pause','resume','forget'):
        sub.add_parser(name)
    sub.add_parser('scan').add_argument('adapter')
    connect=sub.add_parser('connect')
    connect.add_argument('adapter')
    connect.add_argument('ssid')
    connect.add_argument('target_ip',help='Private master IPv4 or public TCP probe IPv4 in WAN modes')
    connect.add_argument('--mode',choices=('master','local','gateway'),default='master')
    sharing=sub.add_parser('sharing')
    sharing.add_argument('mode',choices=('local','gateway'))
    for cmd in (connect,sharing):
        cmd.add_argument('--lan',action='append',choices=('eth0','eth1','br-sa'),default=[])
        cmd.add_argument('--lan-cidr',action='append',default=[])
    sub.add_parser('ethernet').add_argument('bridge',choices=('status','apply','separate'))
    connect.add_argument('--target-port',type=int)
    connect.add_argument('--bssid',default='')
    connect.add_argument('--security',choices=('wpa2','sae'),default='wpa2')
    data=vars(parser.parse_args())
    if data['action']=='ethernet':
        del data['action']
    if data.get('action') in ('connect','sharing'):
        ports,cidrs=data.pop('lan'),data.pop('lan_cidr')
        if data['mode']=='gateway':
            if not ports or len(ports)!=len(cidrs) or len(set(ports))!=len(ports) or ('br-sa' in ports and len(ports)>1):
                parser.error('Gateway requires one --lan and --lan-cidr per port or one bridge')
            data['lans']=[dict(iface=port,cidr=cidr) for port,cidr in zip(ports,cidrs)]
            data['confirm_gateway']=True
        elif ports or cidrs:
            parser.error('LAN is only supported for gateway')
    if data.get('action')=='connect':
        if not sys.stdin.isatty():
            raise SystemExit('An interactive terminal is required.')
        if data['mode']!='master':
            data['probe_ip']=data.pop('target_ip')
            data['probe_port']=data.pop('target_port') or 443
        elif data['target_port'] is None:
            data['target_port']=8883
        data['passphrase']=getpass.getpass('Wi-Fi passphrase: ')
    with socket.socket(socket.AF_UNIX) as sock:
        sock.settimeout(5)
        sock.connect('/run/sa02m-wifi5.sock')
        sock.sendall(json.dumps(data).encode()+b'\n')
        with sock.makefile('rb') as f:
            result=json.loads(f.readline(65536))
    print(json.dumps(result,indent=2,ensure_ascii=False))
    return 0 if result.get('ok') else 1


if __name__=='__main__':
    sys.exit(main())
