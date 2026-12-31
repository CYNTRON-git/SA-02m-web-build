"""Isolate the Nordic ZBOSS zigpy 1.x backend from the default zigpy 2.x process."""
import asyncio
import contextlib
import json
import logging
from pathlib import Path
import sys
from types import ModuleType

HERE = Path(__file__).resolve().parent
if __name__ == "__main__":
    sys.path[:0] = [str(HERE), str(HERE / "vendor")]

from network import Network, Refusal


class Remote:
    def __init__(self, changed, lost):
        self.changed, self.lost = changed, lost
        self.process = self.reader = self.reply = None
        self.devices, self.interviews, self.added = {}, [], []
        self.closed = False
        self.ready = False
        self.app = self

    async def open(self, adapter, directory, channel):
        self.process = await asyncio.create_subprocess_exec(
            sys.executable, "-IBu", str(Path(__file__).resolve()),
            stdin=asyncio.subprocess.PIPE, stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL, limit=2**21)
        self.reader = asyncio.create_task(self.receive())
        result = await self.command({"adapter": adapter, "directory": str(directory), "channel": channel})
        self.ready = True
        if self.reader.done():
            raise Refusal("connection")
        return result["channel"]

    async def receive(self):
        try:
            while line := await self.process.stdout.readline():
                update = json.loads(line)
                if "devices" in update:
                    self.devices = {d["id"]: d for d in update["devices"]}
                    self.interviews, self.added = update["interviews"], update["added"]
                    self.changed()
                if "ok" in update and self.reply and not self.reply.done():
                    self.reply.set_result(update)
        except (OSError, KeyError, ValueError, TypeError):
            pass
        finally:
            if self.reply and not self.reply.done():
                self.reply.set_result({"ok": False, "error": "connection"})
            if self.ready and not self.closed:
                self.lost()

    async def command(self, body):
        if self.reply or not self.process or self.reader.done():
            raise Refusal("busy")
        self.reply = asyncio.get_running_loop().create_future()
        try:
            self.process.stdin.write(json.dumps(body).encode() + b"\n")
            await self.process.stdin.drain()
            reply = await self.reply
            if not reply["ok"]:
                raise Refusal(reply["error"])
            return reply
        except asyncio.CancelledError:
            # A late reply must never be paired with another request.
            self.lost()
            self.closed = True
            raise
        finally:
            self.reply = None

    async def permit(self, seconds):
        await self.command({"action": "join", "seconds": seconds})

    async def close(self):
        self.closed = True
        if not self.process:
            return
        self.process.stdin.close()
        try:
            await asyncio.wait_for(self.process.wait(), 8)
        except TimeoutError:
            with contextlib.suppress(ProcessLookupError):
                self.process.kill()
            await self.process.wait()
        await asyncio.gather(self.reader, return_exceptions=True)


def send(**fields):
    print(json.dumps(fields, ensure_ascii=False, allow_nan=False, separators=(",", ":")), flush=True)


def load():
    # service prepends the ordinary vendor directory on import. Load the isolated
    # pins afterwards, before either zigpy or the database backend is imported.
    from service import Radio, validate
    sys.path.insert(0, str(HERE / "vendor" / "zboss"))
    # The pinned upstream logger opens a shared /tmp file on import and
    # records raw UART frames. Provide a disabled sink in this process only,
    # including the installer self-test. Neither path may create a frame log.
    logger = ModuleType("zigpy_zboss.logger")
    logger.SERIAL_LOGGER = logging.getLogger("sa02m-radio.private-serial")
    logger.SERIAL_LOGGER.disabled = True
    logger.SERIAL_LOGGER.propagate = False
    sys.modules[logger.__name__] = logger
    from zigpy_zboss.zigbee.application import ControllerApplication
    from zigpy_zboss.uart import SERIAL_LOGGER
    if SERIAL_LOGGER is not logger.SERIAL_LOGGER or not SERIAL_LOGGER.disabled:
        raise ImportError("unexpected serial logger")
    return Radio, validate, ControllerApplication


async def worker():
    stream = asyncio.StreamReader(limit=4096)
    await asyncio.get_running_loop().connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stream), sys.stdin)
    init = json.loads(await stream.readline())
    adapter = init["adapter"]
    if adapter["stack"] != "zboss":
        raise Refusal("mismatch")
    Radio, validate, _ = load()
    radio = Radio(directory=Path(init["directory"]))
    radio.selected = adapter["id"]
    radio.port = adapter
    radio.network = Network(radio.changed, radio.lost)
    try:
        channel = await radio.network.open(adapter, radio.directory, init["channel"])
        radio.state = "online"
        send(ok=True, channel=channel)
        incoming = asyncio.create_task(stream.readline())
        radio.changed()
        while not radio.failed:
            if radio.dirty.is_set():
                radio.dirty.clear()
                send(devices=[p.snapshot("") for p in radio.network.points.values()],
                     added=sorted(radio.network.added), interviews=list(radio.network.interviews))
            if not (await asyncio.wait({incoming}, timeout=.15))[0]:
                continue
            line = incoming.result()
            if not line:
                break
            req = json.loads(line)
            try:
                action = validate(req)
                if action in ("start", "form", "stop", "rename"):
                    raise Refusal("denied")
                await asyncio.wait_for(radio.change(action, req), 16)
                radio.changed()
                send(ok=True)
            except Refusal as exc:
                send(ok=False, error=str(exc))
            except Exception:
                send(ok=False, error="failed")
            incoming = asyncio.create_task(stream.readline())
    finally:
        await radio.network.close()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    try:
        if sys.argv[1:] == ["--verify"]:
            _, _, cls = load()
            probe = cls({"device": {"path": "/dev/null"}})
            send(ok=True, backend=type(probe).__module__)
        else:
            asyncio.run(worker())
    except Refusal as exc:
        send(ok=False, error=str(exc))
    except ImportError:
        send(ok=False, error="dependencies")
    except Exception:
        send(ok=False, error="connection")
