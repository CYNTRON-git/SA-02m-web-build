"""Standalone ARM transport probe. Run as a private user with only a dummy eth0."""
import json
import os
from pathlib import Path
import select
import subprocess
import sys
import tempfile

if not __debug__:
    raise SystemExit("Smoke checks require assertions")
runtime = Path(sys.argv[1]).resolve(strict=True)
assert os.geteuid() != 0 and set(os.listdir('/sys/class/net')) == {'lo', 'eth0'}
assert Path('/sys/class/net/eth0').resolve().as_posix().startswith('/sys/devices/virtual/')
try:
    initial = os.readlink('/proc/1/ns/net')
except PermissionError:
    # Unprivileged jobs may inspect sysfs but not the network namespace of PID 1.
    initial = None
assert os.readlink('/proc/self/ns/net') != initial
assert os.path.isfile(runtime/'bridge.mjs')
interface = json.loads(subprocess.check_output(['ip', '-j', 'addr', 'show', 'dev', 'eth0']))
assert any(a['local'] == 'fd31:2019:4::1' for a in interface[0]['addr_info'])
assert not subprocess.check_output(['ip', 'route', 'show', 'default'])
assert not subprocess.check_output(['ip', '-6', 'route', 'show', 'default'])
os.umask(0o077)
with tempfile.TemporaryDirectory() as folder:
    key = 'a' * 24
    rows = [dict(key=key,kind='light',online=True,name='Fixture',values={'power':False})]
    process = subprocess.Popen([runtime/'bin/node','--max-old-space-size=70','--max-semi-space-size=2',
                                runtime/'bridge.mjs', '--storage',folder,'--interface','eth0','--port','5541'],
                               cwd=folder,env=dict(HOME=folder, PATH='/usr/bin:/bin',
                                                   LD_LIBRARY_PATH='/opt/sa02m-lts/lib'),
                               stdin=subprocess.PIPE,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    def cmd(seq, op, **fields):
        process.stdin.write(json.dumps(dict(id=seq,op=op,**fields)).encode()+b'\n')
        process.stdin.flush()
        assert select.select([process.stdout], [], [], 100)[0],op
        line=process.stdout.readline()
        if not line:
            raise RuntimeError(f"{op}: child exited ({process.poll()})")
        answer=json.loads(line)
        assert answer['id']==seq and answer.get('ok') is True,(op,answer.get('error'))
        assert ('qr' in answer)==(op=='open') and ('code' in answer)==(op=='open')
        print('PASS',op,flush=True)
        return answer
    try:
        first=cmd(1,'start',devices=rows)
        assert first['endpoints']=={key:2} and not first['window']
        assert cmd(2,'open',seconds=180)['qr'].startswith('MT:')
        assert cmd(3,'status')['window']
        assert not cmd(4,'close')['window']
        rows[0]['online']=False
        assert cmd(5,'sync',devices=rows)['endpoints']==first['endpoints']
        rows.append(dict(key='b'*24,kind='contact',online=True,name='Test',values={'value':True}))
        assert cmd(6,'sync',devices=rows)['count']==2
        assert cmd(7,'sync',devices=rows[:1])['count']==1
        print(next(s for s in Path(f'/proc/{process.pid}/status').read_text().splitlines() if s.startswith('VmRSS:')))
        cmd(8,'stop')
        assert process.wait(timeout=25)==0
        print('ARM_MATTER_BRIDGE_API_PASS')
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=16)
