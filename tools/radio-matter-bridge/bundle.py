#!/usr/bin/env python3
"""Build an optional compact ARM variant from the verified pack-arm staging tree."""
from __future__ import annotations

import argparse
import gzip
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import tarfile
import tempfile


HERE = Path(__file__).resolve().parent
ENTRY = Path("opt/sa02m-matter-bridge")


def digest(file):
    state = hashlib.sha256()
    with file.open("rb") as stream:
        for data in iter(lambda: stream.read(1024*1024), b""):
            state.update(data)
    return state.hexdigest()


def files(folder):
    for item in sorted(folder.rglob("*")):
        if item.is_symlink():
            raise RuntimeError("Unexpected symlink")
        if item.is_file():
            yield item.relative_to(folder)


def manifest(root, destination, paths):
    with destination.open("x", encoding="utf8") as out:
        for name in sorted(paths):
            print(digest(root / name), name.as_posix(), sep="  ", file=out)


def verify(root):
    checks = (root/"SHA256SUMS").read_text().splitlines()
    expected = [digest(root/file)+"  "+file.as_posix()
                for file in files(root) if file.as_posix() != "SHA256SUMS"]
    if expected != checks:
        raise RuntimeError("The input staging tree changed")
    for name in ("bridge.mjs", "model.mjs", "attestation.mjs", "identity-policy.mjs", "package-lock.json", "package.json"):
        if digest(root/ENTRY/name) != digest(HERE.parents[1]/ENTRY/name):
            raise RuntimeError("Build pack-arm again for the current sources")
    return root/ENTRY


def build(src, dest, meta):
    with tempfile.TemporaryDirectory(prefix="sa-matter-builder-") as directory:
        work = Path(directory)
        for name in ("package.json", "package-lock.json"):
            shutil.copyfile(HERE/"builder"/name, work/name)
        subprocess.run(["npm", "ci", "--include=optional", "--ignore-scripts",
                        "--no-fund", "--no-audit"], cwd=work, check=True)
        # The optional Bun driver is lazy. Splitting keeps its dynamic import
        # out of the Node module graph. Keep behavior names for matter.js.
        subprocess.run([
            work/"node_modules/.bin/esbuild", "bridge.mjs", "--bundle", "--format=esm", "--platform=node",
            "--target=node22", "--external:bun:sqlite", "--keep-names", "--minify-whitespace",
            "--minify-syntax", "--legal-comments=linked", "--metafile="+str(meta), "--splitting",
            "--out-extension:.js=.mjs", "--outdir="+str(dest),
        ], check=True, cwd=src)
        shutil.copyfile(work/"node_modules/esbuild/LICENSE.md", dest/"ESBUILD-LICENSE.md")
        shutil.copyfile(work/"package-lock.json", dest/"builder-lock.json")
        # Normalize build paths so the retained module inventory does not
        # disclose host directories.
        raw = json.loads(meta.read_bytes())
        raw["outputs"] = {Path(k).name:v for k,v in raw["outputs"].items()}
        for value in raw["outputs"].values():
            for item in value.get("imports", []):
                if not item.get("external"):
                    item["path"] = Path(item["path"]).name
        meta.write_text(json.dumps(raw, separators=(",", ":"), sort_keys=True)+"\n")


def metadata(src, dest):
    for name in files(src):
        if name.name in ("node","package.json","package-lock.json","model.mjs") or \
                (name.as_posix().startswith("node_modules/@matter/dcl-data/") and
                 name.name in {"manifest.json","paa-roots.jsonl","cd-signers.jsonl"}) or \
                name.name.upper().startswith(("LICENSE","NOTICE","COPYING")):
            (dest/name).parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src/name, dest/name)
            if name.as_posix() == "bin/node":
                (dest/name).chmod(0o755)
            else:
                (dest/name).chmod(0o644)


def archive(root, names, filename):
    def stat(info):
        info.uid = info.gid = info.mtime = 0
        info.uname = info.gname = ""
        info.mode = 0o755 if info.name.endswith("/bin/node") else 0o644
        return info
    with filename.open("xb") as stream, gzip.GzipFile(filename="", fileobj=stream, mode="wb", mtime=0,
                                                        compresslevel=5) as zipped:
        with tarfile.open(fileobj=zipped,mode="w|") as out:
            for name in names:
                out.add(root/name, arcname=name.as_posix(), recursive=False, filter=stat)
    print(digest(filename), filename.name)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("staging",type=Path)
    parser.add_argument("new_output",type=Path)
    args = parser.parse_args()
    src = verify(args.staging.resolve(strict=True))
    if args.new_output.is_symlink():
        raise RuntimeError("Refusing a linked destination")
    args.new_output.mkdir()
    out = args.new_output.resolve(strict=True)
    dest = out/ENTRY
    dest.mkdir(parents=True)
    build(src,dest,dest/"esbuild-meta.json")
    parts = list(files(out))
    # The delta is intended only for an isolated, previously verified base.
    manifest(out,out/"SHA256SUMS.bundle",parts)
    archive(out,[Path("SHA256SUMS.bundle"),*parts],out/"delta.tgz")
    metadata(src,dest)
    runtime = [ENTRY/file for file in files(dest)]
    manifest(out,out/"SHA256SUMS",runtime)
    archive(out,[Path("SHA256SUMS"),*runtime],out/"runtime.tgz")


if __name__ == "__main__":
    main()
