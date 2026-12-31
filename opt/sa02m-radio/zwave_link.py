"""Framing for the Z-Wave Serial API. One request in flight, no implicit resend."""
import asyncio
from functools import reduce
from operator import xor

from network import Refusal

SOF = 0x01
ACK, NAK, CAN = b"\x06", b"\x15", b"\x18"


def packet(function, data=b"", *, response=False):
    body = bytes([len(data) + 3, int(response), function]) + data
    return bytes([SOF]) + body + bytes([reduce(xor, body, 0xFF)])


class Serial(asyncio.Protocol):
    """Keep ACK handling in the reader, including during controller callbacks."""

    def __init__(self, event, lost):
        self.event, self.lost = event, lost
        self.transport = self.ack = self.reply = self.pending = self.partial = None
        self.buffer = bytearray()
        self.closed = False

    def connection_made(self, transport):
        self.transport = transport

    def _flush_partial(self):
        if self.buffer:
            self.buffer.clear()
            self.transport.write(NAK)
        self.partial = None

    def data_received(self, data):
        if self.closed:
            return
        if self.partial:
            self.partial.cancel()
            self.partial = None
        self.buffer.extend(data)
        while self.buffer:
            if self.buffer[0] != SOF:
                token = bytes([self.buffer.pop(0)])
                if token in (ACK, NAK, CAN) and self.ack and not self.ack.done():
                    self.ack.set_result(token)
                continue
            if len(self.buffer) >= 2 and self.buffer[1] < 3:
                del self.buffer[:2]
                self.transport.write(NAK)
                continue
            if len(self.buffer) < 2 or len(self.buffer) < 2 + self.buffer[1]:
                self.partial = asyncio.get_running_loop().call_later(0.15, self._flush_partial)
                return
            end = 2 + self.buffer[1]
            frame = bytes(self.buffer[1:end])
            del self.buffer[:end]
            if reduce(xor, frame, 0xFF) or frame[1] not in (0, 1):
                self.transport.write(NAK)
                continue
            self.transport.write(ACK)
            if frame[1] == 0:
                self.event(frame[2], frame[3:-1])
            elif (self.reply and not self.reply.done() and frame[2] == self.pending
                  and self.ack.done() and self.ack.result() == ACK):
                self.reply.set_result(frame[3:-1])

    def close(self):
        if self.closed:
            return
        self.closed = True
        if self.partial:
            self.partial.cancel()
        for future in (self.ack, self.reply):
            if future and not future.done():
                future.set_result(None)
        if self.transport:
            self.transport.close()

    def connection_lost(self, exc):
        if not self.closed:
            self.close()
            self.lost()

    async def call(self, fn, data=b"", *, reply=True):
        if self.closed or not self.transport:
            raise Refusal("connection")
        if self.pending is not None:
            raise Refusal("busy")
        loop = asyncio.get_running_loop()
        self.pending = fn
        self.ack = loop.create_future()
        self.reply = loop.create_future() if reply else None
        try:
            self.transport.write(packet(fn, data))
            confirmation = await asyncio.wait_for(asyncio.shield(self.ack), 1.6)
            if confirmation != ACK:
                raise Refusal("busy" if confirmation == CAN else "connection")
            if reply:
                value = await asyncio.wait_for(asyncio.shield(self.reply), 4)
                if value is None:
                    raise Refusal("connection")
                return value
        except (TimeoutError, OSError, asyncio.CancelledError) as exc:
            # Responses have no request identifier. A late frame cannot safely
            # be attributed to a later request of the same function.
            self.connection_lost(exc)
            if isinstance(exc, asyncio.CancelledError):
                raise
            raise Refusal("timeout" if isinstance(exc, TimeoutError) else "connection") from None
        finally:
            self.pending = self.ack = self.reply = None
