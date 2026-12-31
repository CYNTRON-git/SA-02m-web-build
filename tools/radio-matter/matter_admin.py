#!/usr/bin/python3.12 -IB
"""Local administrative utility, never installed as CGI or sent a setup code in argv."""
import argparse
import asyncio
import getpass
import json
import logging
import os
from pathlib import Path
import re
import sys
import warnings

ROOT = Path("/opt/sa02m-radio")
sys.path[:0] = [str(ROOT), str(ROOT / "vendor")]

from matter_link import Link, Refusal, configuration, require


def read_code():
    require(sys.stdin.isatty() and sys.stderr.isatty(), "denied")
    with warnings.catch_warnings():
        warnings.simplefilter("error", getpass.GetPassWarning)
        value = getpass.getpass("Matter setup code: ").strip()
    if value.startswith("MT:"):
        require(6 <= len(value) <= 256 and value.isascii() and value.isprintable(), "invalid")
        return value
    value = value.replace("-", "").replace(" ", "")
    require(bool(re.fullmatch(r"[0-9]{11}(?:[0-9]{10})?", value)), "invalid")
    return value


async def manage(op):
    require(os.geteuid() == 0, "denied")
    fabric = configuration()[0] if op != "inspect" else None
    link = Link(lambda *_: None, lambda: None)
    try:
        await link.open(fabric)
        if op == "commission":
            require(sys.stdin.isatty() and sys.stderr.isatty(), "denied")
            if input("Commission one on-network device on the configured fabric [yes/no]? ") != "yes":
                return
            await link.call("commission_with_code",
                            {"code": read_code(), "network_only": True, "discovery_timeout_s": 60},
                            timeout=180)
        nodes = await link.call("get_nodes")
        # A template for review only. The tool never grants an endpoint write access.
        endpoints = []
        for data in nodes:
            if data.get("is_bridge") is not False:
                continue
            for path in data["attributes"]:
                if re.fullmatch(r"[1-9][0-9]{0,4}/29/0", path):
                    endpoints.append(dict(node=str(data["node_id"]), endpoint=int(path.split("/")[0]),
                                          commissioned=data["date_commissioned"], write=False))
        print(json.dumps(dict(compressed_fabric_id=str(link.fabric), endpoints=endpoints), indent=2))
    finally:
        await link.close()


if __name__ == "__main__":
    logging.disable(logging.CRITICAL)
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("operation", choices=["inspect", "commission"])
    try:
        asyncio.run(manage(parser.parse_args().operation))
    except (Refusal, OSError, ValueError, KeyError, ImportError, RuntimeError, EOFError, Warning):
        raise SystemExit("Matter operation unconfirmed. Inspect the controller before retrying.") from None
