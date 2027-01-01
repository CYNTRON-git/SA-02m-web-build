#!/usr/bin/env python3
"""Repeat simulated driver and consumer workloads inside a disposable Linux container."""
import argparse
from contextlib import suppress
import json
import os
from pathlib import Path
import re
import signal
import subprocess
import sys
import tempfile
import time


ROOT = Path(__file__).resolve().parents[2]
PYTEST = {"serial-gateway", "devices", "rs485-roster", "cloud-agent"}
BARE = {"modbus-mqtt", "port-coordinator", "phase-energy"}
SUITES = {
    "bus": (
        ("modbus-mqtt", 10, "uart_fifo_guard fmb_fairness device_availability bridge_tcp "
                            "template_event_readback scan_hold_neutral"),
        ("modbus-mqtt", 30, "fmb_events fmb_wire_wb fmb_ce_wb_wire led_fmb_wire template_event_cache "
                            "carel_poller mr_ai_apply_boundary"),
        ("modbus-mqtt", 10, "ce_power_poll ce_meter_link dtv_sensor_event_delivery fmb_dtv_wb_wire "
                            "mtd_link_parity wb_dali wb_output_commands mr_rtu_tcp_write_once "
                            "modbus_reply_correlation fmb_late_reply_drain template_block_read"),
        ("serial-gateway", 6, "exchange transport_lifecycle lease_retry"),
        ("port-coordinator", 12, "client_deadline gateway_status"),
        ("rs485-roster", 20, "aggregate observation_freshness polling_roster"),
        ("phase-energy", 20, "phase_energy"),
    ),
    "home": (
        ("rules", 20, "message_numeric loop_guards engine_v2 logic_persistence wb_dali_home"),
        ("alice", 12, "mqtt_link mqtt_reconnect_run state_sender wb_dali_mqtt mqtt_message_cost"),
        ("homekit", 14, "mqtt_link projection engine peers bridge_glue"),
        ("homeconnect", 6, "oauth_refresh_race budget unresponsive_cloud sse"),
        ("agent-api", 10, "events devices_ops"),
        ("cloud-agent", 6, "agent revoke_standdown"),
    ),
    "peripheral": (
        ("mqtt-snmp", 25, "bridge"),
        ("mqtt-opcua", 25, "gateway"),
        ("carel", 25, "carel_fan carel_ahu"),
        ("led", 25, "led_mb2ws effects_catalogue fx_aux_word"),
        ("spodes", 25, "hdlc wrapper transparent_link session_public"),
        ("audio", 3, "upload service_lightmusic drift"),
        ("devices", 8, "logger_tick logger_crash_safety events_clear_concurrency events_clear_buffering"),
        ("flasher", 8, "mr_readback_truth mr_fifo_readback bacnet_mstp"),
        ("mplc", 3, "project_deploy project_zip"),
        ("wb-ui", 8, "wb-dali-api"),
    ),
}


def isolation_check():
    if sys.platform != "linux" or os.geteuid() == 0 or not __debug__:
        raise SystemExit("Run as an unprivileged user in a disposable Linux container.")
    if {p.name for p in Path("/sys/class/net").iterdir()} != {"lo"}:
        raise SystemExit("External network detected. Use --network none.")
    if (Path("/etc/sa02m_hw_variant.conf").exists() or Path("/run/systemd/system").exists()
            or any(Path("/dev").glob("COM[0-9]*"))):
        raise SystemExit("Refusing a controller, a live systemd host or physical COM ports.")


def command(driver, selection):
    base = ROOT / "opt" / ("sa02m-" + driver)
    tests = ["test_" + name for name in selection.split()]
    if driver == "wb-ui":
        return ROOT, [sys.executable, "-IB", "scripts/dev/test-wb-dali-api.py"]
    args = [sys.executable, "-B", "-m"]
    if driver in PYTEST:
        return base, args + ["pytest", "-q", "-p", "no:cacheprovider", *["tests/" + t + ".py" for t in tests]]
    if driver in BARE:
        return base / "tests", args + ["unittest", "-q", *tests]
    return base, args + ["unittest", "-q", *["tests." + t for t in tests]]


def count_tests(output):
    counts = (re.findall(r"^Ran (\d+) tests? in ", output, re.M)
              or re.findall(r"\b(\d+) passed\b", output))
    if (len(counts) != 1 or int(counts[0]) == 0
            or re.search(r"OK \(skipped=|\b[1-9]\d* (?:skipped|xfailed|xpassed|deselected)\b", output)):
        raise ValueError("Empty, skipped or ambiguous result")
    return int(counts[0])


def once(cwd, argv, timeout):
    # A new process group contains fixture children on timeout. No global process cleanup.
    with tempfile.TemporaryDirectory(prefix="sa-driver-") as scratch:
        env = {"PATH": os.defpath, "LANG": "C.UTF-8", "HOME": scratch, "TMPDIR": scratch,
               "PYTHONDONTWRITEBYTECODE": "1"}
        with subprocess.Popen(argv, cwd=cwd, env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                              stdin=subprocess.DEVNULL, text=True, start_new_session=True) as proc:
            try:
                output, _ = proc.communicate(timeout=timeout)
            except (subprocess.TimeoutExpired, KeyboardInterrupt):
                with suppress(ProcessLookupError):
                    os.killpg(proc.pid, signal.SIGKILL)
                proc.communicate()
                raise
            if proc.returncode != 0:
                raise ValueError(f"exit={proc.returncode}\n{output[-2300:]}")
            return count_tests(output)


def run(driver, selection, cycles, timeout):
    cwd, argv = command(driver, selection)
    started = time.monotonic()
    completed, count, slowest = 0, None, 0
    error = None
    for _ in range(cycles):
        begin = time.monotonic()
        try:
            n = once(cwd, argv, timeout)
            if count is not None and n != count:
                raise ValueError("Test count changed between rounds")
        except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
            error = str(exc)
            break
        count = n
        completed += 1
        slowest = max(slowest, time.monotonic() - begin)
    return dict(driver=driver, tests=selection.split(), rounds=completed, requested=cycles,
                passed=completed * (count or 0), elapsed_s=round(time.monotonic() - started, 3),
                max_round_ms=round(1000 * slowest, 2), error=error)


def tcp_load():
    """Use the production client with a loopback-only MBAP test peer."""
    from concurrent.futures import ThreadPoolExecutor

    folder = ROOT / "opt/sa02m-modbus-mqtt"
    sys.path[:0] = [str(folder), str(folder / "tests")]
    from bridge_tcp import ModbusTcpClient
    from mbap_fake import FakeMbapServer

    def summary(samples):
        ms = sorted(value / 1_000_000 for value in samples)
        return {name: round(ms[round((len(ms)-1)*q)], 4) for name, q in (
            ("median_ms", .5), ("p95_ms", .95), ("p99_ms", .99), ("max_ms", 1))}

    server = FakeMbapServer()
    client = ModbusTcpClient("127.0.0.1", server.port, timeout=1, refuse_self=False)

    def writer(unit):
        samples = []
        for number in range(1, 2501):
            before = time.monotonic_ns()
            client.write_register(unit, unit * 32, number)
            actual = client.read_holding_registers(unit, unit * 32, 1)
            if actual != [number]:
                raise ValueError(f"unit {unit}: expected {number}, read {actual}")
            samples.append(time.monotonic_ns() - before)
        return samples

    try:
        with ThreadPoolExecutor(max_workers=4) as pool:
            started = time.monotonic()
            pairs = [sample for stream in pool.map(writer, range(1, 5)) for sample in stream]
            elapsed = time.monotonic() - started
        unique_writes = {(unit, pdu) for _, unit, fc, pdu in server.requests if fc == 6}
        if (len(pairs) != 10000 or len(server.requests) != 20000 or len(unique_writes) != 10000
                or server.fcs().count(6) != 10000 or server.fcs().count(3) != 10000
                or server.pipelined or server.max_outstanding != 1 or server.accepts != 1):
            raise ValueError("unexpected transaction count, ordering or connection churn")
        print(json.dumps(dict(phase="readback", units=4, transactions=20000, pairs=len(pairs),
                              elapsed_s=round(elapsed, 3), **summary(pairs))), flush=True)

        recovery = []
        initial = len(os.listdir("/proc/self/fd"))
        for n in range(100):
            unit = n % 4 + 1
            server.drop_sessions()
            time.sleep(.01)  # Let the kernel deliver the reset before timing the next read.
            before = time.monotonic_ns()
            if client.read_holding_registers(unit, unit * 32, 1) != [2500]:
                raise ValueError("unexpected read after reconnect")
            recovery.append(time.monotonic_ns() - before)
        time.sleep(.05)
        final = len(os.listdir("/proc/self/fd"))
        if (server.fcs().count(6) != 10000 or server.fcs().count(3) != 10100
                or server.accepts != 101 or final > initial):
            raise ValueError("lost request, duplicate write or leaked descriptor")
        print(json.dumps(dict(phase="recovery", restored=len(recovery), connections=server.accepts,
                              initial_fds=initial, final_fds=final, **summary(recovery))))
    finally:
        client.close()
        server.stop()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--isolated", action="store_true", required=True,
                        help="Confirm a disposable container without host devices, network or production mounts")
    parser.add_argument("--group", choices=SUITES)
    parser.add_argument("--tcp-load", action="store_true",
                        help="Instead run a continuous 10,000-pair Modbus TCP loopback and 100 disconnects")
    parser.add_argument("--cycles", type=int, help="Override the default repeat counts, 1 through 1000")
    parser.add_argument("--timeout", type=int, default=120, help="Seconds per suite round, 1 through 600")
    args = parser.parse_args()
    if not 1 <= args.timeout <= 600 or (args.cycles is not None and not 1 <= args.cycles <= 1000):
        parser.error("invalid timeout or cycle count")
    isolation_check()
    if args.tcp_load:
        if args.group or args.cycles is not None:
            parser.error("--tcp-load cannot be combined with --cycles or --group")
        signal.alarm(args.timeout)
        try:
            tcp_load()
        finally:
            signal.alarm(0)
        return 0
    results = []
    for group, entries in SUITES.items():
        if not args.group or args.group == group:
            for driver, default, selection in entries:
                result = run(driver, selection, args.cycles or default, args.timeout)
                results.append(result)
                print(json.dumps(result), flush=True)
    failed = sum(row["error"] is not None for row in results)
    print(json.dumps(dict(suites=len(results), failed=failed, passed=sum(row["passed"] for row in results),
                          rounds=sum(row["rounds"] for row in results))))
    return int(bool(failed))


if __name__ == "__main__":
    sys.exit(main())
