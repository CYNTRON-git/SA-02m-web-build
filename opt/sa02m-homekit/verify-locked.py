"""Validate the selected HomeKit venv during a normal installation or refresh."""
import hashlib
import importlib
import importlib.metadata
import json
from pathlib import Path
import platform
import re
import sys
import sysconfig


def verify(lock, manifest):
    if not sys.flags.isolated or sys.prefix == sys.base_prefix:
        raise ValueError("HomeKit needs an isolated venv interpreter")
    private = Path(sysconfig.get_path("platlib")).resolve()
    pins = dict(re.findall(r"^([a-z0-9-]+)==([^\s]+)", lock.read_text(), re.MULTILINE))
    for name in ("cryptography", "cffi", "pycparser"):
        dist = importlib.metadata.distribution(name)
        if dist.version != pins[name] or Path(dist.locate_file("")).resolve() != private:
            raise ValueError("HomeKit private distribution mismatch: " + name)

    modules = {}
    for name in ("cryptography", "cryptography.hazmat.bindings._rust", "_cffi_backend", "cffi", "pycparser"):
        module = importlib.import_module(name)
        path = Path(module.__file__).resolve(strict=True)
        if not path.is_relative_to(private):
            raise ValueError("HomeKit imports outside its venv: " + name)
        modules[name] = path

    native = json.loads(manifest.read_bytes())["groups"]["opcua"]["native"]
    from cryptography.hazmat.backends.openssl.backend import backend
    if backend.openssl_version_text().split()[:2] != ["OpenSSL", native["openssl"]]:
        raise ValueError("HomeKit OpenSSL version mismatch")
    if platform.machine() == "armv7l":
        for package, name in (("cffi", "_cffi_backend"), ("cryptography", "cryptography.hazmat.bindings._rust")):
            wanted = native["members"][package]
            path = modules[name]
            with path.open("rb") as stream:
                digest = hashlib.file_digest(stream, "sha256").hexdigest()
            if path.relative_to(private).as_posix() != wanted["path"] or digest != wanted["sha256"]:
                raise ValueError("HomeKit native member mismatch: " + package)
    importlib.import_module("pyhap.accessory_driver")
    importlib.import_module("segno")


if __name__ == "__main__":
    verify(Path(sys.argv[1]), Path(sys.argv[2]))
