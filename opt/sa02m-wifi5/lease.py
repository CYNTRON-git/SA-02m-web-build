#!/usr/bin/python3.12 -IB
"""Private dhclient hook. No system DHCP scripts, routes, DNS or shell evaluation."""
import json
import os
from pathlib import Path

PATH = Path('/run/sa02m-wifi5/dhcp.json')


def lease(env):
    if env.get('reason') not in ('BOUND','RENEW','REBIND','REBOOT'):
        return {}
    reply=dict(iface=env.get('interface'),ip=env.get('new_ip_address'),
                mask=env.get('new_subnet_mask'),seconds=env.get('new_dhcp_lease_time'))
    if env.get('SA02M_WAN')=='1':
        reply['routers']=env.get('new_routers','').split()[:4]
    return reply


if __name__ == '__main__':
    os.umask(0o077)
    file = PATH.with_suffix('.next')
    file.write_text(json.dumps(lease(os.environ)))
    file.replace(PATH)
