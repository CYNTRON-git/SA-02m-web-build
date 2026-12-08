#!/usr/bin/env python3
"""JSON-снимок для монитора топиков (кэш моста, без SSE/fcgiwrap)."""
import json
import os
import sys
import time
from pathlib import Path

from bridge_meta import device_id_from_query, proven_live_cache, valid_device_id

CACHE_DIR = Path(os.environ.get("SA02M_MQTT_LIVE_CACHE", "/run/sa02m-modbus-mqtt"))
_CTRL_SKIP = frozenset({"module_type", "connection"})


def poll(device: str) -> dict:
    if not valid_device_id(device):
        return {"ok": False, "error": "invalid device", "events": [], "rev": 0}
    data = proven_live_cache(CACHE_DIR, device)
    if data is None:
        return {"ok": False, "error": "no current cache", "events": [], "rev": 0,
                "freshness": "unconfirmed"}

    ts = time.strftime("%H:%M:%S")
    base = f"/devices/{device}/controls"
    events: list[dict] = []
    controls = data.get("controls") if data.get("ok") is True else {}
    for name, val in (controls or {}).items():
        if name in _CTRL_SKIP:
            continue
        events.append({
            "ts": ts,
            "topic": f"{base}/{name}",
            "value": str(val),
        })
    for name, val in (data.get("units") or {}).items():
        events.append({
            "ts": ts,
            "topic": f"{base}/{name}/meta/units",
            "value": str(val),
        })
    for name, val in (data.get("errors") or {}).items():
        if val:
            events.append({
                "ts": ts,
                "topic": f"{base}/{name}/meta/error",
                "value": str(val),
            })
    return {"ok": True, "device": device, "events": events, "rev": data.get("ts"),
            "source": "cache", "generation": data["generation"],
            "freshness": "observed" if data.get("ok") is True else "unconfirmed"}


def main() -> None:
    device = device_id_from_query(sys.argv[1] if len(sys.argv) > 1 else "")
    if device is None:
        print(json.dumps({"ok": False, "error": "device required", "events": []}))
        return
    print(json.dumps(poll(device), ensure_ascii=False))


if __name__ == "__main__":
    main()
