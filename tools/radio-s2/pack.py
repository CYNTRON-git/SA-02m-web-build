#!/usr/bin/env python3
"""Create a reproducible, credential-free armhf Z-Wave JS bench tarball."""
import argparse
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile
import urllib.request

ROOT = Path(__file__).resolve().parent
NODE = "node-v22.24.0-linux-armv7l"
INPUTS = {
    NODE+".tar.xz": ("https://nodejs.org/dist/v22.24.0/"+NODE+".tar.xz",
                    "94948a384274ed827f2c4cdb0e1c0a903fea0dd115d3b26b7118d40df06c6eb7"),
    "zwave-js.LICENSE": ("https://raw.githubusercontent.com/zwave-js/zwave-js/v15.34.0/LICENSE",
                         "b787f3a8a74ebba957da15aa04bfbb811fb5ed35c385878810e4ca785ca91de4")
}


def obtain(name, cache):
    url, digest = INPUTS[name]
    local = cache / name if cache else None
    if not local or not local.is_file():
        with urllib.request.urlopen(url, timeout=120) as response:
            data = response.read(50 * 1024 * 1024)
    else:
        data = local.read_bytes()
    if hashlib.sha256(data).hexdigest() != digest:
        raise ValueError(f"checksum mismatch for {name}")
    return data


def build(output, cache):
    output = output.resolve()
    if output.exists():
        raise FileExistsError(output)
    files = {}
    with tempfile.TemporaryDirectory(dir=output.parent) as tmp:
        folder = Path(tmp)
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(ROOT / name, folder / name)
        locked = json.loads((folder / "package-lock.json").read_text())["packages"]
        for name, item in locked.items():
            if name and not (item["resolved"].startswith("https://registry.npmjs.org/")
                             and item["integrity"].startswith("sha512-")):
                raise ValueError(f"unreviewed dependency {name}")
        subprocess.run(["npm", "ci", "--no-bin-links", "--ignore-scripts",
                        "--omit=dev", "--omit=optional", "--no-audit", "--no-fund",
                        "--os=linux", "--cpu=arm", "--libc=glibc"], cwd=folder, check=True)
        license_rows = []
        for name, item in sorted(locked.items()):
            if not name or not (folder / name / "package.json").is_file():
                continue
            actual = json.loads((folder / name / "package.json").read_text())
            if actual["version"] != item["version"]:
                raise ValueError(f"unexpected version: {name}")
            license_rows.append(f'{name}\t{item["version"]}\t{item["license"]}\t{item["resolved"]}')
        if len(license_rows) != 186:
            raise ValueError("review the installed dependency closure")
        for name in ("launch.py", "sa02m-zjs@.service", "README.md"):
            shutil.copyfile(ROOT / name, folder / name)
        (folder / "LICENSES.tsv").write_text("\n".join(license_rows)+"\n")
        (folder / "zwave-js.LICENSE").write_bytes(obtain("zwave-js.LICENSE", cache))
        # npm carries upstream MIT notices for imurmurhash and natural-compare in README.
        # The mdns-server package identifies its author and the MIT license only.
        (folder / "THIRD_PARTY.txt").write_text(
            "Node.js and bundled libraries: Node.LICENSE\n"
            "zwave-js and @zwave-js/* (except @zwave-js/server): zwave-js.LICENSE\n"
            "@zwave-js/server: node_modules/@zwave-js/server/LICENSE\n"
            "@humanfs/types: Nicholas C. Zakas, Apache-2.0, see node_modules/@humanfs/core/LICENSE\n"
            "imurmurhash: Gary Court, Jens Taylor, see node_modules/imurmurhash/README.md\n"
            "mdns-server: Bryan Nielsen, MIT\nnatural-compare: Copyright (c) 2012-2015 Lauri Rooden, MIT\n\n"
            + (folder / "zwave-js.LICENSE").read_text().partition("Permission is hereby granted")[1]
            + (folder / "zwave-js.LICENSE").read_text().partition("Permission is hereby granted")[2])
        paths = []
        for path in sorted(folder.rglob("*")):
            if path.is_symlink():
                raise ValueError(f"symlink: {path.name}")
            if path.is_file() and path.name != ".package-lock.json":
                paths.append(path)
        stage = folder / "result"
        with stage.open("wb") as stream, gzip.GzipFile(filename="",fileobj=stream,mode="wb",mtime=0) as gz, \
                tarfile.open(fileobj=gz,mode="w|",format=tarfile.GNU_FORMAT) as out:
            def add(name, data, mode=0o644):
                if name in files or not data and name == "bin/node":
                    raise ValueError(name)
                info = tarfile.TarInfo(name)
                info.mode, info.size = mode, len(data)
                out.addfile(info, io.BytesIO(data))
                files[name] = hashlib.sha256(data).hexdigest()
            with tarfile.open(fileobj=io.BytesIO(obtain(NODE+".tar.xz",cache)),mode="r:xz") as node:
                for filename, target in (("bin/node", "bin/node"), ("LICENSE","Node.LICENSE")):
                    entry = node.getmember(NODE+"/"+filename)
                    if not entry.isfile():
                        raise ValueError("unexpected Node.js archive")
                    add(target, node.extractfile(entry).read(), 0o755 if target == "bin/node" else 0o644)
            for path in paths:
                add(path.relative_to(folder).as_posix(), path.read_bytes())
            add("SHA256SUMS", "".join(f"{digest}  {name}\n" for name,digest in sorted(files.items())).encode())
        stage.rename(output)
    digest = hashlib.sha256(output.read_bytes()).hexdigest()
    output.with_name(output.name+".sha256").write_text(f"{digest}  {output.name}\n")
    print(output.name, len(files), digest)


if __name__ == "__main__":
    cli = argparse.ArgumentParser(description=__doc__)
    cli.add_argument("output", type=Path)
    cli.add_argument("--cache", type=Path)
    args = cli.parse_args()
    build(args.output, args.cache)
