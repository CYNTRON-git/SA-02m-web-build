#!/usr/bin/env python3
"""Exercise the production Thread parser with exact ot-ctl CRLF replies from QEMU."""
import argparse
import asyncio
from pathlib import Path
import re
import socket
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[3] / "opt/sa02m-radio"))
import thread_radio


def load(path):
    data = path.read_bytes()
    replies = {}
    for device, request, body in re.findall(
            rb"^--- ot-ctl -I (wpan[01]) ([a-z0-9 -]+) ---\n(.*?Done\r\n)\n",
            data, re.MULTILINE | re.DOTALL):
        replies.setdefault((device.decode(), request.decode()), []).append(body)
    return replies


class ReplayChannel(thread_radio.Channel):
    """Replace hardware opening only. All requests go through Channel.query."""

    def __init__(self, sock):
        super().__init__()
        self.sock = sock
        self.sock.setblocking(False)

    async def open(self, adapter):
        self.fd = self.sock.fileno()


async def serve(peer, transactions):
    peer.setblocking(False)
    loop = asyncio.get_running_loop()
    for expected, payload in transactions:
        request = b""
        while not request.endswith(b"\n") and len(request) <= 64:
            part = await loop.sock_recv(peer, 128)
            if not part:
                raise ValueError("Thread channel closed")
            request += part
        if request != expected.encode() + b"\n":
            raise ValueError("unexpected CLI command")
        await loop.sock_sendall(peer, payload)


async def exercise(replies, name):
    # Keep the two snapshots independent: leader with one neighbor, and a
    # disabled scanner whose wpan1 was already up when discovery was requested.
    scan = name == "wpan1"
    steps = [("version", 0)]
    if scan:
        steps.extend([("state", 0), ("ifconfig", 0), ("discover", -1)])
    else:
        state = replies[(name, "state")].index(b"leader\r\nDone\r\n")
        steps.extend([("state", state), ("channel", 0), ("networkname", 0),
                      ("neighbor table", -1)])
    transactions = [(cmd, replies[(name, cmd)][index]) for cmd, index in steps]
    sock, peer = socket.socketpair()
    with sock, peer:
        driver = thread_radio.Driver(lambda: None, lambda: None)
        driver.link = ReplayChannel(sock)
        service = asyncio.create_task(serve(peer, transactions))
        try:
            await driver.open({}, None)
            if scan:
                await driver.command({"action": "scan"})
            await service
            status = driver.status()
            rows = status["devices"]
            if len(rows) != 1 or rows[0].get("channel") != 15 or not rows[0].get("online"):
                raise ValueError("unexpected device count, channel or availability")
            if driver.version != "OPENTHREAD/48b630210ceb":
                raise ValueError("version mismatch")
            if scan:
                if rows[0]["name"] != "SA-QA" or rows[0]["model"] != "Thread":
                    raise ValueError("network missing")
            elif driver.role != "leader" or rows[0]["model"] not in ("Child", "Router"):
                raise ValueError("neighbor missing")
            print(f"THREAD_REPLAY_OK {name} {driver.role} {rows[0]['model']} channel=15")
        finally:
            service.cancel()
            await asyncio.gather(service, return_exceptions=True)
            await driver.close()


async def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("transcript", type=Path)
    frames = load(parser.parse_args().transcript)
    async with asyncio.timeout(12):
        for name in ("wpan0", "wpan1"):
            await exercise(frames, name)


if __name__ == "__main__":
    asyncio.run(main())
