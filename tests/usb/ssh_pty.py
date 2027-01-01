"""Opt-in Linux isolated integration on a PTY with one disposable OpenSSH key pair."""
import os
import pathlib
import pty
import shlex
import subprocess
import sys
import tempfile
import threading
import time
import tty

path = pathlib.Path(__file__).resolve().parents[2] / 'opt/sa02m-usb'
sys.path.insert(0, str(path))
import sa02m_usb as usb


def client(port, directory, key, op='echo', data=b''):
    proxy = shlex.join([sys.executable, '-IB', str(path/'sa02m_usb.py'), '--proxy', port])
    cmd = ['ssh', '-F', '/dev/null', '-tt' if op=='status' else '-T', '-o', 'ConnectTimeout=18', '-o', 'BatchMode=yes',
           '-o', 'IdentitiesOnly=yes', '-i', str(directory/key), '-o', 'IdentityAgent=none',
           '-o', 'ProxyCommand='+proxy, '-o', 'StrictHostKeyChecking=yes',
           '-o', 'UserKnownHostsFile='+str(directory/'known'), '-o', 'GlobalKnownHostsFile=/dev/null',
           '-o', 'UpdateHostKeys=no', 'root@sa-usb-test', op]
    return subprocess.run(cmd, input=data, stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=35)


def run():
    if not (os.getuid() == 0 and sys.platform == 'linux' and
            os.readlink('/proc/1/ns/net') != os.readlink('/proc/self/ns/net') and
            os.listdir('/sys/class/net') == ['lo'] and not os.path.exists('/dev/ttyGS0')):
        raise RuntimeError('Requires root with private network and devices')
    os.umask(0o077)
    with tempfile.TemporaryDirectory(dir='/run',prefix='sa-usb-qa-') as temp:
        d = pathlib.Path(temp)
        for name in ('server','client','other'):
            subprocess.run(['ssh-keygen','-q','-t','ed25519','-N','','-f',str(d/name)],check=True)
        (d/'known').write_text('sa-usb-test ' + (d/'server.pub').read_text())
        conf = d/'sshd.conf'
        conf.write_text(f'HostKey {d}/server\nAuthorizedKeysFile {d}/client.pub\nUsePAM yes\n'
                        'ForceCommand /bin/cat\nPermitTTY no\n')
        ssh = usb.SSH + ['-e','-f',str(conf)]
        subprocess.run(['/usr/sbin/sshd','-t','-f',str(conf)],check=True)
        m,s = pty.openpty()
        tty.setraw(m)
        tty.setraw(s)
        os.set_blocking(m,False)
        live = threading.Event()
        live.set()
        worker = threading.Thread(target=usb.serve, args=(m,live.is_set,ssh), daemon=True)
        worker.start()
        try:
            port = os.ttyname(s)
            for n, key in [(64,'client'),(32,'other'),(262144,'client'),(8193,'client')]:
                data = os.urandom(n)
                result = client(port,d,key,data=data)
                if key == 'other':
                    assert result.returncode == 255 and not result.stdout and b'publickey' in result.stderr, result.stderr
                    print('DENIED_UNAUTHORIZED_KEY')
                else:
                    assert result.returncode == 0 and result.stdout == data, (result.returncode,len(result.stdout),result.stderr)
                    print('SSH_ROUNDTRIP_OK',n)
                assert worker.is_alive()
                time.sleep(.15)
            if pathlib.Path('/usr/local/sbin/sa02m-recovery').is_file():
                conf.write_text(conf.read_text().replace('/bin/cat','/usr/local/sbin/sa02m-recovery status')
                                .replace('PermitTTY no','PermitTTY yes'))
                result = client(port,d,'client',op='status')
                assert result.returncode == 0 and b'USB Device' in result.stdout and b'sa02m-usb-ssh' in result.stdout, result.stderr
                print('USB_SSH_AUTHENTICATED_STATUS_TTY_OK')
        finally:
            live.clear()
            worker.join(4)
            os.close(s)
            os.close(m)
        assert not worker.is_alive()
        print('USB_SSH_PTY_OK')


if __name__=='__main__':
    run()
