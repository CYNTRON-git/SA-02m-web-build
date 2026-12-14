#!/usr/bin/env python3
"""Build or verify an application FIT with this checkout's release trust store."""
from __future__ import annotations

import argparse
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "opt/sa02m-update"))
from lib import PackageError  # noqa: E402
from lib.fit import build_fit, validate_fit  # noqa: E402

TRUSTED_KEYS = ROOT / "etc/sa02m-update/trusted-keys"


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="command", required=True)
    build = commands.add_parser("build", help="Wrap a signed .sa02m in a new .fit file")
    build.add_argument("package", type=Path)
    build.add_argument("output", type=Path)
    verify = commands.add_parser("verify", help="Check the signed package and entire FIT")
    verify.add_argument("fit", type=Path)
    verify.add_argument("--package-out", type=Path, help="Write verified bytes to a new .sa02m file")
    args = parser.parse_args()
    try:
        if args.command == "build":
            info = build_fit(args.package, args.output, trusted_keys_dir=TRUSTED_KEYS)
        else:
            info = validate_fit(args.fit, package_out=args.package_out, trusted_keys_dir=TRUSTED_KEYS)
    except (PackageError, ValueError, OSError) as exc:
        parser.exit(1, f"FIT: {exc}\n")
    print(json.dumps({k: v for k, v in info.items() if k != "manifest"}, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
