"""Single-job PMG24 serial worker. The only inputs are a USB ticket and admitted GBL bytes."""
import asyncio
import contextlib
import errno
import json
import logging
import os
from pathlib import Path
import re
import stat
import sys

if __name__ == "__main__":
    base = Path(__file__).resolve().parent
    sys.path[:0] = [str(base), str(base / "pmg24-vendor"), str(base / "vendor")]

import pmg24
from pmg24 import Error

# Bootloader identification must not start a resident application. An ASH
# handshake is active and may restart the Zigbee stack, so the owner is stopped
# first. Never call this search from hotplug, a timer, or a status operation.
METHODS = (("bootloader", 115200), ("ember", 115200), ("thread", 460800),
           ("thread", 115200), ("multipan", 115200), ("router", 115200),
           ("ember", 460800), ("ember", 921600), ("thread", 921600),
           ("multipan", 460800), ("multipan", 921600),
           ("ember", 230400), ("thread", 230400), ("multipan", 230400))


def _version(value):
    # e.g. 7.4.5.0 build 0, SL-OPENTHREAD/2.4.4.0_GitHub-…, 2.00.01.
    match = re.match(r"^(?:SL-OPENTHREAD/|[vV])?([0-9]{1,6}(?:\.[0-9]{1,6}){1,3})(?=$|[ _;,-])",
                     value[:200]) if isinstance(value, str) else None
    if not match:
        raise Error("unrecognized")
    return ".".join(str(int(n)) for n in match[1].split("."))


def _verified(reading, target):
    if (reading["role"] != target["role"] or reading["baud"] != target["baud"]
            or reading["version"].split(".")[:3] != target["version"].split(".")):
        raise Error("verify")
    return reading


def _same_tty(ticket):
    # O_PATH keeps the original inode alive, but a character driver's device
    # number can be reused. Revalidate the live node on every XMODEM send.
    try:
        info = os.lstat(ticket["path"])
    except OSError:
        raise Error("changed") from None
    if (not stat.S_ISCHR(info.st_mode) or
            (info.st_ino, info.st_rdev) != (ticket["inode"], ticket["rdev"])):
        raise Error("changed")


class _BoundTransfer:
    """Guard the serial session inside the pinned upstream Gecko protocol."""
    async def upload_firmware(self, *args, **kwargs):
        self.verify_radio()  # the preceding asynchronous probe may be stale
        return await super().upload_firmware(*args, **kwargs)

    def send_data(self, data):
        # Gecko re-reads its menu inside upload_firmware. Bind again before
        # choosing upload, as well as before the later run-firmware command.
        if data in (b"\n", b"1", b"2", b"3"):
            self.verify_radio()
        return super().send_data(data)

    def _xmodem_send_chunk_or_eot(self):
        # Upstream invokes this from ACK, NAK and timeout callbacks. Merely
        # raising there would log an error and leave the uploader waiting.
        try:
            self.verify_frame()
        except Exception:
            self._xmodem_abort(Error("changed"))
            return
        super()._xmodem_send_chunk_or_eot()


def _backend(guard=None, frame_guard=None):
    # Dedicated serial-only process. Make the optional upstream GPIO import fail
    # closed even where the distribution ships a gpiod ABI without gpiod.chip.
    sys.modules["gpiod"] = None
    import aiospinel
    import bellows.ezsp
    import zigpy.config
    from bellows.zigbee.application import ControllerApplication
    from universal_silabs_flasher.flasher import Flasher
    from universal_silabs_flasher.const import ApplicationType
    from universal_silabs_flasher.common import connect_protocol
    from universal_silabs_flasher.gecko_bootloader import GeckoBootloaderProtocol

    # A change in the XMODEM API requires reviewing the send/abort hooks first.
    if not all(callable(getattr(GeckoBootloaderProtocol, name, None)) for name in
               ("_xmodem_send_chunk_or_eot", "_xmodem_abort", "send_data", "upload_firmware")):
        raise Error("unavailable")

    class Gecko(_BoundTransfer, GeckoBootloaderProtocol):
        verify_radio = staticmethod(guard)
        verify_frame = staticmethod(frame_guard)

    types = {"ember": ApplicationType.EZSP, "thread": ApplicationType.SPINEL,
             "router": ApplicationType.ROUTER, "multipan": ApplicationType.CPC,
             "bootloader": ApplicationType.GECKO_BOOTLOADER}

    class Serial(Flasher):
        @contextlib.asynccontextmanager
        async def _connect_gecko_bootloader(self, baudrate):
            async with connect_protocol(self._device, baudrate, Gecko) as peer:
                guard()  # after every reopen, before sending even an info request
                yield peer

        @contextlib.asynccontextmanager
        async def _connect_ezsp(self, baudrate):
            # bellows startup includes retries. A cancelled connect must close
            # the UART before trying another baud rate, even before the yield.
            device = zigpy.config.CONF_DEVICE
            cfg = ControllerApplication.SCHEMA({device: {
                zigpy.config.CONF_DEVICE_PATH: self._device,
                zigpy.config.CONF_DEVICE_BAUDRATE: baudrate,
            }})
            api = bellows.ezsp.EZSP(cfg[device])
            try:
                await api.connect(use_thread=False)
                yield api
            finally:
                await api.disconnect()

        async def inspect(self, role, rate):
            if role == "thread":
                # The upstream default Spinel probe sends RESET. A read of
                # NCP_VERSION suffices here and preserves the existing dataset.
                async with self._connect_spinel(rate) as app:
                    raw = await app.get_property(aiospinel.PropertyID.NCP_VERSION)
                    value = raw.rstrip(b"\x00").decode("ascii")
                    if not value.startswith("SL-OPENTHREAD/"):
                        raise Error("unsupported")
            elif role == "multipan":
                async with self._connect_cpc(rate) as app:
                    # The secondary may advertise its Thread stack version.
                    value = (await app.get_cpc_version()).orig_version
            else:
                if role == "bootloader":
                    result = await self.probe_gecko_bootloader(baudrate=rate, run_firmware=False)
                elif role == "ember":
                    result = await self.probe_ezsp(baudrate=rate)
                else:
                    result = await self.probe_router(baudrate=rate)
                value = result.version.orig_version if result.version is not None else ""
            self.app_type, self.app_baudrate = types[role], rate
            return dict(role=role, version=_version(value), baud=rate)

    return Serial


def _parse(image, expected):
    from pygbl import GBL3Image, parse_firmware_image
    target = pmg24.identify(image)
    if target["sha256"] != expected:
        raise Error("image")
    try:
        firmware = parse_firmware_image(image, validate=True)
        if not isinstance(firmware, GBL3Image) or firmware.serialize() != image:
            raise Error("image")
    except Exception:
        raise Error("image") from None
    return target, firmware


def _check(ticket):
    if pmg24._binding(ticket["path"]) != ticket:
        raise Error("changed")


async def _detect(app, guard, only=None):
    methods = METHODS if only is None else [(only["role"], only["baud"])]
    for role, rate in methods:
        guard()
        try:
            async with asyncio.timeout(5 if role == "ember" else 3):
                result = await app.inspect(role, rate)
        except TimeoutError:
            continue
        except OSError as err:
            raise Error("busy" if err.errno in (errno.EBUSY, errno.EAGAIN) else "connection") from None
        guard()
        return result
    raise Error("unrecognized")


async def _job(device, guard, before, target=None, firmware=None, *, frame_guard=None):
    # The generic flasher has no GPIO or pin reset targets. Entering Gecko is
    # reserved for an explicitly confirmed flash of this exact image only.
    serial = _backend(guard, frame_guard or guard)
    app = serial(device=device)
    current = await _detect(app, guard, before)
    if before and before != current:
        raise Error("changed")
    if not target:
        return current
    guard()
    try:
        if current["role"] == "router":
            # SONOFF routers need not expose a bootloader CLI command. Use
            # the PMG24's documented USB modem-pin reset sequence.
            app = serial(device=device, bootloader_reset="rts_dtr")
        async with asyncio.timeout(20):
            await app.enter_bootloader()
    except Error:
        raise
    except Exception:
        raise Error("bootloader") from None
    guard()
    try:
        # One transport session covers the entire transfer. A dropped serial fd
        # must fail, never reopen, retry the whole write or choose a new port.
        async with asyncio.timeout(165):
            await app.flash_firmware(firmware, run_firmware=True)
    except Error:
        raise
    except Exception:
        raise Error("write") from None
    guard()
    await asyncio.sleep(2)
    try:
        for attempt in range(2):
            try:
                actual = await _detect(serial(device=device), guard, target)
                return _verified(actual, target)
            except Error as exc:
                if attempt or exc.code != "unrecognized":
                    raise
                await asyncio.sleep(1)
    except Exception as exc:
        if isinstance(exc, Error) and exc.code in ("changed", "identity"):
            raise
        raise Error("verify") from None


async def run(header, image):
    ticket = header["ticket"]
    expected = header["expected"]
    before = header["before"]
    if before is not None:
        before = pmg24._reading(before)
    if not pmg24.available():
        raise Error("unavailable")
    if expected is None:
        if image or before:
            raise Error("invalid")
        target = firmware = None
    else:
        target, firmware = _parse(image, expected)
    _check(ticket)
    # Pin the tty inode without opening the serial driver here. Each upstream
    # open follows the pinned descriptor, never a freshly assigned ttyUSBn.
    fd = os.open(ticket["path"], os.O_CLOEXEC | os.O_PATH | os.O_NOFOLLOW)
    try:
        held = os.fstat(fd)
        if held.st_ino != ticket["inode"] or held.st_rdev != ticket["rdev"]:
            raise Error("changed")
        result = await _job(f"/proc/self/fd/{fd}", lambda: _check(ticket), before, target, firmware,
                            frame_guard=lambda: _same_tty(ticket))
        _check(ticket)
        return result
    finally:
        os.close(fd)


def main():
    logging.disable(logging.CRITICAL)
    try:
        if sys.argv[1:] == ["--verify"]:
            import pygbl
            _backend()
            if not pmg24.available() or not callable(pygbl.parse_firmware_image):
                raise Error("unavailable")
            result = {"images": len(pmg24.catalog())}
        elif not sys.argv[1:]:
            raw = sys.stdin.buffer.readline(2049)
            if len(raw) > 2048 or not raw.endswith(b"\n"):
                raise Error("invalid")
            header = json.loads(raw)
            result = asyncio.run(run(header, sys.stdin.buffer.read(pmg24.MAX_IMAGE + 1)))
        else:
            raise Error("invalid")
        return dict(ok=True, **result)
    except Error as err:
        return dict(ok=False, error=err.code)
    except ImportError:
        return dict(ok=False, error="unavailable")
    except Exception:
        return dict(ok=False, error="connection")


if __name__ == "__main__":
    reply = main()
    print(json.dumps(reply, separators=(",", ":")))
    sys.exit(0 if reply.get("ok") or not sys.argv[1:] else 1)
