"""Narrow local client for OHF Matter Server. No TCP listener or fabric secrets."""
import asyncio
from contextlib import suppress
from datetime import datetime
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import stat
import struct

from network import Refusal

CONFIG = Path("/etc/sa02m-matter.json")
SOCKET = Path("/run/sa02m-matter.sock")
OWNER = 0
MAX_ENDPOINTS = 32
MAX_UNICAST = 0xFFFFFFEFFFFFFFFF


def require(ok, reason="mismatch"):
    if not ok:
        raise Refusal(reason)


def unique(pairs):
    data = dict(pairs)
    require(len(data) == len(pairs))
    return data


def loads(payload):
    return json.loads(payload, object_pairs_hook=unique)


def number(text, limit):
    require(type(text) is str and re.fullmatch("[1-9][0-9]{0,19}", text) and int(text) <= limit)
    return int(text)


# Matter 1.6, Bridged Device Basic Information 0x0039. The UniqueID is
# fixed for the device while an endpoint number can be reused by the bridge.
CHILD_ID = "57/18"
REACHABLE = "57/17"


def valid_child_id(uid):
    return (type(uid) is str and uid and uid == uid.strip() and uid.isprintable()
            and len(uid.encode("utf-8")) <= 32)


def bridge_bindings(attrs):
    """Reject ambiguous child identities even on endpoints absent from our policy."""
    bindings = {}
    for path, uid in attrs.items():
        if (type(path) is not str or not re.fullmatch(r"[1-9][0-9]{0,4}/57/18", path)
                or not valid_child_id(uid)):
            continue
        ep = int(path.split("/")[0])
        if ep < 65535:
            bindings[uid] = ep if uid not in bindings else None
    return bindings


def policy(doc):
    require(type(doc) is dict and doc.keys() == {"compressed_fabric_id", "endpoints"})
    fabric = number(doc["compressed_fabric_id"], (1 << 64) - 1)
    entries = doc["endpoints"]
    require(type(entries) is list and len(entries) <= MAX_ENDPOINTS)
    rules = {}
    children = set()
    nodes = {}
    fields = {"node", "endpoint", "commissioned", "write"}
    for entry in entries:
        require(type(entry) is dict and entry.keys() in (fields, fields | {"bridged_unique_id"}))
        node = number(entry["node"], MAX_UNICAST)
        endpoint, stamp, write = entry["endpoint"], entry["commissioned"], entry["write"]
        require(type(endpoint) is int and 1 <= endpoint < 65535 and type(write) is bool)
        require(type(stamp) is str and 19 <= len(stamp) <= 40 and "T" in stamp)
        try:
            datetime.fromisoformat(stamp)
        except ValueError:
            raise Refusal("mismatch") from None
        require((node, endpoint) not in rules)
        bridged = "bridged_unique_id" in entry
        require(nodes.setdefault(node, (stamp, bridged)) == (stamp, bridged))
        if bridged:
            uid = entry["bridged_unique_id"]
            require(not write and valid_child_id(uid) and uid not in children)
            children.add(uid)
            rules[node, endpoint] = (stamp, False, uid)
        else:
            rules[node, endpoint] = (stamp, write)
    return fabric, rules


def configuration():
    with os.fdopen(os.open(CONFIG, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb") as f:
        info = os.fstat(f.fileno())
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_uid == OWNER
                and not info.st_mode & 0o022 and info.st_size <= 16384)
        payload = f.read(16385)
    require(len(payload) <= 16384)
    fabric, rules = policy(loads(payload.decode()))
    return fabric, rules, hashlib.sha256(payload).hexdigest()


def profile():
    """Visible only when a local administrator created the allowlist."""
    issue, generation = "", "1"
    try:
        fabric, _rules, digest = configuration()
        identity = str(fabric)
        generation = str(1 + int(digest[:8], 16) % 99999)
    except FileNotFoundError:
        return None
    except (OSError, ValueError, Refusal, RecursionError):
        identity, issue = "invalid", "mismatch"
    key = hashlib.sha256(("matter/" + identity).encode()).hexdigest()[:16]
    return dict(id=key, unit=key, resource=key, interface=0, port="local", generation=generation,
                name="Matter Server", protocol="matter", variant="matter", driver="OHF · Unix",
                stack="matter", issue=issue, confirm=True, persistent=True)


def verify_peer(ws):
    # The client runs on Linux, where SO_PEERCRED identifies the owner of the
    # connected stream. Requiring UID 0 excludes an untrusted local forward.
    if not hasattr(socket, "SO_PEERCRED"):
        raise Refusal("dependencies")
    peer = ws.get_extra_info("socket")
    require(peer and peer.family == socket.AF_UNIX, "identity")
    pid, uid, _ = struct.unpack("3i", peer.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))
    require(uid == OWNER and pid > 0, "identity")


def socket_identity():
    info = SOCKET.lstat()
    require(stat.S_ISSOCK(info.st_mode) and info.st_uid == OWNER and
            not info.st_mode & 0o007 and info.st_nlink == 1, "identity")
    return info.st_dev, info.st_ino, info.st_ctime_ns


class Link:
    def __init__(self, event, lost):
        self.event, self.lost = event, lost
        self.session = self.ws = self.reader = None
        self.pending = {}
        self.sequence = 0
        self.closing = False

    async def open(self, fabric):
        import aiohttp
        try:
            self.identity = socket_identity()
            self.session = aiohttp.ClientSession(connector=aiohttp.UnixConnector(path=str(SOCKET)),
                                                 trust_env=False, cookie_jar=aiohttp.DummyCookieJar())
            async with asyncio.timeout(6):
                self.ws = await self.session.ws_connect(
                    "http://localhost/ws", max_msg_size=2 * 1024 * 1024, heartbeat=20)
                verify_peer(self.ws)
                require(socket_identity() == self.identity, "identity")
                greeting = await self.ws.receive_json(loads=loads)
            require(isinstance(greeting, dict))
            version = greeting.get("schema_version")
            minimum = greeting.get("min_supported_schema_version")
            sdk = greeting.get("sdk_version")
            require(type(version) is int and 14 <= version <= 15
                    and type(minimum) is int and 0 < minimum <= version
                    and type(sdk) is str and "matter.js/" in sdk, "unsupported")
            self.fabric = greeting.get("compressed_fabric_id")
            require(type(self.fabric) is int and 0 < self.fabric < 2**64 and
                    (fabric is None or self.fabric == fabric), "identity")
            self.schema = version
            self.reader = asyncio.create_task(self._listen())
        except BaseException as exc:
            await self.close()
            if isinstance(exc, (Refusal, asyncio.CancelledError)):
                raise
            if isinstance(exc, FileNotFoundError):
                raise Refusal("dependencies") from None
            raise Refusal("connection") from None

    async def _listen(self):
        try:
            while not self.closing:
                msg = await self.ws.receive_json(loads=loads)
                require(type(msg) is dict)
                if "event" in msg:
                    self.event(msg["event"], msg.get("data"))
                    continue
                token = msg.get("message_id")
                require(type(token) is str)
                response = self.pending.get(token)
                if response and not response.done():
                    # Never relay 'details' or arbitrary remote text to the UI.
                    if "error_code" in msg or "result" not in msg:
                        response.set_exception(Refusal("failed"))
                    else:
                        response.set_result(msg["result"])
        except Exception:
            pass
        finally:
            for future in self.pending.values():
                if not future.done():
                    future.set_exception(Refusal("connection"))
            if not self.closing:
                self.lost()

    async def call(self, command, args=None, timeout=5):
        require(self.reader and not self.reader.done() and not self.closing, "connection")
        require(len(self.pending) < 8, "busy")
        self.sequence += 1
        key = str(self.sequence)
        future = self.pending[key] = asyncio.get_running_loop().create_future()
        try:
            require(socket_identity() == self.identity, "identity")
            async with asyncio.timeout(timeout):
                await self.ws.send_json({"message_id": key, "command": command, "args": args or {}})
                return await future
        except TimeoutError:
            raise Refusal("timeout") from None
        except OSError:
            raise Refusal("connection") from None
        finally:
            self.pending.pop(key, None)
            if not future.done():
                future.cancel()

    async def close(self):
        self.closing = True
        if self.reader:
            self.reader.cancel()
            await asyncio.gather(self.reader, return_exceptions=True)
        if self.ws:
            with suppress(Exception):
                await asyncio.wait_for(self.ws.close(), 2)
        if self.session:
            await self.session.close()
