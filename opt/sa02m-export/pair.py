#!/usr/bin/python3.12 -IB
"""Open or close the commissioning window locally over an administrator terminal."""
import json
import os
import socket
import sys


def call(request):
    with socket.socket(socket.AF_UNIX) as peer:
        peer.settimeout(20)
        peer.connect('/run/sa02m-export.sock')
        peer.sendall(json.dumps(request).encode()+b'\n')
        with peer.makefile('rb') as source:
            result = json.loads(source.readline(32768))
        if result.get("ok") is not True:
            raise ValueError('operation rejected')
        return result


def main():
    if (os.getuid() or os.geteuid() or sys.argv[1:] not in (['open'],['close'])
            or not all(os.isatty(fd) for fd in (0,1,2))):
        raise SystemExit("Требуется интерактивный терминал администратора. pair.py open | close")
    status = call({"action":"status"})
    if status.get('state')!='online':
        raise SystemExit("Мост не готов")
    reply = call(dict(action=sys.argv[1],revision=status["revision"]))
    if sys.argv[1]=='open':
        code=reply.get('code')
        if not (isinstance(code,str) and code.isascii() and code.isdecimal() and 11<=len(code)<=21):
            raise ValueError('missing pairing code')
        print("Код Matter ·",code)
    else:
        print("Приём закрыт")


if __name__=='__main__':
    try:
        main()
    except (OSError,KeyError,ValueError):
        sys.exit("Операция не подтверждена")
