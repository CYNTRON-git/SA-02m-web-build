#!/usr/bin/env python3
"""Stage the local camera catalog and the private MediaMTX/nginx settings."""
from __future__ import annotations

import argparse
import grp
import ipaddress
import json
import os
from pathlib import Path
import re
import secrets
import unicodedata

MAX_CAMERAS = 4
MAX_BYTES = 16384
LAN = tuple(map(ipaddress.IPv4Network, ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16")))
SOURCE = re.compile(r"rtsp://([0-9.]+):554(?:/[A-Za-z0-9_-][A-Za-z0-9_.-]*)+")


def unique_object(pairs):
    obj = dict(pairs)
    if len(obj) != len(pairs):
        raise ValueError("duplicate field")
    return obj


def private_host(value: str) -> str:
    address = ipaddress.IPv4Address(value)
    if str(address) != value or not any(address in subnet for subnet in LAN):
        raise ValueError("invalid source address")
    return value


def validate(raw: bytes) -> list[dict]:
    if len(raw) > MAX_BYTES:
        raise ValueError("input too large")
    obj = json.loads(raw.decode("utf-8"), object_pairs_hook=unique_object)
    if not isinstance(obj, dict) or set(obj) != {"cameras"}:
        raise ValueError("expected cameras")
    return check_sources(obj["cameras"], allow_empty=False)


def check_sources(cameras, *, allow_empty: bool) -> list[dict]:
    if not isinstance(cameras, list) or len(cameras) > MAX_CAMERAS or (not cameras and not allow_empty):
        raise ValueError("invalid camera count")
    ids, sources = set(), set()
    for item in cameras:
        if (not isinstance(item, dict) or set(item) != {"id", "name", "room", "source"}
                or not all(isinstance(v, str) for v in item.values())):
            raise ValueError("invalid camera fields")
        key, source = item["id"], item["source"]
        # MediaMTX treats these names as catch-all routes.
        if (not re.fullmatch(r"[a-z][a-z0-9_-]{0,31}", key)
                or key in {"all", "all_others"} or key in ids):
            raise ValueError("invalid camera id")
        ids.add(key)
        for label in (item["name"], item["room"]):
            if (not 1 <= len(label) <= 64 or label != label.strip()
                    or any(unicodedata.category(c).startswith("C") for c in label)):
                raise ValueError("invalid label")
        match = SOURCE.fullmatch(source)
        if not match or len(source) > 256 or source in sources:
            raise ValueError("invalid source")
        private_host(match[1])
        sources.add(source)
    return cameras


def relay(cameras: list[dict], password: str) -> dict:
    return {
        "logLevel": "error",
        "authMethod": "internal",
        "authInternalUsers": [{
            "user": "panel", "pass": password, "ips": ["127.0.0.1"],
            "permissions": [],
        }],
        # A shared local HLS origin avoids per-player session URLs and
        # releases the source with the muxer. Only nginx has the bearer.
        "hlsCDNSecret": password,
        "ui": False, "api": False, "metrics": False, "pprof": False,
        "playback": False, "rtsp": False, "rtmp": False, "webrtc": False,
        "srt": False, "moq": False,
        "hls": True, "hlsAddress": "127.0.0.1:986", "hlsAllowOrigins": [],
        "hlsAlwaysRemux": False, "hlsVariant": "fmp4",
        "hlsSegmentCount": 6, "hlsSegmentDuration": "1s",
        "hlsSegmentMaxSize": "2M", "hlsDirectory": "", "hlsMuxerCloseAfter": "12s",
        "pathDefaults": {
            "record": False, "rtspTransport": "tcp",
            "sourceOnDemandStartTimeout": "7s", "sourceOnDemandCloseAfter": "3s",
        },
        "paths": {c["id"]: {"source": c["source"], "sourceOnDemand": True}
                  for c in cameras},
    }


def public_catalog(cameras: list[dict]) -> dict:
    return {"cameras": [{k: c[k] for k in ("id", "name", "room")} for c in cameras]}


def stage(cameras: list[dict], directory: Path) -> None:
    # The parent is root-controlled. Never overwrite or follow an existing destination.
    group = grp.getgrnam("www-data").gr_gid if os.geteuid() == 0 else os.getegid()
    password = secrets.token_hex(32)
    hosts = sorted({SOURCE.fullmatch(c["source"])[1] for c in cameras})
    directory.mkdir(mode=0o700)
    for filename, data in (
        ("mediamtx.yml", json.dumps(relay(cameras, password), indent=2)),
        ("nginx.inc", f'proxy_set_header Authorization "Bearer {password}";'),
        ("allowed-hosts", "\n".join(hosts)),
        ("catalog.json", json.dumps(public_catalog(cameras), ensure_ascii=False)),
    ):
        with (directory / filename).open("x", encoding="utf-8") as stream:
            os.fchmod(stream.fileno(), 0o600)
            stream.write(data + "\n" if data else "")
            if filename == "catalog.json":
                os.fchown(stream.fileno(), -1, group)
                os.fchmod(stream.fileno(), 0o640)
    os.chown(directory, -1, group)
    directory.chmod(0o750)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--empty", action="store_true", help="initialize without pre-approved sources")
    parser.add_argument("input", type=Path, nargs="?")
    parser.add_argument("output_directory", type=Path)
    args = parser.parse_args()
    if args.empty == (args.input is not None):
        parser.error("choose one registry file or --empty")
    cameras = []
    if args.input is not None:
        try:
            with args.input.open("rb") as stream:
                cameras = validate(stream.read(MAX_BYTES + 1))
        except (OSError, ValueError, RecursionError):
            parser.error("invalid or unreadable camera registry")
    try:
        stage(cameras, args.output_directory)
    except (OSError, KeyError):
        parser.error("cannot stage camera configuration in a new directory")


if __name__ == "__main__":
    main()
