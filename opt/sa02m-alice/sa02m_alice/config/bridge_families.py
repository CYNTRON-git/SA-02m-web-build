"""Bridge device families for consumers that cannot read the broker credentials."""

from __future__ import annotations

import json
import os
import stat
import tempfile

from ..common.config_store import file_fingerprint, file_revision
from .bridge_roster import PRODUCER, FamilyEvidence, MAX_BYTES, admitted_families, merge_families, parse_yaml, producer_scope, read_regular, yaml_devices

SOURCE = "/etc/sa02m-modbus-mqtt.yaml"
INDEX = "/run/sa02m-homekit-families/devices.json"


def producer_files():
    return producer_scope(PRODUCER)


def _index_revision(st):
    # Pre-refusal indices and indices verified under different endpoint rules
    # cannot authorize a command. Missing files get explicit placeholders.
    inputs = [file_fingerprint(path) for path in producer_files()]
    return [7, *file_revision(st), *(list(value) if value is not None else None for value in inputs)]


def write_index(source, destination):
    """Publish the exact source revision and redacted family evidence."""
    content, source_stat = read_regular(source)
    revision = _index_revision(source_stat)
    families = admitted_families(parse_yaml(content))
    if families is None or not families.publishable:
        raise ValueError("invalid bridge device list")
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(destination))
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as output:
            document = {"revision": revision, "led": families}
            if families.unidentified:
                document["unidentified"] = True
            if families.uncertain:
                document["uncertain"] = True
            if families.blocked:
                document["blocked"] = sorted(families.blocked)
            json.dump(document, output, separators=(",", ":"))
        os.chmod(tmp, 0o640)
        os.replace(tmp, destination)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def _read_index(source):
    try:
        content, _ = read_regular(INDEX)
        index = json.loads(content)
        revision = _index_revision(os.stat(source, follow_symlinks=False))
        if isinstance(index, dict) and index.get("revision") == revision:
            families = index.get("led")
            unidentified = index.get("unidentified", False)
            uncertain = index.get("uncertain", False)
            blocked = index.get("blocked", [])
            if (type(unidentified) is bool and type(uncertain) is bool and isinstance(families, dict)
                    and all(v is None or type(v) is bool for v in families.values())
                    and isinstance(blocked, list) and all(type(item) is str and item in families for item in blocked)
                    and len(blocked) == len(set(blocked))):
                return FamilyEvidence(families, unidentified=unidentified, blocked=blocked, uncertain=uncertain)
    except (OSError, ValueError, RecursionError):
        pass
    return None


def stale_owned_ids():
    """Old or stale redacted data may deny a known owner's writes, never allow them."""
    try:
        index = json.loads(read_regular(INDEX)[0])
        if not isinstance(index, dict):
            return frozenset()
        revision, families = index.get("revision"), index.get("led")
        if (not isinstance(revision, list) or not revision or type(revision[0]) is not int
                or revision[0] not in (2, 3, 4, 5, 6, 7) or not isinstance(families, dict)
                or not all(v is None or type(v) is bool for v in families.values())):
            return frozenset()
        return frozenset(name for name in families if name.strip())
    except (OSError, ValueError, RecursionError):
        return frozenset()


def load_families(paths, load_yaml):
    """Prefer the installed configuration, even when only its index is readable.

    The second result marks an inaccessible source with unknown ownership.
    An unreadable installed file must never be replaced by the package example.
    """
    for path in paths:
        try:
            st = os.stat(path, follow_symlinks=False)
        except FileNotFoundError:
            continue
        except OSError:
            return None, True
        if not stat.S_ISREG(st.st_mode) or st.st_size > MAX_BYTES:
            return None, True
        families = _read_index(path)
        if families is not None and not families.uncertain:
            return families, False
        if os.access(path, os.R_OK):
            # A readable consumer can retry a partial producer without
            # waiting for the privileged writer to replace a deny-only file.
            live = admitted_families(load_yaml(path))
            return (families if live is None else live), False
        if families is not None:
            return families, False
        return None, True
    return {}, False


def main():
    import sys

    if not os.path.exists(SOURCE):
        return
    import yaml
    try:
        write_index(SOURCE, INDEX)
    except FileNotFoundError:
        if os.path.exists(SOURCE):
            raise
    except (ValueError, UnicodeError, RecursionError, yaml.YAMLError):
        # The raw document and parser exceptions may carry broker credentials.
        print("Unreadable bridge device list; index not refreshed", file=sys.stderr)


if __name__ == "__main__":
    main()
