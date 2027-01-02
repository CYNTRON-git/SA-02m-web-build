#!/usr/bin/env python3
"""Lab-only PMG24 XMODEM + Spinel test on a fresh PTY. No serial port argument."""
import argparse
import asyncio
from binascii import crc_hqx
import os
from pathlib import Path
import pty
import sys
import tty


MENU = (b"\r\nGecko Bootloader v2.02.01\r\n1. upload gbl\r\n2. run\r\n"
        b"3. ebl info\r\nBL > ")


class Emulator:
    def __init__(self, fd, image):
        self.fd = fd
        self.image = image + b"\xff" * (-len(image) % 128)
        self.buf = bytearray()
        self.mode = "menu"
        self.blocks = self.uploads = self.naks = self.queries = self.infos = 0
        self.failed = None

    def process(self):
        from aiospinel import HDLCLiteFrame, SpinelFrame, CommandID, PropertyID
        self.buf.extend(os.read(self.fd, 4096))
        while self.buf:
            if self.mode == "menu":
                key = self.buf.pop(0)
                if key == 51:
                    self.infos += 1
                    os.write(self.fd, MENU)
                elif key == 49:
                    self.mode = "data"
                    self.uploads += 1
                    os.write(self.fd, b"C")
                elif key == 50:
                    self.mode = "spinel"
                else:
                    assert key == 10, key
            elif self.mode == "data":
                if self.buf[0] == 4:
                    self.buf.pop(0)
                    assert self.blocks * 128 == len(self.image)
                    os.write(self.fd, b"\x06\r\nSerial upload complete\r\n" + MENU)
                    self.mode = "menu"
                    continue
                if len(self.buf) < 133:
                    return
                frame = bytes(self.buf[:133])
                del self.buf[:133]
                num = (self.blocks + 1) % 256
                assert frame[:3] == bytes((1, num, 255 - num))
                assert frame[3:-2] == self.image[self.blocks * 128:(self.blocks + 1) * 128]
                assert crc_hqx(frame[3:-2], 0) == int.from_bytes(frame[-2:], "big")
                if self.blocks == 255 and not self.naks:
                    self.naks += 1
                    os.write(self.fd, b"\x15")
                else:
                    self.blocks += 1
                    os.write(self.fd, b"\x06")
            elif self.mode == "spinel":
                assert self.buf[0] == 0x7e
                if self.buf.count(0x7e) < 2:
                    return
                end = self.buf.index(0x7e, 1) + 1
                frame = SpinelFrame.from_bytes(HDLCLiteFrame.from_bytes(self.buf[:end]).data)
                del self.buf[:end]
                assert frame.command_id == CommandID.PROP_VALUE_GET, frame
                assert frame.data == PropertyID.NCP_VERSION.serialize()
                reply = SpinelFrame(frame.header, CommandID.PROP_VALUE_IS,
                                    frame.data + b"SL-OPENTHREAD/2.4.4.0_GitHub-7074a43e4; EFR32\x00")
                self.queries += 1
                os.write(self.fd, HDLCLiteFrame(reply.serialize()).serialize())

    def ready(self):
        try:
            self.process()
        except Exception as exc:
            self.failed = exc
            asyncio.get_running_loop().remove_reader(self.fd)
            os.close(self.fd)


async def check(image, phase=None):
    import pmg24
    import pmg24_worker
    row = pmg24.identify(image)
    assert row["role"] == "thread" and row["version"] == "2.4.4"
    target, parsed = pmg24_worker._parse(image, row["sha256"])
    master, slave = pty.openpty()
    tty.setraw(slave)
    port = os.ttyname(slave)
    device = Emulator(master, image)
    loop = asyncio.get_running_loop()
    loop.add_reader(master, device.ready)
    def guard():
        if device.failed is not None:
            raise device.failed
        # First menu is discovery, second confirms bootloader, third is
        # the fresh probe in flash_firmware and fourth the upload menu.
        if ((phase == "probe" and device.infos >= 3) or
                (phase == "menu" and device.infos >= 4) or
                (phase == "blocks" and device.blocks >= 5) or
                (phase == "nak" and device.naks)):
            raise pmg24.Error("changed")
    try:
        if hasattr(os, "O_PATH"):
            pinned = os.open(port, os.O_PATH | os.O_NOFOLLOW)
            port = f"/proc/self/fd/{pinned}"
        try:
            result = await pmg24_worker._job(port, guard, None, target, parsed)
        except pmg24.Error as exc:
            assert phase and exc.code == "changed", str(exc)
            blocks, uploads = {"probe": (0,0), "menu": (0,0), "blocks": (5,1), "nak": (255,1)}[phase]
            assert device.blocks == blocks and device.uploads == uploads and not device.queries
            print("PASS changed identity", phase, "uploads", device.uploads, "blocks", device.blocks)
            return
        finally:
            if hasattr(os, "O_PATH"):
                os.close(pinned)
            if device.failed is not None:
                raise device.failed
        assert phase is None, phase
        assert result == {"role": "thread", "version": "2.4.4.0", "baud": target["baud"]}, result
        assert device.queries == device.uploads == device.naks == 1
        print("PASS Gecko menu, GBL bytes, block CRC, NAK and 8-bit rollover, reboot, Spinel readback",
              result, device.blocks, "blocks")
    finally:
        loop.remove_reader(master)
        os.close(slave)
        if device.failed is None:
            os.close(master)


if __name__ == "__main__":
    if not __debug__:
        raise SystemExit("Do not disable assertions")
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source", type=Path, required=True)
    cli.add_argument("image", type=Path)
    cli.add_argument("--guards", action="store_true", help="Also simulate four USB identity changes")
    args = cli.parse_args()
    sys.path[:0] = [str(args.source), str(args.source / "pmg24-vendor"), str(args.source / "vendor")]
    blob = args.image.read_bytes()
    for stage in ([None, "probe", "menu", "blocks", "nak"] if args.guards else [None]):
        asyncio.run(asyncio.wait_for(check(blob, stage), 120))
