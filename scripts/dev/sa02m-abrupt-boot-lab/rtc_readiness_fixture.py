#!/usr/bin/env python3
"""Exercise the shipped decision body with shell functions only, no RTC/clock I/O."""
import json
from pathlib import Path
import subprocess
import sys
import tempfile

anchor='\n# ── NTP sync status'
src=(Path(sys.argv[1])/'etc/sa02m-rtc-sync.sh').read_text()
assert src.count(anchor)==1
body=src[src.index(anchor):]
assert 'sa02m_rtc_load_lib && sync_rtc_from_system' in body
results={}
for label,stratum,rtc,fake in (("normal",2,0,0),("no_ntp",0,0,0),("both_writes_fail",2,17,18)):
    # Only the small audited decision body is invoked. Every side effect is stubbed.
    stubs=f"""
set -u
chronyc() {{ printf 'Stratum : {stratum}\\n'; }}
date() {{ printf 'FIXTURE_CLOCK'; }}
logger() {{ printf 'FIXTURE_LOG %s\\n' "$*"; }}
log() {{ logger "$*"; }}
fake-hwclock() {{ printf 'FIXTURE_FAKE_CLOCK\\n'; return {fake}; }}
sync_rtc_from_system() {{ printf 'FIXTURE_RTC_WRITE\\n'; return {rtc}; }}
sa02m_rtc_load_lib() {{ return 0; }}
"""
    with tempfile.TemporaryDirectory() as d:
        result=subprocess.run(["/bin/bash","--noprofile","--norc","-s"],cwd=d,input=(stubs+body).encode(),
                              stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=5,
                              env={"PATH":"/usr/bin:/bin","LC_ALL":"C"})
    out=result.stdout.decode()
    results[label]={"exit_code":result.returncode,"rtc_attempted":"FIXTURE_RTC_WRITE" in out,
                    "fake_clock_attempted":"FIXTURE_FAKE_CLOCK" in out,
                    "failed_logged":out.count("fail")+(out.count("FAILED")),"mock_only":True}
assert results["no_ntp"]["rtc_attempted"]
assert results["both_writes_fail"]["exit_code"]==0
print(json.dumps(results,indent=2))
