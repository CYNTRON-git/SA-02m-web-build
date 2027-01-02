"""Compare Node cold and warm startup in private lab namespaces without commissioning."""
import json
import os
from pathlib import Path
import select
import shutil
import subprocess
import sys
import tempfile
import time


def isolated(lan):
    if not __debug__:
        raise SystemExit('Do not disable assertions')
    if Path('/.dockerenv').is_file() and Path.cwd() == Path('/lab'):
        if set(os.listdir('/sys/class/net')) != {'eth0','eth1','lo'}:
            raise SystemExit('Unexpected container network')
    else:
        if os.geteuid() or set(os.listdir('/sys/class/net')) != {'lo','eth0'}:
            raise SystemExit('Requires private network, no physical interfaces and unprivileged UID')
        if not Path('/sys/class/net/eth0').resolve().as_posix().startswith('/sys/devices/virtual/'):
            raise SystemExit('Physical interfaces prohibited')
        if not any(row.split()[-1]==lan and row.startswith('fd312019000400000000000000000001 ')
                   for row in Path('/proc/net/if_inet6').read_text().splitlines()):
            raise SystemExit('Not the isolated fixture')
        for family in ('-4','-6'):
            if subprocess.check_output(['ip',family,'route','show','default']):
                raise SystemExit('Unexpected route')
    if not Path('/sys/class/net/'+lan).resolve().as_posix().startswith('/sys/devices/virtual/'):
        raise SystemExit('Physical interfaces prohibited')


def measure(binary, entry, storage, cache, scenario):
    env = dict(HOME=str(storage),PATH='/usr/local/bin:/usr/bin:/bin',LD_LIBRARY_PATH='/opt/sa02m-lts/lib')
    if cache:
        env['NODE_COMPILE_CACHE']=str(cache)
    else:
        env['NODE_DISABLE_COMPILE_CACHE']='1'
    start = time.monotonic()
    proc = subprocess.Popen([binary,'--max-old-space-size=70','--max-semi-space-size=2',
                             entry,'--storage',storage,'--interface','eth0','--port','5541','--attestation','test'],
                            cwd=storage,env=env,stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)

    def send(sequence, op, **payload):
        proc.stdin.write(json.dumps(dict(id=sequence, op=op, **payload)).encode()+b'\n')
        proc.stdin.flush()
        assert select.select([proc.stdout],[],[],210 if op=='start' else 15)[0], op
        response=json.loads(proc.stdout.readline())
        assert response['id']==sequence and response['ok'] and response['attestation']=='test'
        assert not response['window'] and 'qr' not in response and 'code' not in response
        return response
    try:
        row=dict(key='0'*24,name='Fixture',kind='light',online=True,values={'power':True})
        assert send(1,'start',devices=[row])['count']==1
        elapsed=time.monotonic()-start
        before=time.monotonic()
        for i in range(12):
            row['values']['power']=bool(i%2)
            assert send(2+i,'sync',devices=[row])['count']==1
        cost=(time.monotonic()-before)*1000/12
        stats=Path(f'/proc/{proc.pid}/status').read_text().splitlines()
        rss=int(next(v for v in stats if v.startswith('VmRSS:')).split()[1])
        send(14,'stop')
        assert proc.wait(timeout=20)==0
        size=sum(p.stat().st_size for p in cache.rglob('*') if p.is_file()) if cache else 0
        print(json.dumps(dict(mode=scenario,start_s=round(elapsed,3),sync_ms=round(cost,2),rss_kib=rss,
                              cache_bytes=size)),flush=True)
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait(timeout=15)


if __name__=='__main__':
    isolated('eth0')
    runtime=Path(sys.argv[1]).resolve(strict=True)
    binary=(runtime/'bin/node')
    if not binary.is_file() and Path('/.dockerenv').is_file():
        binary=Path(shutil.which('node'))
    assert binary.is_file()
    print('Node',subprocess.check_output([binary,'--version'],text=True,env={
        'LD_LIBRARY_PATH':'/opt/sa02m-lts/lib'}).strip(),flush=True)
    with tempfile.TemporaryDirectory(dir='/tmp',prefix='sa-boot-') as root:
        cache=Path(root)/'cache'
        cache.mkdir(mode=0o700)
        for index,scenario in enumerate(('off','cold','warm','warm','off')):
            storage=Path(root)/str(index)
            storage.mkdir(mode=0o700)
            measure(binary,runtime/'bridge.mjs',storage,None if scenario=='off' else cache,scenario)
