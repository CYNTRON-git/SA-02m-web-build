#!/usr/bin/env python3
"""Exercise shipped recovery branches in a fresh temp directory with no systemctl."""
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import tempfile

root=Path(sys.argv[1])
p=root/'etc/sa02m-update-runner.sh'
s=p.read_text()
services=[p for p in (root/'etc').rglob('sa02m-update-recover.service') if p.is_file()]
assert len(services)==1
service=services[0].read_text()
assert re.search(r'^Before=.*sa02m-modbus-mqtt\.service.*$',service,re.M)
assert re.search(r'^Conflicts=sa02m-update\.service$',service,re.M)
keys=('txn_get','txn_patch','cmd_recover','recover_transaction')
bits=[]
for name in keys:
    m=re.search(r'^'+re.escape(name)+r'\(\) \{[^\n]*\n.*?^\}',s,re.M|re.S)
    assert m, name
    bits.append(m.group())
fixtures={
 "no_transaction":None,
 "applying_guard_failure":{"id":"fixture-txn","stage":"applying"},
 "factory_reset_journal_applying":{"id":"fixture-txn","stage":"applying","operation":"factory_reset"},
 "damaged_journal":"{",
}
results={}
for name,body in fixtures.items():
    with tempfile.TemporaryDirectory() as d:
        tx=Path(d)/'transaction.json'
        if body is not None:
            tx.write_text(body if isinstance(body,str) else json.dumps(body))
        stubs="""
set -euo pipefail
STATEDIR="$PWD"
TXN_FILE="$STATEDIR/transaction.json"
IMAGING_LOCK="$STATEDIR/imaging.lock"
log() { printf '%s\\n' "$*"; }
ensure_dirs() { :; }
migrate_legacy_state() { :; }
acquire_lock() { :; }
txn_exists() { [ -f "$TXN_FILE" ]; }
load_runtime_wdt_prev() { :; }
guard_boot_port_consumers() { printf 'MOCK_GUARD_FAILURE\\n'; return 1; }
acquire_port_maintenance() { printf 'UNEXPECTED_MAINTENANCE\\n'; return 97; }
cleanup_imaging_lock() { :; }
utc_now() { printf 'fixture timestamp'; }
# Forbid any real service management or disk synchronization.
systemctl() { printf 'UNEXPECTED_SYSTEMCTL\\n'; return 98; }
sync() { printf 'UNEXPECTED_SYNC\\n'; return 99; }
"""
        args=["/bin/bash","--noprofile","--norc","-s"]
        r=subprocess.run(args,cwd=d,env={"PATH":"/usr/bin:/bin","LC_ALL":"C"},timeout=8,
            input=(stubs+"\n"+"\n".join(bits)+"\ncmd_recover\n").encode(),
            stdout=subprocess.PIPE,stderr=subprocess.PIPE)
        out=r.stdout.decode()
        assert "UNEXPECTED_" not in out
        results[name]={"exit":r.returncode,"tried_mock_guard":"MOCK_GUARD_FAILURE" in out,
              "unknown_stage":"unknown stage" in out,"journal_exists_after":tx.exists(),
              "journal_retained_unchanged":tx.exists() and tx.read_text()==(body if isinstance(body,str) else json.dumps(body))}
assert results["no_transaction"]["exit"]==0
assert results["applying_guard_failure"]["exit"]!=0 and results["applying_guard_failure"]["journal_retained_unchanged"]
assert results["factory_reset_journal_applying"]["exit"]!=0
assert results["damaged_journal"]["exit"]!=0 and results["damaged_journal"]["journal_retained_unchanged"]
print(json.dumps({"boot_unit_before_orders_but_does_not_confirm_success":True,
    "systemd_boot_executed":False,"physical_power_cut":False,
    "runner_sha256":hashlib.sha256(p.read_bytes()).hexdigest(),"cases":results},indent=2))
