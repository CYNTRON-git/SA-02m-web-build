"""BlueZ sensor inventory. Only explicitly admitted devices enter the Home feed."""
import asyncio
import contextlib
import hashlib
import json
import math
import os
import re
import time

from ble_bluez import Client
from ble_codec import BAS, ESS, decode_advertisement, uuid
from discovery import scan
from network import Refusal

ADDRESS = re.compile(r"[0-9A-F]{2}(?::[0-9A-F]{2}){5}")
PROVISIONING, PROXY = uuid(0x1827), uuid(0x1828)
MAX_SAVED = 128
MAX_DISCOVERED = 128
WINDOW = 60
LIFETIME = 300
POLL = 120


def stable(address, kind):
    return kind == "public" or (kind == "random" and int(address[:2], 16) & 0xc0 == 0xc0)


def title(value):
    return " ".join("".join(c if c.isprintable() else " " for c in str(value or "")).split())[:64]


def uid(adapter, address, kind):
    key = "/".join((adapter, address, kind)).encode()
    return "ble_" + hashlib.sha256(key).hexdigest()[:16] + "_1"


def classify(services):
    if BAS in services or ESS in services:
        return "gatt"
    if PROVISIONING in services:
        return "mesh-provisioning"
    if PROXY in services:
        return "mesh-proxy"
    return "unknown"


def row(meta):
    kind = meta["kind"]
    return dict(meta, model={"bthome": "BTHome v2", "gatt": "Bluetooth GATT",
                             "encrypted": "BTHome · encrypted",
                             "mesh-provisioning": "Bluetooth Mesh · PB-GATT",
                             "mesh-proxy": "Bluetooth Mesh · Proxy"}.get(kind, "Bluetooth LE"),
                rssi=None, controls=[], values={}, observed={}, last_seen=0)


class Driver:
    def __init__(self, changed, lost):
        self.changed, self.lost = changed, lost
        self.client = self.timer = self.poller = None
        self.deadline = 0
        self.saved, self.devices, self.seen = {}, {}, {}
        self.expires, self.packets, self.pending = {}, {}, {}
        self.lock = asyncio.Lock()
        self.mode_lock = asyncio.Lock()
        self.due = {}
        self.notify_later = False
        self.failed = self.closing = False
        self.last_change = 0

    def valid(self):
        return not self.failed and self.adapter in scan()

    def _failed(self):
        if not self.failed and not self.closing:
            self.failed = True
            self.deadline = 0
            for event in self.pending.values():
                event.set()
            self.lost()

    def _restore(self):
        if not self.file.exists():
            return
        if self.file.is_symlink() or self.file.stat().st_size > 131072:
            raise Refusal("mismatch")
        try:
            entries = json.loads(self.file.read_bytes())
            if type(entries) is not dict or len(entries) > MAX_SAVED:
                raise ValueError
            for key, meta in entries.items():
                if set(meta) != {"name", "address", "address_type", "kind"}:
                    raise ValueError
                address, address_type = meta["address"], meta["address_type"]
                if (not ADDRESS.fullmatch(address) or not stable(address, address_type)
                        or uid(self.adapter["id"], address, address_type) != key
                        or meta["kind"] not in ("gatt", "bthome")
                        or title(meta["name"]) != meta["name"]):
                    raise ValueError
                self.devices[key] = row(meta)
            self.saved = entries
        except (KeyError, ValueError, TypeError, RecursionError):
            raise Refusal("mismatch") from None

    def _save(self, records):
        tmp = self.file.with_suffix(".tmp")
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "wb") as stream:
            stream.write(json.dumps(records, ensure_ascii=False).encode())
            stream.flush()
            os.fsync(stream.fileno())
        tmp.replace(self.file)
        self.saved = records
        directory = os.open(self.file.parent, os.O_RDONLY)
        try:
            os.fsync(directory)
        finally:
            os.close(directory)

    async def open(self, adapter, directory):
        if (adapter.get("protocol") != "ble" or adapter.get("stack") != "bluez"
                or adapter.get("issue") or not re.fullmatch("[a-f0-9]{16}", adapter["id"])):
            raise Refusal("identity")
        self.adapter = adapter
        if not self.valid():
            raise Refusal("identity")
        self.file = directory / ("ble-" + adapter["id"] + ".json")
        self._restore()
        self.client = Client(adapter["port"], self._report, self._failed, self.valid)
        try:
            await self.client.open()
            await self._mode()
            self.timer = asyncio.create_task(self._clock())
            self.poller = asyncio.create_task(self._poll())
        except BaseException:
            await self.close()
            raise

    def _forget(self, key):
        for table in (self.devices, self.seen, self.expires, self.packets, self.due):
            table.pop(key, None)

    def _values(self, key, values, now):
        dev = self.devices[key]
        dev["controls"] = sorted(set(dev["controls"]) | values.keys())
        dev["values"].update(values)
        dev["observed"].update(dict.fromkeys(values, time.time()))
        self.expires.setdefault(key, {}).update(dict.fromkeys(values, now + LIFETIME))
        self.seen[key] = now
        dev["last_seen"] = int(time.time())
        if key in self.pending:
            self.pending[key].set()

    def _report(self, address, meta, rssi, payload):
        now = time.monotonic()
        addr_type = meta.get("AddressType")
        if (self.closing or self.failed or not ADDRESS.fullmatch(address)
                or addr_type not in ("public", "random") or address in ("00:00:00:00:00:00", "FF:FF:FF:FF:FF:FF")):
            return
        key = uid(self.adapter["id"], address, addr_type)
        admitted = self.saved.get(key)
        if not admitted and now >= self.deadline:
            return
        old = self.devices.get(key)
        if not old and len(self.devices) - len(self.saved) >= MAX_DISCOVERED:
            return
        kind = classify(meta.get("UUIDs", ()))
        packet, values = None, {}
        if payload is not None:
            if payload[:1] in (b"\x41", b"\x45"):
                kind = "encrypted"
            else:
                try:
                    packet, values = decode_advertisement(payload)
                except ValueError:
                    return
                kind = "bthome"
        elif old and (old["kind"] in ("bthome", "encrypted") or kind == "unknown"):
            kind = old["kind"]
        if admitted and kind != admitted["kind"]:
            return
        if not old or old["kind"] != kind:
            self._forget(key)
            self.devices[key] = row(dict(name=title(meta.get("Name")) or address, kind=kind,
                                         address=address, address_type=addr_type))
        dev = self.devices[key]
        if type(rssi) is int and -127 <= rssi <= 20:
            dev["rssi"] = rssi
        if not admitted and meta.get("Name"):
            dev["name"] = title(meta["Name"]) or address
        if values:
            if packet is not None and self.packets.get(key) == (packet, payload):
                return
            self.packets[key] = (packet, payload)
            self._values(key, values, now)
        elif kind != "bthome":
            self.seen[key] = now
            dev["last_seen"] = int(time.time())
        if admitted and kind == "gatt":
            self.due.setdefault(key, now + 1 + int(key[4:6], 16) % 15)
        if not old or now - self.last_change >= 0.2:
            self.last_change = now
            self.changed()
        else:
            self.notify_later = True

    def _snapshot(self, key, entry, now):
        fresh = {k for k, end in self.expires.get(key, {}).items() if end > now}
        online = not self.failed and key in self.seen and now - self.seen[key] < LIFETIME
        if key in self.saved and entry["kind"] == "gatt" and not fresh:
            online = False
        eligible = entry["kind"] in ("bthome", "gatt") and stable(entry["address"], entry["address_type"])
        return dict(entry, id=key, online=online, saved=key in self.saved,
                    can_save=eligible and online and key not in self.saved,
                    can_read=eligible and key in self.saved, controls=list(entry["controls"]),
                    values={k: entry["values"][k] for k in fresh},
                    observed={k: entry["observed"][k] for k in fresh})

    def status(self):
        now = time.monotonic()
        seconds = max(0, math.ceil(self.deadline - now))
        rows = [self._snapshot(key, entry, now) for key, entry in self.devices.items()]
        return dict(info="BlueZ · LE · BTHome v2 · GATT", seconds=seconds,
                    mode="scan" if seconds else "", devices=sorted(rows, key=lambda item: not item["saved"]))

    async def _mode(self):
        async with self.mode_lock:
            await self._apply_mode()

    async def _apply_mode(self):
        target = "scan" if self.deadline > time.monotonic() else "monitor" if self.saved else ""
        try:
            await self.client.discover(target)
        except BaseException:
            self._failed()
            raise

    async def _poll(self):
        # Limit battery drain and preserve a gap for operator requests, even when
        # a large group of sleeping sensors wakes simultaneously after an outage.
        try:
            while not self.failed:
                await asyncio.sleep(2)
                if self.deadline or self.lock.locked():
                    continue
                now = time.monotonic()
                key = min((k for k in self.due if k in self.saved and k in self.seen
                           and now - self.seen[k] < LIFETIME and self.due[k] <= now),
                          key=self.due.get, default=None)
                if key:
                    async with self.lock:
                        with contextlib.suppress(Refusal):
                            await self._device("read", key)
        except Exception:
            self._failed()

    async def _clock(self):
        try:
            while True:
                await asyncio.sleep(0.5)
                now = time.monotonic()
                if self.deadline and now >= self.deadline:
                    self.deadline = 0
                    await self._mode()
                    self.changed()
                for key in list(self.seen):
                    if now - self.seen[key] >= LIFETIME:
                        if key not in self.saved:
                            self._forget(key)
                        else:
                            self.seen.pop(key)
                        self.changed()
                if self.notify_later:
                    self.notify_later = False
                    self.changed()
        except Exception:
            self._failed()

    async def command(self, req):
        if self.lock.locked():
            raise Refusal("busy")
        async with self.lock:
            if self.closing or not self.valid():
                raise Refusal("offline")
            action = req["action"]
            if action in ("scan", "cancel"):
                if action == "scan":
                    if self.deadline:
                        raise Refusal("busy")
                    for key in list(self.devices.keys() - self.saved.keys()):
                        self._forget(key)
                    self.deadline = time.monotonic() + WINDOW
                else:
                    self.deadline = 0
                await self._mode()
            elif action in ("read", "remove", "save"):
                await self._device(action, req["id"])
            else:
                raise Refusal("unsupported")
            self.changed()

    async def _device(self, action, key):
        dev = self.devices.get(key)
        if not dev:
            raise Refusal("offline")
        if action == "save":
            if len(self.saved) >= MAX_SAVED:
                raise Refusal("busy")
            if not self._snapshot(key, dev, time.monotonic())["can_save"]:
                raise Refusal("denied")
            record = {k: dev[k] for k in ("name", "kind", "address", "address_type")}
            self._save({**self.saved, key: record})
            if dev["kind"] == "gatt":
                self.due[key] = time.monotonic() + 2
            await self._mode()
        elif key not in self.saved:
            raise Refusal("denied")
        elif action == "remove":
            self._save({k: v for k, v in self.saved.items() if k != key})
            self._forget(key)
            await self._mode()
        elif dev["kind"] == "gatt":
            self.due[key] = time.monotonic() + POLL
            values = await self.client.read(dev["address"], dev["address_type"])
            if not self.valid():
                raise Refusal("offline")
            self._values(key, values, time.monotonic())
            self.changed()
        else:
            self.pending[key] = asyncio.Event()
            try:
                await asyncio.wait_for(self.pending[key].wait(), 10)
                if self.failed or self.closing:
                    raise Refusal("offline")
            except TimeoutError:
                raise Refusal("timeout") from None
            finally:
                self.pending.pop(key, None)

    async def close(self):
        self.closing = True
        self.deadline = 0
        tasks = [task for task in (self.timer, self.poller) if task]
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for event in self.pending.values():
            event.set()
        if self.client:
            await self.client.close()
            self.client = None
        self.devices.clear()
