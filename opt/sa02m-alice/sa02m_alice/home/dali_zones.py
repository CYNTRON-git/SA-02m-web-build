"""Dedicated root-peer board projection for the isolated DALI pilot."""
from __future__ import annotations

import copy
import hashlib
import json
import os
import re
import socket
import stat
import struct
import time

SOCKET = "/run/sa02m-dali-home.sock"
def zone_id(s):
    return type(s) is str and re.fullmatch(r"dali3_[a-f0-9]{20}",s) is not None


def percent(frames):
    return max(1,(frames*100+127)//254) if frames else 0

ON = "devices.capabilities.on_off"
LEVEL = "devices.capabilities.range"
FLAG = "devices.types.light"


def _line(conn, max_size=32768):
    with conn.makefile("rb") as reader:
        raw = reader.readline(max_size + 1)
    if len(raw) > max_size or not raw.endswith(b"\n"):
        raise ValueError("invalid DALI packet")
    return json.loads(raw)


def root_peer(conn):
    return struct.unpack("3i", conn.getsockopt(socket.SOL_SOCKET, socket.SO_PEERCRED, 12))[1] == 0


class Zones:
    def __init__(self, request=None, *, clock=time.time):
        self.clock = clock
        self.request = request or self.fetch
        self.last = []
        self.tokens = {}

    @staticmethod
    def fetch(request, timeout):
        st = os.lstat(SOCKET)
        if st.st_uid != 0 or not stat.S_ISSOCK(st.st_mode) or stat.S_IMODE(st.st_mode) != 0o600:
            raise PermissionError("DALI socket mode")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as conn:
            conn.settimeout(timeout)
            conn.connect(SOCKET)
            if not root_peer(conn):
                raise PermissionError("DALI peer")
            conn.sendall(json.dumps(request, allow_nan=False).encode() + b"\n")
            return _line(conn)

    def revision(self, source, rows):
        stable = [[r["id"], r["name"], r["room_id"]] for r in rows]
        # Native re-arm, volatile quality, and observed brightness are not catalogue edits.
        return hashlib.sha256(json.dumps([source, stable], sort_keys=True).encode()).hexdigest() if rows else source

    def _offline(self):
        rows = copy.deepcopy(self.last)
        for row in rows:
            row["online"] = False
            for cap in row["capabilities"]:
                cap.update(quality="cached" if cap["value"] is not None else "unknown",
                           can_control=False, availability={"can_control":False,"reason":"dali_offline"})
        return rows

    def snapshot(self):
        self.tokens = {}
        try:
            raw = self.request({"op": "snapshot"}, .4)
            if not isinstance(raw, dict) or type(raw.get("zones")) is not list or len(raw["zones"]) > 24:
                return self._offline()
            rows = []
            tokens = {}
            seen = set()
            for z in raw["zones"]:
                if type(z) is not dict:
                    return self._offline()
                ident, label, room = z.get("id"), z.get("name"), z.get("room_id")
                if (not zone_id(ident)
                        or ident in seen or type(label) is not str or not 1 <= len(label) <= 70
                        or (room is not None and (type(room) is not str or not re.fullmatch(r"[A-Za-z0-9_.:-]{1,96}", room)))):
                    return self._offline()
                seen.add(ident)
                frames, observed = z.get("level"), z.get("observed_at")
                good = (type(frames) is int and 0 <= frames <= 254 and type(observed) in (int,float)
                        and 0 <= observed <= 4_102_444_800)
                fresh = good and z.get("quality") == "live" and -1 <= self.clock()-observed <= 65
                token = z.get("arm_token")
                writable = (z.get("can_control") is True and fresh and type(token) is str and
                            re.fullmatch(r"[a-f0-9-]{36}",token) is not None)
                if writable:
                    tokens[ident] = token
                quality = "live" if fresh else "cached" if good else "unknown"
                reason = "dali_armed" if writable else "dali_not_armed" if fresh else "no_live_bus_evidence"
                caps = []
                for kind, instance, val in ((ON, "on", frames > 0 if good else None),
                        (LEVEL, "brightness", percent(frames) if good else None)):
                    params = {"instance": instance}
                    if kind == LEVEL:
                        params.update(unit="unit.percent", range={"min":0,"max":100,"precision":1}, random_access=True)
                    cap = {"type":kind, "instance":instance,"parameters":params,"retrievable":True,
                           "reportable":False,"writable":True,"value":val,"quality":quality,
                           "source":"dali","observed_at":observed if good else None,"can_control":writable,
                           "availability":{"can_control":writable,"reason":reason}}
                    if good:
                        cap["state"] = {"instance":instance,"value":val}
                    caps.append(cap)
                rows.append({"id":ident,"name":label,"room_id":room,"type":FLAG,"kind":"light","icon":"bulb","online":fresh,
                             "capabilities":caps,"properties":[]})
            rows.sort(key=lambda r:r["id"])
            self.last = copy.deepcopy(rows)
            self.tokens = tokens
            return rows
        except (OSError,ValueError,TypeError,KeyError):
            return self._offline()

    def dispatch(self, body, arm_token, expires_mono):
        ident = body["target"]["device_id"]
        cap = body["capability"]
        value = body["value"]
        valid = ((cap.get("type"), cap.get("instance")) == (ON,"on") and type(value) is bool
                 or (cap.get("type"), cap.get("instance")) == (LEVEL,"brightness") and
                 type(value) in (int,float) and 0 <= value <= 100 and int(value) == value)
        if not valid or not zone_id(ident) or not arm_token or arm_token != self.tokens.get(ident):
            return "rejected", {"error":"invalid_dali_action"}
        try:
            result = self.request({"op":"set","id":ident,"instance":cap["instance"],
                                   "value":value,"command_id":body["command_id"],"arm_token":arm_token,
                                   "expires_mono":expires_mono}, 8)
        except (OSError, ValueError, TypeError):
            return "outcome_unknown", {"error":"dali_transport_unconfirmed"}
        if type(result) is not dict:
            return "outcome_unknown", {"error":"dali_invalid_reply"}
        status = result.get("status")
        actual = result.get("observed")
        if (status == "observed" and type(actual) is int and 0 <= actual <= 254 and
                (bool(actual) is value if cap["instance"] == "on" else percent(actual) == value)):
            return "observed", {"confirmation":"dali_readback","observed_at":self.clock()}
        if status == "rejected":
            return "rejected", {"error":"dali_not_admitted"}
        return "outcome_unknown", {"error":"dali_execution_unconfirmed"}
