"""Opt-in Z-Wave JS adapter. S2 bootstrap, key storage and RF belong to Z-Wave JS."""
import asyncio
import json
import os
from pathlib import Path
import re
import stat
import time

from network import Refusal, stable_port
from zwave import REGIONS, SIGNATURES
from zwave_cc import BINARY
from zwave_js_link import Client, check, peer_matches, unique
from zwave_js_values import describe, integer

CONFIG = Path("/etc/sa02m-zwave-js")
ADMIN = 0


def _directory():
    flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
    fd = os.open(CONFIG, flags)
    info = os.fstat(fd)
    if info.st_uid != ADMIN or info.st_mode & 0o022:
        os.close(fd)
        raise Refusal("denied")
    return fd


def _name(adapter):
    key = adapter.get("id")
    check(type(key) is str and re.fullmatch("[0-9a-f]{16}", key), "identity")
    return key + ".json"


def configured(adapter):
    """Reserve the protocol even for an unreadable, unsafe or incomplete profile."""
    try:
        directory = _directory()
        try:
            os.stat(_name(adapter), dir_fd=directory, follow_symlinks=False)
        finally:
            os.close(directory)
    except FileNotFoundError:
        return False
    except (OSError, Refusal):
        return True
    return True


def choose(adapter, default):
    return Driver if configured(adapter) else default


def profile(adapter, *, server=False):
    try:
        directory = _directory()
        try:
            descriptor = os.open(_name(adapter), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK,
                                 dir_fd=directory)
        finally:
            os.close(directory)
        with os.fdopen(descriptor, "rb") as stream:
            info = os.fstat(stream.fileno())
            check(stat.S_ISREG(info.st_mode) and info.st_uid == ADMIN and info.st_nlink == 1
                  and not info.st_mode & 0o022 and 0 < info.st_size <= 2048, "denied")
            data = stream.read(2049)
            check(len(data) <= 2048, "denied")
        doc = json.loads(data.decode("utf-8"), object_pairs_hook=unique)
        check(type(doc) is dict and set(doc) == {"peer_uid", "port", "home_id", "controller_id", "serial"})
        check(integer(doc["port"], 1024, 65535) and integer(doc["home_id"], 1, 0xFFFFFFFE)
              and integer(doc["controller_id"], 1, 232) and integer(doc["peer_uid"], 1, 0x7FFFFFFF)
              and doc["peer_uid"] != 65534 and (doc["peer_uid"] == os.geteuid()) == server)
        serial = doc["serial"]
        check(type(serial) is str and re.fullmatch(r"/dev/serial/by-(id|path)/[^/\s]{1,255}", serial)
              and Path(serial).name not in (".", ".."))
        return doc
    except (OSError, ValueError, TypeError, RecursionError):
        raise Refusal("denied") from None


class Driver:
    def __init__(self, changed, lost):
        self.changed = changed
        self.lost = lost
        self.client = Client()
        self.nodes = {}
        self.lock = asyncio.Lock()
        self.task = self.watch = None
        self.ready = self.closed = self.failed = False
        self.deadline = 0
        self.result = ""
        self.dirty = set()
        self.retry_after = {}
        self.last_background = 0
        self.serve_events = True
        self.in_flight = None
        self.region = "?"

    def _lost(self):
        if not self.closed and not self.failed:
            self.failed = True
            self.ready = False
            self.nodes.clear()
            self.lost()

    def _bound(self):
        try:
            check(not self.closed and not self.failed, "offline")
            check(self.settings == profile(self.adapter)
                  and stable_port(self.adapter) == self.settings["serial"], "identity")
        except Refusal:
            self._lost()
            raise

    async def _request(self, operation, **kwargs):
        self._bound()
        reply = await self.client.call(operation, **kwargs)
        self._bound()
        return reply

    def _controller(self, controller):
        own = self.settings["controller_id"]
        try:
            check(type(controller) is dict)
            triple = [controller.get(k) for k in ("manufacturerId", "productType", "productId")]
            check(all(integer(v, 0, 65535) for v in triple))
            check(b"".join(v.to_bytes(2, "big") for v in triple)
                  in SIGNATURES[self.adapter["variant"]][1], "identity")
            check(integer(controller.get("homeId"), self.settings["home_id"], self.settings["home_id"])
                  and integer(controller.get("ownNodeId"), own, own)
                  and not controller.get("isUsingHomeIdFromOtherNetwork"), "identity")
            check(integer(controller.get("status"), 0, 0), "offline")
        except Refusal:
            self._lost()
            raise
        check(controller.get("inclusionState") in (0, 4), "busy")
        self.region = REGIONS.get(controller.get("rfRegion"), "?")

    def _snapshot(self, snapshot):
        self._bound()
        driver = snapshot.get("driver", {})
        check(driver.get("ready") is True and driver.get("serialPort") == self.settings["serial"], "identity")
        self._controller(snapshot.get("controller"))
        states = snapshot.get("nodes")
        check(type(states) is list and len(states) <= 512)
        nodes = {}
        for state in states:
            if state.get("nodeId") == self.settings["controller_id"]:
                continue
            if state.get("protocol") == 1:
                continue  # Long Range is not the classic USB profile.
            node = describe(self.adapter["id"], self.settings["home_id"], state)
            check(node.number not in nodes)
            nodes[node.number] = node
        self.nodes = nodes
        self.retry_after.clear()
        self.changed()

    async def open(self, adapter, directory):
        check(adapter.get("variant") in SIGNATURES and adapter.get("stack") == "zwave"
              and not adapter.get("issue"), "identity")
        self.adapter = dict(adapter)
        self.settings = profile(adapter)
        self._bound()
        try:
            snapshot = await self.client.connect(self.settings, self.event, self._lost)
            self._snapshot(snapshot)
            self.ready = True
            self.watch = asyncio.create_task(self._watch())
        except BaseException:
            await self.close()
            raise

    def status(self):
        return dict(backend="zwave-js", info=f"Z-Wave JS · S2 · RF {self.region}",
                    devices=[n.row() for n in self.nodes.values()] if self.ready else [],
                    can_include=False, can_exclude=False,
                    mode="scan" if self.deadline else "", result=self.result,
                    seconds=max(0, int(self.deadline-time.monotonic()+0.99)))

    def event(self, msg):
        if not isinstance(msg, dict) or self.closed:
            return
        source, kind = msg.get("source"), msg.get("event")
        if source == "driver" and kind in ("driver ready", "bootloader ready", "hard reset"):
            self._lost()
            return
        if source == "controller" and kind in (
                "inclusion started", "exclusion started", "node removed", "node added", "network found"):
            self._lost()
            return
        if source != "node":
            return
        number = msg.get("nodeId")
        node = self.nodes.get(number)
        if kind in ("interview started", "interview failed", "ready", "metadata updated",
                    "value removed", "value added"):
            if node:
                self.nodes.pop(number)
                self.changed()
            return
        if not node:
            return
        if kind in ("sleep", "dead"):
            self.retry_after.pop(number, None)
            self.dirty.discard(number)
            node.ready = False
            self.changed()
        elif kind in ("wake up", "alive"):
            self.dirty.add(number)
        elif kind == "value updated":
            # Z-Wave JS can synthesize events during writes. Only an actual poll
            # establishes fresh state for the Home and Rules consumers.
            args = msg.get("args") or {}
            for route in node.routes.values():
                if (self.in_flight != (number, route) and
                        all(args.get(k) == v for k, v in route.value_id().items())):
                    self.dirty.add(number)
                    break

    async def _check_node(self, node):
        number = node.number
        self._controller((await self._request("controller.get_state")).get("state"))
        state = (await self._request("node.get_state", nodeId=number)).get("state")
        latest = describe(self.adapter["id"], self.settings["home_id"], state)
        if (latest.uid != node.uid or latest.routes != node.routes or
                latest.security != node.security or not latest.routes):
            self.nodes.pop(number, None)
            self.changed()
            raise Refusal("denied")
        node.ready = latest.ready
        node.listening = latest.listening
        if not node.ready or not node.listening:
            self.retry_after.pop(number, None)
        check(node.ready, "offline")
        secured = await self._request("node.has_security_class", nodeId=number, securityClass=node.security)
        if secured.get("hasSecurityClass") is not True or self.nodes.get(number) is not node:
            self.nodes.pop(number, None)
            self.changed()
            raise Refusal("denied")

    async def _poll(self, node, route):
        self.in_flight = (node.number, route)
        try:
            result = await self._request("node.poll_value", nodeId=node.number, valueId=route.value_id())
        finally:
            self.in_flight = None
        check(self.nodes.get(node.number) is node and node.ready, "offline")
        node.accept(route, result.get("value"))
        self.changed()

    def _defer_read(self, node):
        # Retry a live check even if the first poll failed before any value
        # was observed. Never retry a write or wake a sleeping device.
        if (self.nodes.get(node.number) is node and node.routes and node.listening
                and (node.ready or node.number in self.retry_after)):
            self.retry_after[node.number] = time.monotonic() + 60
        else:
            self.retry_after.pop(node.number, None)
        node.ready = False
        self.changed()

    async def _read(self, node):
        try:
            await self._check_node(node)
            for route in dict.fromkeys(node.routes.values()):
                await self._poll(node, route)
        except BaseException:
            self._defer_read(node)
            raise
        self.retry_after.pop(node.number, None)

    async def _set(self, node, control, value):
        check(control in ("power", "brightness") and type(value) is int, "invalid")
        check(node.row()["online"] and control in node.values, "offline")
        await self._check_node(node)
        route = node.routes[control]
        if control == "power":
            check(value in (0, 1), "invalid")
            raw = bool(value) if route.cc == BINARY else (255 if value else 0)
            expected = value
        else:
            check(0 <= value <= 100, "invalid")
            raw = round(value * 99 / 100)
            expected = round(raw * 100 / 99)
        try:
            self.in_flight = (node.number, route)
            try:
                response = await self._request("node.set_value", nodeId=node.number,
                                               valueId=route.value_id(target=True), value=raw)
            finally:
                self.in_flight = None
            status = response.get("result", {}).get("status")
            check(type(status) is int and status in (1, 254, 255), "failed")
            await self._poll(node, route)
            check(node.values.get(control) == expected, "failed")
        except BaseException:
            self._defer_read(node)
            raise
        self.retry_after.pop(node.number, None)

    def _next_refresh(self):
        # Rotate among eligible nodes. Event traffic and slow refreshes each
        # get turns, with at most one read job per scheduler tick.
        now, wall = time.monotonic(), time.time()
        events, quiet = [], []
        self.dirty.intersection_update(self.nodes)
        for number, node in self.nodes.items():
            if not node.routes or self.retry_after.get(number, 0) > now:
                continue
            if number in self.dirty:
                events.append(number)
            elif node.listening and (number in self.retry_after or
                                     (node.ready and (not node.seen or wall - node.seen >= 600))):
                quiet.append(number)
        if not events and not quiet:
            return None
        use_events = bool(events) and (self.serve_events or not quiet)
        self.serve_events = not use_events
        number = min(events if use_events else quiet,
                     key=lambda n: (n <= self.last_background, n))
        self.last_background = number
        self.dirty.discard(number)
        return self.nodes[number]

    async def _watch(self):
        try:
            heartbeat = time.monotonic()+30
            while True:
                await asyncio.sleep(1)
                if self.lock.locked() or self.deadline:
                    continue
                if time.monotonic() >= heartbeat:
                    async with self.lock:
                        self._controller((await self._request("controller.get_state")).get("state"))
                        heartbeat = time.monotonic()+30
                node = self._next_refresh()
                if node:
                    async with self.lock:
                        try:
                            await asyncio.wait_for(self._read(node), 12)
                        except (TimeoutError, Refusal):
                            pass  # _read deferred a new check where appropriate.
        except Exception:
            self._lost()

    async def _scan(self):
        try:
            async with self.lock:
                async with asyncio.timeout(120):
                    # The server returns its current inventory on every start_listening.
                    self._snapshot((await self._request("start_listening"))["state"])
                    failed = False
                    for node in list(self.nodes.values()):
                        if node.routes and node.ready:
                            try:
                                await asyncio.wait_for(self._read(node), 12)
                            except (TimeoutError, Refusal):
                                failed = True
                    self.result = "failed" if failed else "done"
        except asyncio.CancelledError:
            self.result = "cancelled"
            raise
        except TimeoutError:
            self.result = "timeout"
        except Exception:
            self.result = "failed"
        finally:
            self.deadline = 0
            self.changed()

    async def command(self, req):
        check(self.ready and not self.closed, "offline")
        op = req.get("action")
        if op == "cancel":
            if self.task:
                self.task.cancel()
                await asyncio.gather(self.task, return_exceptions=True)
                self.deadline = 0
            return
        check(not self.deadline and not self.lock.locked(), "busy")
        if op == "scan":
            self.result = ""
            self.deadline = time.monotonic()+120
            self.task = asyncio.create_task(self._scan())
            return
        check(op in ("read", "set"), "unsupported")
        async with self.lock:
            node = next((n for n in self.nodes.values() if n.uid == req.get("id")), None)
            check(node and node.routes, "unsupported")
            if op == "read":
                await self._read(node)
            else:
                await self._set(node, req.get("control"), req.get("value"))

    async def close(self):
        self.closed = True
        self.ready = False
        for task in (self.watch, self.task):
            if task:
                task.cancel()
                await asyncio.gather(task, return_exceptions=True)
        await self.client.close()
        self.nodes.clear()
