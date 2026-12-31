"""Local Z-Wave JS Server transport. No discovery, proxy environment, credentials or raw wire logs."""
import asyncio
import contextlib
import json
from pathlib import Path

from network import Refusal

SCHEMA = 53
MAX_BYTES = 4 * 1024 * 1024


def check(valid, why="mismatch"):
    if not valid:
        raise Refusal(why)


def unique(items):
    result = dict(items)
    if len(result) != len(items):
        raise ValueError("duplicate field")
    return result


def peer_matches(lines, port, local_port, uid):
    """Match the local server's accepted connection, not a reusable listening port."""
    server = f"0100007F:{port:04X}"
    client = f"0100007F:{local_port:04X}"
    for line in lines:
        parts = line.split()
        if len(parts) >= 10 and parts[1:4] == [server, client, "01"]:
            return parts[7] == str(uid) and parts[9].isdecimal() and int(parts[9]) > 0
    return False


def peer(ws, port, uid):
    endpoint = ws.get_extra_info("peername")
    ours = ws.get_extra_info("sockname")
    check(endpoint == ("127.0.0.1", port) and ours and ours[0] == "127.0.0.1", "identity")
    with Path("/proc/net/tcp").open("rt", encoding="ascii") as stream:
        check(peer_matches(stream, port, ours[1], uid), "identity")


async def reject_redirect(*_):
    raise Refusal("identity")


class Client:
    def __init__(self):
        self.http = self.ws = self.task = None
        self.pending = {}
        self.closing = False
        self.sequence = 0

    async def connect(self, settings, event, lost):
        import aiohttp

        trace = aiohttp.TraceConfig()
        trace.on_request_redirect.append(reject_redirect)
        self.http = aiohttp.ClientSession(cookie_jar=aiohttp.DummyCookieJar(), trust_env=False,
                                          trace_configs=[trace], timeout=aiohttp.ClientTimeout(total=6))
        try:
            port = settings["port"]
            self.ws = await asyncio.wait_for(self.http.ws_connect(
                f"ws://127.0.0.1:{port}/", heartbeat=15, compress=0, max_msg_size=MAX_BYTES), 7)
            await asyncio.to_thread(peer, self.ws, port, settings["peer_uid"])
            hello = await asyncio.wait_for(self._recv(), 5)
            check(hello.get("type") == "version" and
                  type(hello.get("homeId")) is int and hello["homeId"] == settings["home_id"], "identity")
            check(hello.get("minSchemaVersion", SCHEMA+1) <= SCHEMA <= hello.get("maxSchemaVersion", -1),
                  "unsupported")
            self.task = asyncio.create_task(self._run(event, lost))
            await self.call("initialize", schemaVersion=SCHEMA)
            initial = await self.call("start_listening")
            return initial["state"]
        except BaseException:
            await self.close()
            raise

    async def _recv(self):
        raw = await self.ws.receive_str()
        item = json.loads(raw, object_pairs_hook=unique)
        check(isinstance(item, dict))
        return item

    async def _run(self, event, lost):
        try:
            while not self.closing:
                entry = await self._recv()
                if entry.get("type") == "event":
                    event(entry["event"])
                elif entry.get("type") == "result":
                    future = self.pending.get(entry.get("messageId"))
                    if future is None or future.done():
                        continue
                    if entry.get("success") is True and type(entry.get("result")) is dict:
                        future.set_result(entry["result"])
                    else:
                        future.set_exception(Refusal("failed"))
        except Exception:
            # A server error may contain private payload data. Never forward it.
            pass
        finally:
            for pending in tuple(self.pending.values()):
                if not pending.done():
                    pending.set_exception(Refusal("connection"))
            if not self.closing:
                lost()

    async def call(self, operation, **body):
        check(self.task and not self.task.done() and not self.closing, "offline")
        self.sequence += 1
        request_id = str(self.sequence)
        result = self.pending[request_id] = asyncio.get_running_loop().create_future()
        try:
            async with asyncio.timeout(6):
                await self.ws.send_json(dict(command=operation, messageId=request_id, **body))
                return await result
        finally:
            self.pending.pop(request_id, None)

    async def close(self):
        self.closing = True
        if self.task:
            self.task.cancel()
            await asyncio.gather(self.task, return_exceptions=True)
        if self.ws:
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self.ws.close(), 2)
        if self.http:
            await self.http.close()
