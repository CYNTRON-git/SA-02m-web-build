#!/usr/bin/env python3
"""Transport OpenSSH over the SA-02m USB CDC port. No IP or remote shell protocol."""
import argparse
import base64
import binascii
import contextlib
import glob
import os
from pathlib import Path
import re
import secrets
import select
import shlex
import socket
import subprocess
import sys
import threading
import time

PORT = '/dev/ttyGS0'
CHUNK = 3072
HEADER = b'SAUSB1 '
LIMIT = 4200
# Inherit the administrator's restrictions including PermitRootLogin, Match,
# PubkeyAuthentication and required multi-factor combinations. Fail closed.
SSH = ['/usr/sbin/sshd', '-i', '-o', 'HostbasedAuthentication=no',
       '-o', 'GSSAPIAuthentication=no',
       '-o', 'PasswordAuthentication=no', '-o', 'KbdInteractiveAuthentication=no',
       '-o', 'PermitEmptyPasswords=no', '-o', 'DisableForwarding=yes',
       '-o', 'PermitTunnel=no', '-o', 'PermitUserEnvironment=no', '-o', 'UseDNS=no',
       '-o', 'MaxAuthTries=3', '-o', 'LoginGraceTime=45', '-o', 'ClientAliveInterval=15',
       '-o', 'ClientAliveCountMax=2', '-o', 'LogLevel=VERBOSE']


def frame(session, kind, payload=b''):
    return HEADER + session + kind + base64.b64encode(payload) + b'\n'


class Frames:
    """Bound memory on bad serial input. SSH owns integrity and authentication."""
    def __init__(self):
        self.pending = b''

    def feed(self, data):
        *lines, self.pending = (self.pending + data).split(b'\n')
        if len(self.pending) > LIMIT:
            self.pending = b''
        for line in lines:
            if len(line) > LIMIT or not line.startswith(HEADER):
                continue
            body = line[len(HEADER):]
            if len(body) < 17 or not re.fullmatch(b'[a-f0-9]{16}', body[:16]):
                continue
            kind = body[16:17]
            if kind in (b'S', b'A', b'F') and len(body) == 17:
                yield body[:16], kind, b''
            elif kind == b'D' and 17 < len(body) <= 17 + CHUNK * 4 // 3:
                try:
                    data = base64.b64decode(body[17:], validate=True)
                except binascii.Error:
                    continue
                yield body[:16], kind, data


def write_all(fd, data):
    deadline = time.monotonic() + 8
    while data:
        try:
            n = os.write(fd, data)
        except BlockingIOError:
            if not select.select([], [fd], [], max(0, deadline - time.monotonic()))[1]:
                raise TimeoutError('USB write stalled')
            continue
        if n <= 0:
            raise OSError('USB closed')
        data = data[n:]


@contextlib.contextmanager
def serial_port(path):
    import fcntl
    import termios
    import tty
    fd = os.open(path, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK | os.O_NOFOLLOW)
    try:
        if sys.platform == 'darwin':
            fcntl.ioctl(fd, termios.TIOCEXCL)
        else:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        tty.setraw(fd, termios.TCSANOW)
        settings = termios.tcgetattr(fd)
        settings[2] |= termios.CLOCAL | termios.CREAD
        settings[2] &= ~getattr(termios, 'CRTSCTS', 0)
        settings[4] = settings[5] = termios.B115200
        termios.tcsetattr(fd, termios.TCSANOW, settings)
        termios.tcflush(fd, termios.TCIOFLUSH)
        yield fd
    finally:
        os.close(fd)


def attached():
    for node in Path('/sys/class/udc').glob('*'):
        if ((node/'function').read_text().strip() == 'g_serial' and
                (node/'state').read_text().strip() in ('configured', 'suspended')):
            return True
    return False


def serve(fd, connected=attached, ssh=SSH):
    # Only the console transport is serial. Use the installed SSH host keys,
    # authorized_keys, account restrictions and auditing. Do not listen on TCP.
    proc = sock = session = None
    next_start = 0
    decoder = Frames()

    def close_session():
        nonlocal sock, proc, session
        if sock:
            sock.close()
            sock = None
        if proc:
            try:
                proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                proc.terminate()
                try:
                    proc.wait(timeout=1)
                except subprocess.TimeoutExpired:
                    proc.kill()
                    proc.wait()
            proc = None
        session = None

    try:
        while connected():
            ready = select.select([fd, sock] if sock else [fd], [], [], 1)[0]
            if fd in ready:
                data = os.read(fd, 8192)
                if not data:
                    break
                for tag, kind, payload in decoder.feed(data):
                    if kind == b'S':
                        if tag != session:
                            if time.monotonic() < next_start:
                                continue
                            close_session()
                            next_start = time.monotonic() + 1
                            sock, peer = socket.socketpair()
                            with peer:
                                proc = subprocess.Popen(ssh, stdin=peer, stdout=peer,
                                                        close_fds=True, start_new_session=True)
                            sock.settimeout(8)
                            session = tag
                        write_all(fd, frame(tag, b'A'))
                    elif tag == session and kind == b'F':
                        close_session()
                    elif tag == session and kind == b'D':
                        sock.sendall(payload)
            if sock and sock in ready:
                payload = sock.recv(CHUNK)
                if not payload:
                    write_all(fd, frame(session, b'F'))
                    close_session()
                else:
                    write_all(fd, frame(session, b'D', payload))
    finally:
        close_session()


def daemon():
    if os.getuid() != 0:
        raise SystemExit('The USB service requires root')
    subprocess.run(SSH[:1] + ['-t'] + SSH[2:], check=True)
    while True:
        try:
            if attached():
                with serial_port(PORT) as fd:
                    serve(fd)
        except OSError as exc:
            print('USB transport disconnected, errno', exc.errno, file=sys.stderr, flush=True)
        time.sleep(1)


def proxy(path):
    # The remote tty may outlive both clients. Tag frames to reject stale bytes
    # after unplugging or starting another session. Never print data to stderr.
    session = secrets.token_hex(8).encode('ascii')
    ready, done = threading.Event(), threading.Event()
    decoder = Frames()
    with serial_port(path) as fd:
        def forward():
            try:
                while not done.is_set():
                    data = os.read(0, CHUNK)
                    if not data:
                        break
                    write_all(fd, frame(session, b'D', data))
            except OSError:
                pass
            finally:
                done.set()

        until = time.monotonic() + 12
        again = 0
        try:
            while not done.is_set():
                now = time.monotonic()
                if not ready.is_set() and now >= again:
                    if now >= until:
                        raise TimeoutError('No SA-02m USB service on this port')
                    write_all(fd, b'\n' + frame(session, b'S'))
                    again = now + .75
                if not select.select([fd], [], [], .4)[0]:
                    continue
                data = os.read(fd, 8192)
                if not data:
                    raise OSError('USB disconnected')
                for tag, kind, payload in decoder.feed(data):
                    if tag != session:
                        continue
                    if kind == b'A' and not ready.is_set():
                        ready.set()
                        threading.Thread(target=forward, daemon=True).start()
                    elif kind == b'F':
                        return
                    elif kind == b'D' and ready.is_set():
                        write_all(1, payload)
        finally:
            done.set()
            with contextlib.suppress(OSError):
                write_all(fd, frame(session, b'F'))


def main():
    if sys.argv[1:] == ['--serve']:
        daemon()
        return
    if sys.argv[1:2] == ['--proxy'] and len(sys.argv) == 3:
        proxy(sys.argv[2])
        return
    parser = argparse.ArgumentParser(description='СА-02м · OpenSSH по USB-C (macOS/Linux)')
    parser.add_argument('action', nargs='?', choices=['shell', 'status', 'logs', 'web'], default='status')
    parser.add_argument('--port', help='/dev/cu.usbmodem… or /dev/ttyACM…')
    parser.add_argument('--alias', help='Host key alias, e.g. the known Ethernet address')
    parser.add_argument('--user', default='root')
    parser.add_argument('-i', '--identity')
    args = parser.parse_args()
    if not args.port:
        candidates = sorted(glob.glob('/dev/cu.usbmodem*') + glob.glob('/dev/ttyACM*'))
        parser.error('Specify --port for the connected SA-02m. Candidates: ' + ', '.join(candidates))
    if not re.fullmatch(r'/dev/(cu\.usbmodem[\w.-]+|ttyACM\d+)', args.port):
        parser.error('Expected a USB CDC ACM port')
    alias = args.alias or 'sa02m-usb'
    if not re.fullmatch(r'[a-zA-Z0-9][a-zA-Z0-9_.-]{0,126}', alias):
        parser.error('Invalid host key alias')
    command = shlex.join([sys.executable, '-IB', str(Path(__file__).resolve()), '--proxy', args.port])
    ssh = ['ssh', '-o', 'ProxyCommand='+command.replace('%', '%%'), '-o', 'ControlMaster=no',
           '-o', 'ControlPath=none', '-o', 'PreferredAuthentications=publickey',
           '-o', 'StrictHostKeyChecking=ask', '-o', 'HostKeyAlias='+alias, '-o', 'ConnectTimeout=18',
           '-o', 'ForwardAgent=no', '-o', 'ClearAllForwardings=yes', '-l', args.user]
    if args.identity:
        ssh.extend(['-i', args.identity, '-o', 'IdentitiesOnly=yes'])
    if args.action in ('shell','web','logs'):
        ssh.append('-t')
    ssh.append(alias)
    if args.action != 'shell':
        ssh.extend(['/usr/local/sbin/sa02m-recovery', args.action])
    os.execvp('ssh', ssh)


if __name__ == '__main__':
    try:
        main()
    except OSError as error:
        sys.exit('SA-02m USB: ' + str(error))
