#!/usr/bin/env python3
"""Read-only hardware boot evidence: service state is not functional acceptance."""
from __future__ import annotations
import argparse
import hashlib
import json
from pathlib import Path
import re
import subprocess
import sys
import time

NAME=re.compile(r"[A-Za-z0-9._@:-]{1,120}\.(service|timer|path|mount)\Z")
WORD=re.compile(r"[a-z0-9_-]{1,64}\Z")
KEYS=("Id","LoadState","ActiveState","SubState","Result","UnitFileState",
      "NRestarts","ExecMainStatus","ActiveEnterTimestampMonotonic",
      "ExecMainStartTimestampMonotonic","Type","ConditionResult",
      "AssertResult","ExecMainCode")
LABEL=re.compile(r"[A-Za-z0-9_.-]{1,48}\Z")
HASH=re.compile(r"[a-f0-9]{64}\Z")
SERVICE_STATES={"active","inactive","failed","activating","deactivating","reloading","maintenance"}
FILE_STATES={"enabled","enabled-runtime","linked","linked-runtime","alias","masked","masked-runtime","static","disabled","indirect","generated","transient","bad"}

def textfile(p,limit=16384):
    try:
        with p.open("rb") as f:
            s=f.read(limit+1)
        if len(s)>limit:
            return None
        return s.decode("ascii").strip()
    except (OSError,ValueError):
        return None

def exact_enum(raw,values=None):
    if isinstance(raw,str) and WORD.fullmatch(raw) and (values is None or raw in values):
        return raw
    return None

def num(raw):
    return int(raw) if isinstance(raw,str) and re.fullmatch(r"-?\d{1,15}",raw) else None

def unit_report(name, runner):
    try:
        rc,out=runner(["systemctl","--no-pager","show","--property="+",".join(KEYS),name],timeout=3)
    except (OSError,subprocess.TimeoutExpired):
        return {"query":"unavailable"}
    if not isinstance(out,str) or len(out)>20000:
        return {"query":"unavailable"}
    d={}
    for line in out.splitlines():
        k,sep,v=line.partition("=")
        if not sep or k not in KEYS or k in d:
            continue
        d[k]=v
    # Failed or inaccessible D-Bus without an ID isn't proof of an inactive unit.
    if d.get("Id") is None or not NAME.fullmatch(d["Id"]):
        return {"query":"unavailable"}
    if d.get("Id") != name and exact_enum(d.get("UnitFileState")) not in {"alias","linked","linked-runtime"}:
        return {"query":"unexpected_identity"}
    load=exact_enum(d.get("LoadState"))
    if rc!=0 and load!="not-found":
        return {"query":"unavailable"}
    obj={"query":"observed","load":load,"active":exact_enum(d.get("ActiveState"),SERVICE_STATES),
         "sub":exact_enum(d.get("SubState")),"result":exact_enum(d.get("Result")),
         "install":exact_enum(d.get("UnitFileState"),FILE_STATES),"type":exact_enum(d.get("Type"))}
    for key in ("NRestarts","ExecMainStatus","ActiveEnterTimestampMonotonic","ExecMainStartTimestampMonotonic","ExecMainCode"):
        obj[key]=num(d.get(key))
    for k in ("ConditionResult","AssertResult"):
        raw=d.get(k)
        obj[k]=raw if raw in ("yes","no") else None
    return obj

def actual_runner(argv,timeout):
    r=subprocess.run(argv,stdin=subprocess.DEVNULL,stdout=subprocess.PIPE,stderr=subprocess.DEVNULL,
                     text=True,encoding="utf-8",errors="replace",timeout=timeout,check=False)
    return r.returncode,r.stdout

def proc_observe(root):
    sysroot=root/"sys/class"
    nic={}
    for name in ("eth0","eth1"):
        p=sysroot/"net"/name
        if p.is_dir():
            nic[name]={"operstate":exact_enum(textfile(p/"operstate")),"carrier":num(textfile(p/"carrier"))}
    devices={"rtc":[p.name for p in sorted((sysroot/"rtc").glob("rtc[0-9]*"))
                    if re.fullmatch(r"rtc\d{1,2}",p.name)],
             "watchdog":{},"mmc_nodes":[]}
    for p in sorted((sysroot/"watchdog").glob("watchdog[0-9]*")):
        if re.fullmatch(r"watchdog\d{1,2}",p.name):
            devices["watchdog"][p.name]={"state":exact_enum(textfile(p/"state")),
                "bootstatus":num(textfile(p/"bootstatus")),"timeout":num(textfile(p/"timeout"))}
    for p in sorted((sysroot/"block").glob("mmcblk*")):
        if re.fullmatch(r"mmcblk\d{1,2}",p.name):
            devices["mmc_nodes"].append(p.name)
    rootfs=None
    data=textfile(root/"proc/self/mountinfo",4*1024*1024)
    if data:
        for line in data.splitlines():
            left,sep,right=line.partition(" - ")
            l,r=left.split(),right.split()
            if sep and len(l)>5 and l[4]=="/" and r:
                rootfs={"type":exact_enum(r[0]),"read_only":"ro" in l[5].split(",")}
    uptime=textfile(root/"proc/uptime",256)
    seconds=None
    if uptime:
        val=uptime.split()[0]
        if re.fullmatch(r"\d{1,12}(?:\.\d{1,6})?",val):
            seconds=float(val)
    uuid=textfile(root/"proc/sys/kernel/random/boot_id",80)
    boot=hashlib.sha256(uuid.encode()).hexdigest() if uuid and re.fullmatch(r"[a-f0-9-]{36}",uuid) else None
    return {"boot_id_sha256":boot,"uptime_s":seconds,"interfaces":nic,"hardware_presence":devices,"rootfs":rootfs}

def boot_marker(runner):
    try:
        rc,out=runner(["journalctl","-b","--no-pager","-t","sa02m-pre-start","-n","120","-o","cat"],timeout=3)
    except (OSError,subprocess.TimeoutExpired):
        return "unavailable"
    if rc!=0 or not isinstance(out,str) or len(out)>50000:
        return "unavailable"
    lines=out.splitlines()
    clean=any(x.startswith("prev shutdown: CLEAN (") for x in lines)
    unexpected=any(x.startswith("REBOOT REASON: unexpected") and
        "no clean-shutdown marker" in x for x in lines)
    if clean and unexpected:
        return "conflicting_marker_messages"
    if unexpected:
        return "missing_clean_shutdown_marker"
    return "clean_marker_observed" if clean else "marker_message_not_observed"

def classify(obj, required):
    notices=[]
    for name in sorted(required):
        u=obj.get(name,{})
        if u.get("query")!="observed":
            notices.append((name,"status_unavailable"))
        elif u.get("load")!="loaded":
            notices.append((name,"not_loaded"))
        elif u.get("ConditionResult")=="no" or u.get("AssertResult")=="no":
            notices.append((name,"condition_or_assertion_not_met"))
        elif u.get("active")=="failed" or u.get("result") not in (None,"success"):
            notices.append((name,"unit_failed"))
        elif u.get("active")!="active" and not (
            u.get("type")=="oneshot" and u.get("active")=="inactive"
            and u.get("result")=="success" and u.get("ExecMainStatus")==0
            and u.get("ExecMainStartTimestampMonotonic",0) not in (None,0)):
            notices.append((name,"not_started_or_pending"))
        elif u.get("NRestarts",0) not in (None,0):
            notices.append((name,"service_restarted_check_history"))
    return notices

def assemble(table,expects,root,label,runner,before=None):
    if type(table) is not dict or table.get("format")!=1 or type(table.get("units")) is not dict:
        raise ValueError("invalid catalog")
    n=set(table["units"])|set(expects)
    if len(n)>140 or not all(type(k) is str and NAME.fullmatch(k) for k in n):
        raise ValueError("invalid unit list")
    units={}
    stop=time.monotonic()+35
    for name in sorted(set(expects)) + sorted(n-set(expects)):
        units[name]=unit_report(name,runner) if time.monotonic()<stop else {"query":"scan_budget"}
    sysobs=proc_observe(root)
    sysobs["reported_previous_shutdown"]=boot_marker(runner)
    report={"scope":"service evidence only; no power-cycle or physical action performed by this tool",
            "label":label,"system":sysobs,"expected":sorted(expects),"units":units,
            "issues":classify(units,expects),
            "unexpected_failed":[k for k,u in units.items() if u.get("active")=="failed" and k not in expects],
            "functions_verified":False,"physical_power_cut_verified":False,"deployment_authorized":False}
    if not expects:
        report["issues"].append(("profile","expected services not provided"))
    if before is not None:
        previous=before.get("system",{}).get("boot_id_sha256")
        if before.get("label")!=label or not isinstance(previous,str) or not HASH.fullmatch(previous):
            report["issues"].append(("previous","label or boot evidence mismatch"))
        elif not sysobs["boot_id_sha256"] or previous==sysobs["boot_id_sha256"]:
            report["issues"].append(("boot","same or unknown boot ID"))
        else:
            report["boot_id_changed"]=True
        if before.get("expected") != sorted(expects):
            report["issues"].append(("profile","different expected services"))
    if not sysobs["boot_id_sha256"]:
        report["issues"].append(("boot","known boot ID missing"))
    if sysobs["rootfs"] is None or sysobs["rootfs"].get("read_only") is not False:
        report["issues"].append(("rootfs","not observed writable"))
    report["status"]=("BLOCKED" if report["issues"] or report["unexpected_failed"]
       else "UNITS_OBSERVED_FUNCTIONAL_CHECK_REQUIRED")
    return report

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--label",required=True)
    p.add_argument("--expect",action="append",default=[])
    p.add_argument("--before",type=Path)
    a=p.parse_args()
    try:
        if not LABEL.fullmatch(a.label):
            raise ValueError("invalid case label")
        table=json.loads(Path(__file__).with_name("boot-units.json").read_text())
        previous=None
        if a.before:
            if a.before.stat().st_size>256000:
                raise ValueError("prior report too large")
            previous=json.loads(a.before.read_text())
            if type(previous) is not dict or type(previous.get("system")) is not dict:
                raise ValueError("invalid prior report")
        r=assemble(table,a.expect,Path("/"),a.label,actual_runner,previous)
    except (OSError,ValueError,TypeError):
        print(json.dumps({"status":"BLOCKED","reason":"invalid input or inaccessible read","functions_verified":False}))
        return 3
    print(json.dumps(r,indent=2,ensure_ascii=False))
    return 3 if r["status"]=="BLOCKED" else 0
if __name__=="__main__":
    raise SystemExit(main())
