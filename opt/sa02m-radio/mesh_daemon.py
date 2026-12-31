"""Explicit local operator entry point. Never called by a CGI or the radio service."""
import gzip
import json
import os
from pathlib import Path
import re
import sys

DAEMON = "/usr/libexec/bluetooth/bluetooth-meshd"
REQUIRED = {"CRYPTO_USER_API_AEAD": "algif_aead", "CRYPTO_USER_API_HASH": "algif_hash",
            "CRYPTO_USER_API_SKCIPHER": "algif_skcipher"}


def arguments(adapter):
    key, hci = adapter["id"], adapter["port"]
    if (adapter.get("protocol") != "mesh" or adapter.get("stack") != "mesh" or adapter.get("issue")
            or not re.fullmatch("[0-9a-f]{16}", key) or not re.fullmatch(r"hci[0-9]{1,4}", hci)
            or not re.fullmatch(r"[0-9]{1,5}", adapter.get("generation", ""))):
        raise ValueError("invalid adapter")
    return [DAEMON, "--nodetach", "--io=generic:" + hci, "--storage=/var/lib/sa02m-mesh-" + key]


def proof_file(key):
    return Path("/run") / ("sa02m-mesh-" + key) / "binding.json"


def kernel_options():
    """Inspect available build evidence only; never open an AF_ALG socket."""
    config = Path("/proc/config.gz")
    if config.is_file():
        with gzip.open(config, "rt", encoding="ascii", errors="replace") as stream:
            return set(stream.read(2 * 1024 * 1024).splitlines())
    config = Path("/boot") / ("config-" + os.uname().release)
    if config.is_file():
        return set(config.read_text(encoding="ascii", errors="replace").splitlines())
    # Some ARM images ship neither config. Require actual kernel module
    # evidence, never an inference from the release string alone.
    manifest = Path("/lib/modules") / os.uname().release / "modules.builtin"
    builtins = set(manifest.read_text().splitlines()) if manifest.is_file() else set()
    return {f"CONFIG_{name}=y" for name, driver in REQUIRED.items()
            if (Path("/sys/module") / driver).is_dir() or f"kernel/crypto/{driver}.ko" in builtins}


def prerequisite(config):
    return all((f"CONFIG_{name}=y" in config or f"CONFIG_{name}=m" in config)
               and f"# CONFIG_{name} is not set" not in config for name in REQUIRED)


def main(key):
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    from discovery import scan

    if os.geteuid() != 0 or not re.fullmatch("[0-9a-f]{16}", key):
        raise SystemExit("Use the dedicated Mesh service and its exact adapter ID")
    if not prerequisite(kernel_options()):
        raise SystemExit("Kernel configuration lacks the API required by stock BlueZ Mesh")
    candidates = [d for d in scan() if d["id"] == key]
    if len(candidates) != 1:
        raise SystemExit("Mesh adapter not unique")
    device, = candidates
    args = arguments(device)
    proof = proof_file(key)
    for directory in (proof.parent, Path("/var/lib/sa02m-mesh-" + key)):
        info = directory.lstat()
        if not directory.is_dir() or directory.is_symlink() or info.st_uid or info.st_mode & 0o022:
            raise SystemExit("Unsafe service directory")
    # This binds even a USB controller lacking a factory serial to its current
    # enumeration. An old proof cannot be applied to a restarted process.
    with os.fdopen(os.open(proof, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_TRUNC, 0o644), "w") as f:
        os.fchmod(f.fileno(), 0o644)
        json.dump({"pid": os.getpid(), "adapter": device}, f)
    if device not in scan():
        raise SystemExit("Mesh adapter changed before start")
    os.execv(DAEMON, args)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit("Expected one Mesh adapter ID")
    main(sys.argv[1])
