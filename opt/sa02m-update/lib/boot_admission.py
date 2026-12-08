"""Decide whether an ordered boot recovery may release the four UART units.

Called by the early root runner, while its transaction lock is held. Nothing
here manages services, creates a receipt, changes the journal or accesses I/O.
"""
import json
import os
from pathlib import Path
import sys
import re
import uuid

from . import state_security, transaction

PORTS = {"sa02m-port-coordinator", "sa02m-flasher", "sa02m-modbus-mqtt", "sa02m-serial-gateway"}


def unique(pairs):
    result = {}
    for key, value in pairs:
        if key in result:
            raise ValueError("duplicate transaction field")
        result[key] = value
    return result


def read(state):
    state_security.require_secure_state(state)
    path = state / "transaction.json"
    if not path.exists():
        return None
    if path.stat().st_size > 65536:
        raise ValueError("oversized transaction")
    row = transaction.validate_transaction(json.loads(path.read_bytes(), object_pairs_hook=unique))
    if type(row["schema_version"]) is not int or row["id"] not in (str(uuid.UUID(row["id"])), uuid.UUID(row["id"]).hex):
        raise ValueError("invalid transaction identity")
    if row["stage"] in {"done", "rolled_back", "idle", "cancelled", "error"}:
        expected = {"done": "success", "rolled_back": "rolled_back", "cancelled": "cancelled",
                    "idle": "pending", "error": "failed"}[row["stage"]]
        if row["result"] != expected:
            raise ValueError("contradictory terminal state")
    elif row["result"] != "pending":
        raise ValueError("contradictory nonterminal state")
    if row["stage"] in {"done", "rolled_back"}:
        if not isinstance(row.get("finished_at"), str) or not re.fullmatch(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z", row["finished_at"]):
            raise ValueError("terminal journal lacks completion record")
        if row["operation"] == "update" and row["stage"] == "done" and not complete_counts(row):
            raise ValueError("completed update lacks deployment accounting")
    if "port_services" in row:
        snapshot = row["port_services"]
        if not isinstance(snapshot, dict) or set(snapshot) != PORTS or any(type(v) is not bool for v in snapshot.values()):
            raise ValueError("incomplete or ambiguous port snapshot")
    for field in ("port_restore_pending", "boot_verify_pending"):
        if field in row and type(row[field]) is not bool:
            raise ValueError("invalid pending flag")
    if row.get("port_restore_pending") and row["stage"] != "rolling_back":
        raise ValueError("unresolved port restoration")
    return row


def complete_counts(row):
    return (type(row.get("files_total")) is int and type(row.get("files_done")) is int
            and 0 < row["files_total"] == row["files_done"] and isinstance(row.get("target_version"), str)
            and bool(row["target_version"]))


def check_deploy_manifest(state, row):
    # The GitHub overlay has no .sa02m archive (payload.size=0); validate the
    # deployed item projection common to both sources, including install-profile
    # exclusion. This does not reverify file contents or a package signature.
    meta = state / "staging" / row["id"] / "meta"
    manifest = json.loads((meta / "manifest.json").read_bytes(), object_pairs_hook=unique)
    if (manifest.get("schema_version") != 1 or manifest.get("product") != "SA-02m"
            or manifest.get("model") != "A40i" or manifest.get("arch") != "armv7l"
            or manifest.get("version") != row["target_version"] or not isinstance(manifest.get("deploy"), list)
            or not isinstance(manifest.get("services", {}).get("health"), dict)):
        raise ValueError("missing or inconsistent staged deploy manifest")
    excludes = meta / "profile.exclude"
    pats = excludes.read_text().splitlines() if excludes.exists() else []
    kept = 0
    for item in manifest["deploy"]:
        if not isinstance(item, dict) or not all(isinstance(item.get(k), str) and item[k] for k in ("src", "dst", "mode", "owner")):
            raise ValueError("incomplete staged deploy item")
        if not any(item["dst"] == p or (p.endswith("/") and item["dst"].startswith(p)) for p in pats if p):
            kept += 1
    if row["files_total"] != kept:
        raise ValueError("manifest and transaction deployment counts disagree")


def preapply_witness(state, imaging, row, phase, cause):
    # Positive provenance from an explicit pre-deploy branch, bound to this
    # transaction. Zero counters alone, an error code or its text prove nothing.
    causes = {"recovered-before-deploy": {"uploaded", "validating", "cancelled"},
              "file-validator-rejected": {"validating"},
              "early-port-maintenance-refused": {"uploaded", "validating"}}
    if not row or row.get("operation") != "update" or phase not in causes.get(cause, set()):
        raise ValueError("unproven pre-deploy origin")
    if cause == "file-validator-rejected" and row.get("source") != "file":
        raise ValueError("not a file update")
    if any(type(row.get(k)) is not int or row[k] != 0 for k in ("files_done", "files_total")):
        raise ValueError("pre-deploy counters do not agree")
    if ("port_services" in row or row.get("rollback_archive") is not None
            or row.get("imaging_lock", False) is not False
            or row.get("runtime_wdt_prev_usec") not in (None, "")
            or row.get("boot_verify_pending") or row.get("port_restore_pending")):
        raise ValueError("journal carries a deploy or recovery hold")
    work = state / "staging" / row["id"]
    if any(os.path.lexists(p) for p in (state / "maintenance", state / "maintenance.tmp", imaging,
            work / "journal.jsonl", work / "deploy.items",
            state / "rollback" / ("pre-update-" + row["id"] + ".tar.gz"))):
        raise ValueError("pre-deploy disposition conflicts with durable deploy evidence")
    return {"version":1,"id":row["id"],"stage":phase,"origin":cause}


def preapply_error(state, imaging, row):
    receipt = row.get("predeploy_failure")
    if not isinstance(receipt, dict):
        raise ValueError("no pre-deploy witness for terminal failure")
    origin = receipt.get("origin")
    reason_codes = {"recovered-before-deploy": "E_POWER", "file-validator-rejected": "E_SIG",
                    "early-port-maintenance-refused": "E_BUSY"}
    if row.get("error_code") != reason_codes.get(origin):
        raise ValueError("pre-deploy error contradicts its receipt")
    if not row.get("finished_at") or receipt != preapply_witness(state, imaging, row, receipt.get("stage"), origin):
        raise ValueError("pre-deploy receipt no longer matches")
    return "failed-before-deploy"


def decision(state, imaging, mode, old="", queued="0"):
    row = read(state)
    current = "-" if row is None else row["id"]
    if row is None and (os.path.lexists(state / "maintenance") or os.path.lexists(imaging)):
        raise ValueError("orphaned maintenance or imaging hold")
    if mode == "witness":
        return json.dumps(preapply_witness(state, imaging, row, row["stage"], old), separators=(",", ":"))
    if row is not None and row["stage"] == "error" and row.get("predeploy_failure") is not None:
        preapply_error(state, imaging, row)  # before cleanup can erase contradictory residue
    if mode == "before":
        # Captured under lock. A removed/replaced journal cannot turn recovery
        # into a clean no-transaction admission.
        return current
    if mode != "after" or current != old:
        raise ValueError("journal identity changed during recovery")
    if row is None:
        return "clear"
    stage = row["stage"]
    if stage == "error":
        return preapply_error(state, imaging, row)
    if stage in {"done", "rolled_back", "idle"} or (row["operation"] == "factory_reset" and stage == "cancelled"):
        if os.path.lexists(state / "maintenance") or os.path.lexists(imaging):
            raise ValueError("terminal journal still has a maintenance or imaging hold")
        return stage
    if row["operation"] == "update" and queued == "1":
        if stage == "verifying" and row.get("boot_verify_pending") is True:
            if complete_counts(row):
                check_deploy_manifest(state, row)
                return "complete-deploy-pending-health"
        if stage == "rolling_back" and row.get("port_restore_pending") is True:
            return "restored-files-pending-services"
    raise ValueError("no safe recovery disposition: " + stage)


def main(argv):
    try:
        print(decision(Path(argv[0]), Path(argv[1]), *argv[2:]))
    except Exception as exc:
        print("E_BOOT_WRITERS_BLOCKED: " + str(exc), file=sys.stderr)
        return 1
    return 0
