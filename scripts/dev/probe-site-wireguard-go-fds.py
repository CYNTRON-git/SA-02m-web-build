#!/usr/bin/python3
"""Identify the FD and namespace behavior of an existing Linux wireguard-go binary."""
import argparse
import ctypes
import fcntl
import json
import os
from pathlib import Path
import socket
import stat
import struct
import subprocess
import sys

CLONE_NEWNET = 0x40000000
TUNSETIFF = 0x400454ca
IFNAME = 'sa-fdprobe'
UAPI = Path('/run/wireguard') / (IFNAME + '.sock')


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def netcall(function, *args):
    libc = ctypes.CDLL(None, use_errno=True)
    if getattr(libc, function)(*args) != 0:
        error = ctypes.get_errno()
        raise OSError(error, os.strerror(error))


def links():
    return {name for _, name in socket.if_nameindex()}


def routes():
    return subprocess.check_output(['ip', '-j', 'route', 'show', 'table', 'all'])


def tun():
    fd = os.open('/dev/net/tun', os.O_RDWR | os.O_CLOEXEC)
    try:
        # Noble wireguard-go normally requests IFF_TUN, including the PI header.
        fcntl.ioctl(fd, TUNSETIFF, struct.pack('16sH22x', IFNAME.encode(), 1))
    except BaseException:
        os.close(fd)
        raise
    return fd


def private_tun(underlay):
    netcall('unshare', CLONE_NEWNET)
    try:
        require(links() == {'lo'}, 'unexpected application network')
        result = tun()
        require(links() == {'lo', IFNAME}, 'TUN missing in its own network')
        return result, os.open('/proc/self/ns/net', os.O_RDONLY)
    finally:
        netcall('setns', underlay, CLONE_NEWNET)


def query(sock):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as client:
        client.settimeout(3)
        client.connect(str(sock))
        client.sendall(b'get=1\n\n')
        with client.makefile('rb') as output:
            reply = []
            for line in output:
                if line == b'\n':
                    break
                reply.append(line.rstrip())
        require(b'errno=0' in reply, 'UAPI GET failed')


def trial(binary, underlay, foreign_tun, canonical_path):
    sock_path = UAPI if canonical_path else UAPI.with_suffix('.other')
    routes_before = routes()
    fd, foreign_net = private_tun(underlay) if foreign_tun else (tun(), None)
    try:
        require((IFNAME in links()) != foreign_tun, 'unexpected TUN visibility')
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as listener:
            listener.bind(str(sock_path))
            listener.listen(4)
            require(stat.S_IMODE(sock_path.stat().st_mode) & 0o077 == 0, 'exposed UAPI')
            environment = {'WG_TUN_FD': str(fd), 'WG_UAPI_FD': str(listener.fileno()),
                           'LOG_LEVEL': 'error', 'PATH': os.defpath}
            process = subprocess.Popen([binary, '-f', IFNAME], env=environment,
                                       pass_fds=(fd, listener.fileno()), stdin=subprocess.DEVNULL,
                                       stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
            try:
                if not foreign_tun and canonical_path:
                    query(sock_path)
                    require(process.poll() is None, 'provider exited after successful UAPI query')
                    return 'UAPI GET errno=0'
                try:
                    diagnostic, _ = process.communicate(timeout=3)
                except subprocess.TimeoutExpired:
                    query(sock_path)
                    return 'UAPI GET errno=0'
                require(process.returncode != 0, 'provider exited unexpectedly with success')
                if foreign_tun and 'Failed to create TUN device' in diagnostic and 'no such device' in diagnostic:
                    return 'TUN rejected: ENODEV'
                if not canonical_path and 'uapi' in diagnostic.lower() and 'no such file or directory' in diagnostic:
                    return 'UAPI rejected: ENOENT'
                raise RuntimeError('unexpected diagnostic from unconfigured provider: ' + diagnostic.strip())
            finally:
                if process.poll() is None:
                    process.terminate()
                    try:
                        process.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        process.kill()
                        process.wait()
                process.stdout.close()
    finally:
        os.close(fd)
        if foreign_net is not None:
            os.close(foreign_net)
        sock_path.unlink(missing_ok=True)
        require(links() == {'lo'} and routes() == routes_before, 'unexpected surviving interface or route')


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('binary', type=Path)
    parser.add_argument('--inside', action='store_true', help=argparse.SUPPRESS)
    args = parser.parse_args()
    binary = args.binary.resolve(strict=True)
    if not args.inside:
        os.execvp('unshare', ['unshare', '--mount', '--net', '--propagation', 'private', '--',
                              sys.executable, str(Path(__file__).resolve()), '--inside', str(binary)])
    for kind in ('net', 'mnt'):
        require(os.stat('/proc/self/ns/' + kind).st_ino != os.stat('/proc/1/ns/' + kind).st_ino,
                'private ' + kind + ' namespace required')
    require(links() == {'lo'}, 'disconnected disposable network required')
    os.umask(0o077)
    subprocess.run(['mount', '-t', 'tmpfs', '-o', 'mode=0755,nosuid,nodev,noexec', 'tmpfs', '/run'], check=True)
    UAPI.parent.mkdir(mode=0o700)
    underlay = os.open('/proc/self/ns/net', os.O_RDONLY)
    try:
        result = []
        for _ in range(2):
            result.append({
                'same_netns_preopened_fds': trial(binary, underlay, False, True),
                'separate_netns_preopened_tun': trial(binary, underlay, True, True),
                'noncanonical_preopened_listener': trial(binary, underlay, False, False),
            })
        require(result[0] == result[1], 'restart behavior changed')
        print(json.dumps({'rounds': result, 'clean_teardown': True, 'external_routes': 0,
                          'private_keys_created': 0, 'kernel': os.uname().release}, indent=2))
    finally:
        os.close(underlay)


if __name__ == '__main__':
    main()
