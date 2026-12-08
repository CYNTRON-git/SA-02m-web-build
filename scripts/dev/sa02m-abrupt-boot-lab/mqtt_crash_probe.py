#!/usr/bin/env python3
"""Crash-only rehearsal: staged SA sources, loopback Mosquitto, inert Modbus.

The parent creates all subprocesses and signals only their Popen handles. It
does not call systemctl or open an actual tty. A release gap is a structured
finding, not a harness failure; runtime/fixture errors raise.
"""
from __future__ import annotations

import argparse
import contextlib
import hashlib
import json
import os
from pathlib import Path
import runpy
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from types import SimpleNamespace

DEVICE = "fixture-meter"
BASE = f"/devices/{DEVICE}"
BRIDGE = "/devices/fixture-bridge"
SN = BASE + "/controls/serial"
SN_ERROR = SN + "/meta/error"
CHILD_ERROR = BASE + "/meta/error"
BRIDGE_ERROR = BRIDGE + "/meta/error"
CONNECTION = BRIDGE + "/controls/connection"
SESSION = BRIDGE + "/meta/session"
CONTROL = BASE + "/controls/test_output/on"
POWER_ON = "235596386"
NEXT_SAMPLE = "235596389"


def sha(path):
    return hashlib.sha256(Path(path).read_bytes()).hexdigest()


def read_control(root):
    return json.loads((root / "controller.json").read_text())


def record(root, kind, value=None):
    line = json.dumps({"kind":kind, "value":value, "pid":os.getpid()}) + "\n"
    with (root / "journal.jsonl").open("a") as out:
        out.write(line)
        out.flush()
        os.fsync(out.fileno())


def child_main(source, root):
    """Run the actual __main__ with one instrumented, non-tty poll target."""
    module = source / "opt/sa02m-modbus-mqtt"
    sys.path.insert(0, str(module))
    import bridge_serial

    class InertPort:
        def __init__(self):
            self.coil = False

        def read_input_registers(self, unit, start, qty):
            ctrl = read_control(root)
            if not ctrl["online"]:
                raise IOError("fixture silent")
            if (unit, start, qty) != (1, 10, 2):
                raise AssertionError(f"unexpected fake request {unit,start,qty}")
            n = ctrl["sample"]
            return [n >> 16, n & 0xFFFF]

        def read_coils(self, unit, start, qty):
            if not read_control(root)["online"]:
                raise IOError("fixture silent")
            if (unit, start, qty) != (1, 20, 1):
                raise AssertionError("unexpected coil read")
            return [int(self.coil)]

        def write_coil(self, unit, start, value):
            if (unit, start) != (1, 20):
                raise AssertionError("unexpected coil write")
            self.coil = bool(value)
            record(root, "inert_wire_write", int(self.coil))

    port = InertPort()
    bridge_serial.get_port = lambda *a, **k: port
    original = bridge_serial.WritebackWorker.for_port
    def select_worker(key):
        if not read_control(root)["allow_jobs"]:
            # Model a job waiting behind a blocked port worker. The actual
            # callback, topic admission and _wb_submit execute unchanged.
            return SimpleNamespace(submit=lambda _, job: record(root, "queued_not_started"))
        return original(key)
    bridge_serial.WritebackWorker.for_port = select_worker
    record(root, "bridge_exec")
    runpy.run_path(str(module / "modbus_mqtt_bridge.py"), run_name="__main__")


def await_value(fun, *, desc, timeout=9):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if result := fun():
            return result
        time.sleep(.025)
    raise AssertionError(f"timed out: {desc}")


class Lab:
    def __init__(self, path, source, broker_binary, *, persistence):
        self.path, self.source, self.binary = path, source, broker_binary
        self.persistence = persistence
        self.broker = self.bridge = None
        self.events = []
        self.proxy = None
        self.sample_fixtures = None
        self.bridge_number = 0
        self.broker_number = 0
        self.last = {}
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            self.port = sock.getsockname()[1]
        templates = path / "templates"
        templates.mkdir()
        (templates / "config-abrupt.json").write_text(json.dumps({"device":{"name":"Inert fixture","channels":[
            {"name":"serial","reg_type":"input","address":10,"format":"u32","type":"text"},
            {"name":"test_output","reg_type":"coil","address":20,"type":"switch","readonly":False}
        ]}}))
        self.control(True)

    def control(self, online, sample=int(POWER_ON), allow_jobs=True):
        temp = self.path / "controller.tmp"
        temp.write_text(json.dumps(dict(online=online,sample=sample,allow_jobs=allow_jobs)))
        temp.replace(self.path / "controller.json")

    def start_broker(self):
        if self.broker is not None:
            raise AssertionError("broker already started")
        opts = [f"listener {self.port} 127.0.0.1", "allow_anonymous true", "log_type error",
                f"persistence {'true' if self.persistence else 'false'}"]
        if self.persistence:
            opts += [f"persistence_location {self.path}/", "autosave_interval 3600"]
        cfg = self.path / "broker.conf"
        cfg.write_text("\n".join(opts) + "\n")
        self.broker_number += 1
        self.broker_log = self.path / f"broker{self.broker_number}.log"
        with self.broker_log.open("wb") as fd:
            self.broker = subprocess.Popen([str(self.binary), "-c", str(cfg)], stdout=fd, stderr=fd)
        def connected():
            if self.broker.poll() is not None:
                raise AssertionError(self.broker_log.read_text())
            try:
                with socket.create_connection(("127.0.0.1", self.port), timeout=.1):
                    return True
            except OSError:
                return False
        await_value(connected, desc="real broker TCP socket")
        self.events.append("broker_started")

    def checkpoint(self):
        dest = self.path / "mosquitto.db"
        old = dest.stat().st_mtime_ns if dest.exists() else 0
        self.broker.send_signal(signal.SIGUSR1)
        await_value(lambda: dest.is_file() and dest.stat().st_size>64 and dest.stat().st_mtime_ns != old,
                    desc="broker persisted a complete retained checkpoint")
        self.events.append("retained_checkpoint_committed")

    def start_bridge(self):
        self.bridge_number += 1
        cfg = self.path / "bridge.yaml"
        cfg.write_text(json.dumps({"mqtt":{"broker":"127.0.0.1","port":self.proxy.port if self.proxy else self.port,
            "client_id":"fixture-crash-bridge","bridge_device_id":"fixture-bridge","reconnect_delay_s":1,
            "mqtt_ack_timeout_s":3, "max_unchanged_interval":.3},
            "devices":[{"type":"template","template":"abrupt","id":DEVICE,"port":"/dev/COM2","address":1,
                "fast_modbus":False,"poll_s":.13,"offline_after_fails":1,"backoff_base_s":.12,"backoff_max_s":.25}]}))
        self.bridge_log = self.path / f"bridge{self.bridge_number}.log"
        env = {**os.environ, "PYTHONDONTWRITEBYTECODE":"1","SA02M_MQTT_CONFIG":str(cfg),
            "SA02M_MQTT_LIVE_CACHE":str(self.path / "run-cache"),
            "SA02M_WB_TEMPLATES_DIR":str(self.path / "templates"),
            "SA02M_MQTT_SCAN_LEASE_SOCK":str(self.path / "scan.sock"),
            "WATCHDOG_USEC":"0","NOTIFY_SOCKET":""}
        with self.bridge_log.open("wb") as fd:
            self.bridge = subprocess.Popen([sys.executable, "-B", __file__, "--child", str(self.source), str(self.path)],
                                           stdout=fd, stderr=fd, env=env)
        await_value(lambda: any(r["kind"]=="bridge_exec" and r["pid"]==self.bridge.pid for r in self.journal()),
                    desc="actual bridge service entrypoint spawned")
        self.events.append("bridge_started")

    def kill(self, subject):
        assert subject in ("bridge", "broker")
        process = getattr(self, subject)
        process.kill()
        rc = process.wait(timeout=4)
        assert rc == -signal.SIGKILL, (subject,rc)
        setattr(self, subject, None)
        self.events.append(subject+"_sigkill")

    def journal(self):
        p = self.path / "journal.jsonl"
        return [json.loads(line) for line in p.read_text().splitlines() if line] if p.exists() else []

    def fixture(self):
        if self.sample_fixtures is None:
            sys.path.insert(0,str(self.source / "opt/sa02m-modbus-mqtt/tests"))
            import test_mqtt_reconnect_broker
            self.sample_fixtures = test_mqtt_reconnect_broker
        return self.sample_fixtures

    def snapshot(self):
        self.last = self.fixture().retained(self.port)
        return self.last

    def expect(self, values, missing=()):
        def match():
            snap = self.snapshot()
            if all(snap.get(t)==payload for t,payload in values.items()) and not any(t in snap for t in missing):
                return snap
            return None
        try:
            return await_value(match, desc=f"retained {list(values)} absence {missing}")
        except AssertionError as exc:
            files = [self.path/f"bridge{i}.log" for i in range(1,self.bridge_number+1)] + \
                    [self.path/f"broker{i}.log" for i in range(1,self.broker_number+1)]
            raise AssertionError(f"{exc}; last={self.last}; fixture output={[p.read_text()[-2100:] for p in files]}") from exc

    def publish(self, retain=False):
        self.fixture().publish_fixture(self.port, CONTROL, "1", retain=retain)

    def count(self, what):
        return sum(r["kind"]==what for r in self.journal())

    def close(self):
        for subject in ("bridge","broker"):
            process = getattr(self,subject)
            if process is not None:
                process.terminate()
                try:
                    process.wait(timeout=4)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait(timeout=2)
        if self.proxy is not None:
            self.proxy.close()


def bridge_crash(lab):
    lab.start_broker()
    lab.control(True,allow_jobs=False)
    lab.start_bridge()
    old = lab.expect({SN:POWER_ON,CONNECTION:"1"},(SN_ERROR,CHILD_ERROR,BRIDGE_ERROR))
    # A legitimate ordinary command is admitted into the simulated pending
    # port queue, deliberately not released. It has no durable job storage.
    def queued():
        lab.publish()
        return lab.count("queued_not_started")
    await_value(queued,desc="ordinary command in paused fixture queue")
    assert lab.count("inert_wire_write")==0
    lab.kill("bridge")
    down = lab.expect({SN:POWER_ON,BRIDGE_ERROR:"r",CONNECTION:"1"},(SN_ERROR,CHILD_ERROR))
    assert down[SESSION]==old[SESSION]
    lab.publish(retain=True)
    lab.control(False)
    lab.start_bridge()
    waiting = lab.expect({SN:POWER_ON,SN_ERROR:"r",CHILD_ERROR:"r",CONNECTION:"1"},(BRIDGE_ERROR,))
    assert waiting[SESSION]!=old[SESSION]
    lab.control(True)
    lab.expect({SN:POWER_ON,CONNECTION:"1"},(SN_ERROR,CHILD_ERROR,BRIDGE_ERROR))
    time.sleep(.25)
    assert lab.count("inert_wire_write")==0, "queued/retained command resurrected"
    lab.publish()
    await_value(lambda:lab.count("inert_wire_write")==1,desc="new live command was accepted into inert Modbus")
    return {"core_recovered":True,"global_lwt":"r","old_connection_alone":"1",
            "child_error_during_outage":None,"normal_command_after_new_session":1,"stale_jobs":0}


def simultaneous(lab, broker_first):
    lab.start_broker()
    lab.start_bridge()
    old = lab.expect({SN:POWER_ON,CONNECTION:"1"},(SN_ERROR,CHILD_ERROR,BRIDGE_ERROR))
    if lab.persistence:
        lab.checkpoint()
    # Broker dies first, so it cannot process a LWT from the bridge.
    lab.kill("broker")
    lab.kill("bridge")
    lab.control(False)
    gap = False
    if broker_first:
        lab.start_broker()
        if lab.persistence:
            snap = lab.expect({SN:POWER_ON,CONNECTION:"1"},(SN_ERROR,CHILD_ERROR,BRIDGE_ERROR))
            assert snap[SESSION]==old[SESSION]
            gap = True
        else:
            assert all(t not in lab.snapshot() for t in (SN,CONNECTION,SESSION,BRIDGE_ERROR))
        lab.start_bridge()
    else:
        lab.start_bridge()  # broker delayed: no MQTT connection available
        await_value(lambda:(lab.path / "run-cache" / "_roster.json").is_file(),desc="bridge roster runtime is independent of broker")
        time.sleep(2.2)
        assert lab.bridge.poll() is None
        lab.start_broker()
    pre_read = lab.expect({SN_ERROR:"r",CHILD_ERROR:"r",CONNECTION:"1",**({SN:POWER_ON} if lab.persistence else {})},
                          (BRIDGE_ERROR,) if lab.persistence else (BRIDGE_ERROR,SN))
    assert pre_read[SESSION]!=old[SESSION]
    lab.control(True,int(NEXT_SAMPLE))
    latest = lab.expect({SN:NEXT_SAMPLE,CONNECTION:"1"},(SN_ERROR,CHILD_ERROR,BRIDGE_ERROR))
    assert latest[SESSION]==pre_read[SESSION]
    return {"core_recovered":True,"old_retained_visible_without_any_error_before_bridge":gap,
            "snapshot_persistence":lab.persistence,"startup_order":"broker_first" if broker_first else "bridge_first"}


def cut_during_ack(lab):
    lab.start_broker()
    lab.proxy = lab.fixture().HoldOneAck(lab.port)
    lab.control(False)
    lab.start_bridge()
    initial = lab.expect({SN_ERROR:"r",CHILD_ERROR:"r",CONNECTION:"1"},(SN,BRIDGE_ERROR))
    lab.proxy.armed.set()
    lab.control(True)
    assert lab.proxy.dropped.wait(3), "test must withhold actual broker PUBACK"
    lab.kill("bridge")
    held = lab.expect({SN:POWER_ON,SN_ERROR:"r",BRIDGE_ERROR:"r"})
    assert held[SESSION]==initial[SESSION]
    lab.control(False)
    lab.start_bridge()
    new = lab.expect({SN:POWER_ON,SN_ERROR:"r",CHILD_ERROR:"r",CONNECTION:"1"},(BRIDGE_ERROR,))
    assert new[SESSION]!=initial[SESSION]
    lab.control(True,int(NEXT_SAMPLE))
    lab.expect({SN:NEXT_SAMPLE,CONNECTION:"1"},(SN_ERROR,CHILD_ERROR,BRIDGE_ERROR))
    return {"core_recovered":True,"real_puback_withheld":True,
            "unacknowledged_read_value_never_unqualified_on_initial_topic":True}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source",type=Path,required=True)
    parser.add_argument("--mosquitto",type=Path,required=True)
    parser.add_argument("--scenario",choices=("bridge_only","both_broker_first_persistent",
        "both_broker_first_empty","both_bridge_first_persistent","bridge_inflight_puback"),action="append")
    parser.add_argument("--report",type=Path,required=True)
    args = parser.parse_args()
    if args.source.is_file() or not (args.source/"opt/sa02m-modbus-mqtt/bridge_mqtt_session.py").is_file():
        raise ValueError("must pass a composed read-only source tree")
    if os.geteuid()==0:
        raise ValueError("run fixture broker as an unprivileged test user")
    scenarios = [("bridge_only",True,bridge_crash),
                 ("both_broker_first_persistent",True,lambda l:simultaneous(l,True)),
                 ("both_broker_first_empty",False,lambda l:simultaneous(l,True)),
                 ("both_bridge_first_persistent",True,lambda l:simultaneous(l,False)),
                 ("bridge_inflight_puback",True,cut_during_ack)]
    report = {"scope":"SIGKILL on processes spawned for this test only; files and loopback; no UART, power, host services, or deployed broker",
              "stage_receipt_sha256":sha(args.source.parent/"stage-receipt.json") if (args.source.parent/"stage-receipt.json").exists() else None,
              "mqtt_session_sha256":sha(args.source/"opt/sa02m-modbus-mqtt/bridge_mqtt_session.py"),
              "entry_sha256":sha(args.source/"opt/sa02m-modbus-mqtt/modbus_mqtt_bridge.py"),
              "mosquitto_binary_sha256":sha(args.mosquitto),"scenarios":[]}
    def save():
        args.report.write_text(json.dumps(report,indent=2)+"\n")
    for name,persistence,execute in scenarios:
        if args.scenario and name not in args.scenario:
            continue
        with tempfile.TemporaryDirectory(prefix="cyntron-abrupt-") as work:
            lab = Lab(Path(work),args.source.resolve(),args.mosquitto.resolve(),persistence=persistence)
            try:
                result = execute(lab)
                report["scenarios"].append({"name":name, "outcome":"observed", "events":lab.events, **result})
                save()
                print(name,result,flush=True)
            except Exception:
                report["scenarios"].append({"name":name,"outcome":"harness_failure","events":lab.events})
                save()
                raise
            finally:
                lab.close()


if __name__=="__main__":
    if len(sys.argv)==4 and sys.argv[1]=="--child":
        child_main(Path(sys.argv[2]),Path(sys.argv[3]))
    else:
        main()
