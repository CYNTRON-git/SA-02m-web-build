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
    connect.add_argument('--lan',choices=('eth0','eth1'))
    connect.add_argument('--lan-cidr')
    connect.add_argument('--target-port',type=int)
    connect.add_argument('--bssid',default='')
    connect.add_argument('--security',choices=('wpa2','sae'),default='wpa2')
    data=vars(parser.parse_args())
    if data['action']=='connect':
        if not sys.stdin.isatty():
            raise SystemExit('An interactive terminal is required.')
        if data['mode']=='gateway':
            if not data['lan'] or not data['lan_cidr']:
                parser.error('Gateway requires a dedicated --lan and --lan-cidr')
            if input(f"Share IPv4 only with {data['lan']} {data['lan_cidr']}? Type YES: ")!='YES':
                return 1
            data['confirm_gateway']=True
        else:
            if data.pop('lan') or data.pop('lan_cidr'):
                parser.error('LAN is only supported for gateway')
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
