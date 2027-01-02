#!/usr/bin/python3.12
"""Guest-only loopback acceptance of IPv6 NFQUEUE. Never run on a controller."""
import os
from pathlib import Path
import select
import socket
import struct
import subprocess


def require(ok):
    if not ok:
        raise RuntimeError("NFQUEUE guest check failed")


def message(sock, kind, seq, attr, value):
    field = struct.pack("=HH",4+len(value),attr) + value
    field += b"\x00" * (-len(field) % 4)
    payload = struct.pack("!BBH",socket.AF_INET6,0,42) + field
    sock.send(struct.pack("=IHHII",16+len(payload),0x300+kind,5,seq,0)+payload)
    reply = sock.recv(8192)
    require(struct.unpack_from("=H",reply,4)[0]==2 and struct.unpack_from("=I",reply,8)[0]==seq)
    err = struct.unpack_from("=i",reply,16)[0]
    if err:
        raise OSError(-err,os.strerror(-err))


def packet(sock, data):
    reply = sock.recv(65536)
    require(struct.unpack_from("=H",reply,4)[0]==0x300)
    attrs = {}
    pos = 20
    while pos+4 <= len(reply):
        length, kind = struct.unpack_from("=HH",reply,pos)
        require(length>=4 and pos+length<=len(reply))
        attrs[kind] = reply[pos+4:pos+length]
        pos += (length+3)&~3
    require(attrs[10].endswith(data))
    return struct.unpack_from("!I",attrs[1],0)[0]


def run():
    require(os.uname().machine.startswith("arm") and os.geteuid()==0 and os.getppid()==1)
    require("sa_nfqueue_lab=1" in Path("/proc/cmdline").read_text().split())
    require(not any((p/"carrier").is_file() and (p/"operstate").read_text().strip()=="up"
                    for p in Path("/sys/class/net").iterdir() if p.name!="lo"))
    nft = "/usr/sbin/nft"
    with socket.socket(socket.AF_NETLINK,socket.SOCK_RAW,12) as nl, \
            socket.socket(socket.AF_INET6,socket.SOCK_DGRAM) as src, \
            socket.socket(socket.AF_INET6,socket.SOCK_DGRAM) as dst:
        nl.settimeout(2)
        nl.bind((0,0))
        nl.connect((0,0))
        message(nl,2,1,1,struct.pack("!BBH",1,0,socket.AF_INET6))
        message(nl,2,2,2,struct.pack("!IB",65535,2))
        dst.bind(("::1",54542))
        dst.settimeout(1)
        rules = ('create table ip6 nfq_selftest\n'
                 'add chain ip6 nfq_selftest local_input { type filter hook input priority -21; policy accept; }\n'
                 'add rule ip6 nfq_selftest local_input iifname "lo" ip6 daddr ::1 udp dport 54542 queue num 42\n')
        subprocess.run([nft,"-f","-"],check=True,input=rules.encode())
        try:
            for i in range(20):
                payload = os.urandom(96+i)
                src.sendto(payload,("::1",54542))
                num = packet(nl,payload)
                verdict = i%2
                message(nl,1,3+i,2,struct.pack("!II",verdict,num))
                if verdict:
                    require(dst.recv(2048)==payload)
                else:
                    require(not select.select([dst],[],[],0.02)[0])
        finally:
            subprocess.run([nft,"delete","table","ip6","nfq_selftest"],check=True)
    print("NFQUEUE_IPV6_OK accepted=10 dropped=10")


if __name__=="__main__":
    run()
