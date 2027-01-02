#!/usr/bin/python3.12 -IB
"""One fixed local setup request. No shell arguments, service names or paths from HTTP."""
from pathlib import Path
import json
import os
import pwd
import socket
import struct
import sys

sys.path.insert(0,str(Path(__file__).resolve().parent))
from multipan import unique
import matter_lan
import multipanctl


def invoke(raw,uid):
    if uid not in (0,pwd.getpwnam('www-data').pw_uid):
        return {'ok':False,'error':'denied'}
    if len(raw)>1536 or not raw.endswith(b'\n'):
        raise ValueError
    obj=json.loads(raw,object_pairs_hook=unique)
    if not isinstance(obj,dict) or obj.keys()!={'target','data'} or not isinstance(obj['data'],dict):
        raise ValueError
    routine={'thread':multipanctl.invoke,'lan':matter_lan.invoke}.get(obj['target'])
    if routine is None:
        raise ValueError
    return routine(json.dumps(obj['data'],separators=(',',':'),allow_nan=False).encode())


if __name__=='__main__':
    os.umask(0o077)
    try:
        with socket.socket(fileno=0) as peer:
            peer.settimeout(2)
            _,uid,_=struct.unpack('3i',peer.getsockopt(socket.SOL_SOCKET,socket.SO_PEERCRED,12))
            with peer.makefile('rb') as source:
                reply=invoke(source.readline(1537), uid)
    except (ValueError,TypeError,OSError,RecursionError):
        reply={'ok':False,'error':'invalid'}
    print(json.dumps(reply,separators=(',',':')))
