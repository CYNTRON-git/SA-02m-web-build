#!/usr/bin/env python3
"""Prepare a local, immutable SA-02m site bundle from a signed update."""
from __future__ import annotations

import argparse
import base64
import html
import json
import sys
import tarfile
import tempfile
from pathlib import Path
from string import Template

ROOT = Path(__file__).resolve().parents[2]
TRUSTED_KEYS = ROOT / "etc/sa02m-update/trusted-keys"
LOGO = ROOT / "www/network_config/static/logo-vector_cyntron.svg"
TEMPLATE = Path(__file__).with_name("site.html.in")

sys.path.insert(0, str(ROOT / "opt/sa02m-update"))
from lib import PackageError  # noqa: E402
from lib.fit import validate_fit  # noqa: E402
from lib.site import MANIFEST_KEYS, validate_release  # noqa: E402
from lib.upload_receive import DEFAULT_MAX_FILE  # noqa: E402
from lib.validate_package import read_package_sha256, validate_package  # noqa: E402


def render_page(release: dict) -> str:
    values = {k: html.escape(str(v)) for k, v in release.items()}
    values["extension"] = Path(values["file"]).suffix
    values["compatibility"] = (
        "Для файла .fit нужна панель с поддержкой FIT для СА-02м. Она входит в выпуск 1.0.8.8 "
        "или устанавливается подготовительным комплектом. Образы Wiren Board несовместимы."
        if values["extension"] == ".fit" else
        "Используйте панель с поддержкой подписанных файлов .sa02m."
    )
    values["logo"] = base64.b64encode(LOGO.read_bytes()).decode("ascii")
    icon = LOGO.with_name("favicon_cyntron.svg")
    values["icon"] = base64.b64encode(icon.read_bytes()).decode("ascii")
    values["bytes"] = f"{release['size']:,}".replace(",", "\u202f")
    return Template(TEMPLATE.read_text(encoding="utf-8")).substitute(values)


def prepare_site(package: Path, out_dir: Path) -> dict:
    """Validate, hash and export the very same private copy of the input."""
    if out_dir.exists() or out_dir.is_symlink():
        raise FileExistsError(f"output must be a new directory: {out_dir}")
    if not package.is_file() or package.suffix not in {".sa02m", ".fit"}:
        raise ValueError("expected a .sa02m or .fit package")
    if not 0 < package.stat().st_size <= DEFAULT_MAX_FILE:
        raise ValueError("package is empty or exceeds 128 MiB")
    out_dir.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".sa02m-", dir=out_dir.parent) as tmp:
        staged = Path(tmp) / ("input" + package.suffix)
        with package.open("rb") as src, staged.open("xb") as dst:
            while chunk := src.read(1 << 20):
                if dst.tell() + len(chunk) > DEFAULT_MAX_FILE:
                    raise ValueError("package exceeds 128 MiB")
                dst.write(chunk)

        # Only the original download belongs in the index and public directory.
        signed = staged
        if package.suffix == ".fit":
            signed = Path(tmp) / "inner.sa02m"
            validate_fit(staged, package_out=signed, trusted_keys_dir=TRUSTED_KEYS)

        # Extraction also checks the payload's VERSION against the signed manifest.
        checked = Path(tmp) / "checked"
        info = validate_package(signed, trusted_keys_dir=TRUSTED_KEYS, extract_to=checked)
        if not (checked / "overlay/www/network_config/VERSION").is_file():
            raise ValueError("payload has no web VERSION")
        manifest = info["manifest"]
        if info["signature_key"] != manifest["signing_key_id"]:
            raise ValueError("manifest key ID does not match the signing key")
        release = validate_release({
            "schema": 1, "channel": "stable",
            **{k: manifest[k] for k in MANIFEST_KEYS},
            "file": f"SA-02m-update-{manifest['version']}{package.suffix}",
            "size": staged.stat().st_size,
            "sha256": read_package_sha256(staged),
        })

        public = Path(tmp) / "public"
        public.mkdir()
        name = release["file"]
        staged.rename(public / name)
        (public / (name + ".sha256")).write_bytes(f"{release['sha256']}  {name}\n".encode("ascii"))
        (public / "index.html").write_bytes(render_page(release).encode("utf-8"))
        (public / "index.json").write_bytes((json.dumps(release, indent=2) + "\n").encode("ascii"))
        public.rename(out_dir)
    return release


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("package", type=Path, help="Signed .sa02m or SA-02m application .fit")
    parser.add_argument("--out-dir", type=Path, required=True, help="New local directory")
    args = parser.parse_args()
    try:
        release = prepare_site(args.package, args.out_dir)
    except (PackageError, OSError, ValueError, tarfile.TarError, EOFError) as exc:
        parser.exit(1, f"Cannot prepare site bundle: {exc}\n")
    print(json.dumps(release, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
