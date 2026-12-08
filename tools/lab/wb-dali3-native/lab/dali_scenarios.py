#!/usr/bin/env python3
"""Exercise the actual candidate engine against the isolated queue model (no sockets/devices)."""
import argparse
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
for candidate in (HERE.parent / "engine", HERE.parent / "integration" / "opt" / "sa02m-dali"):
    if candidate.is_dir():
        sys.path.insert(0, str(candidate))
from wb_dali_lab import LabLease, QueueLab
from sa02m_dali_engine import DaliEngine, DaliError, Epoch


def require(ok, message):
    if not ok:
        raise AssertionError(message)


def expect_error(fn, m, *, new_writes=None, possible=None):
    before = len(m.accepted)
    try:
        value = fn()
    except DaliError as exc:
        if new_writes is not None:
            require(len(m.accepted) - before == new_writes,
                    f"expected {new_writes} accepted frame(s), got {len(m.accepted)-before}: {exc}")
        if possible is not None:
            require(getattr(exc, "actuation_possible", None) is possible,
                    f"incorrect actuation certainty for {getattr(exc, 'code', type(exc).__name__)}")
        return exc
    raise AssertionError(f"false success: returned {value!r}")


def rig():
    model = QueueLab()
    for bus, lvl in ((1, 21), (2, 87), (3, 184)):
        model.add_gear(bus, 9, lvl)
    lease = LabLease(model, Epoch)
    engine = DaliEngine(model, lease, clock=model.clock, sleep=model.sleep,
                        timeout=0.6, poll_interval=0.01, max_polls=100)
    return model, lease, engine


def qualify(engine, bus=1):
    actual = engine.requalify(bus, 9)
    require(actual == {1: 21, 2: 87, 3: 184}[bus], f"unexpected qualification of bus {bus}: {actual}")
    return actual


def all_buses(m, lease, e):
    for bus in (1, 2, 3):
        qualify(e, bus)
    require(e.set_level(2, 9, 134) == 134, "wrong bus 2 readback")
    require(e.query(1, 9) == 21 and e.query(3, 9) == 184, "neighbor changed")
    require([m.buses[k].levels[9] for k in (1, 2, 3)] == [21, 134, 184], "wrong physical target")
    require([(r["bus"], r["address"]) for r in m.accepted if r["op"] == "set"] == [(2, 9)],
            "expected one addressed DAPC at 2:9")


def stale_stalled(m, lease, e):
    qualify(e)
    m.buses[1].answer[m.buses[1].pointer] = 0x0115
    m.fault(1, "stalled")
    expect_error(lambda: e.query(1, 9), m, new_writes=1, possible=False)
    require(m.buses[1].pointer == 1, "stale pointer unexpectedly moved")


def same_without_fresh(m, lease, e):
    qualify(e)
    m.buses[1].answer[m.buses[1].pointer] = 0x0115
    m.fault(1, "instant")
    expect_error(lambda: e.query(1, 9), m, new_writes=1, possible=False)
    require(m.buses[1].pointer == 2, "model did not produce identical old/new BF")


def absent(m, lease, e):
    del m.buses[1].levels[9]
    expect_error(lambda: e.requalify(1, 9), m, new_writes=1, possible=False)


def foreign_step(m, lease, e):
    qualify(e)
    m.fault(1, "foreign_step")
    expect_error(lambda: e.query(1, 9), m, new_writes=1, possible=False)
    expect_error(lambda: e.set_level(1, 9, 148), m, new_writes=0, possible=False)


def late(m, lease, e):
    qualify(e)
    m.fault(1, "late")
    expect_error(lambda: e.query(1, 9), m, new_writes=1, possible=False)
    m.sleep(31)
    require(m.buses[1].pointer == 2, "late original did not reach gateway")
    expect_error(lambda: e.set_level(1, 9, 148), m, new_writes=0, possible=False)
    expect_error(lambda: e.requalify(1, 9), m, new_writes=0, possible=False)
    m.generation += 1
    qualify(e)  # manual replacement of synthetic fenced lease, never an automatic retry


def wrong_epoch(m, lease, e):
    qualify(e)
    m.fault(1, "epoch_change", match="set")
    expect_error(lambda: e.set_level(1, 9, 150), m, new_writes=1, possible=True)
    require(m.buses[1].levels[9] == 150, "fixture should expose already possible physical effect")
    expect_error(lambda: e.set_level(1, 9, 151), m, new_writes=0, possible=False)


def ack_lost(m, lease, e):
    qualify(e)
    m.fault(1, "ack_lost", match="set")
    expect_error(lambda: e.set_level(1, 9, 188), m, new_writes=1, possible=True)
    m.sleep(3)
    require(m.buses[1].levels[9] == 188, "lost ACK does not prove no physical effect")
    expect_error(lambda: e.set_level(1, 9, 77), m, new_writes=0, possible=False)


def readback_differs(m, lease, e):
    qualify(e)
    m.fault(1, "mismatch", match="set")
    error = expect_error(lambda: e.set_level(1, 9, 78), m, new_writes=2, possible=True)
    require(getattr(error, "code", None) == "readback_mismatch", "not a typed mismatch")
    require((error.requested, error.observed) == (78, 21), "lost actual level (e.g. fading driver)")


def unknown_set_status(m, lease, e):
    qualify(e)
    m.fault(1, "delivery_unknown", match="set")
    expect_error(lambda: e.set_level(1, 9, 100), m, new_writes=1, possible=True)
    require(m.buses[1].levels[9] == 100, "ambiguous result should allow physical effect in fixture")
    require(sum(r["op"] == "set" for r in m.accepted) == 1, "retried output")


def preflight_alarm(m, lease, e):
    m.buses[2].thermal = 1
    expect_error(lambda: e.requalify(2, 9), m, new_writes=0, possible=False)


def preflight_power(m, lease, e):
    m.buses[3].power_state = 0
    expect_error(lambda: e.requalify(3, 9), m, new_writes=0, possible=False)


def foreign_busy_slot(m, lease, e):
    m.buses[3].tx[27] = 0x2000  # one nonlocal TX slot is already occupied
    expect_error(lambda: e.requalify(3, 9), m, new_writes=0, possible=False)


def before_first(m, lease, e):
    expect_error(lambda: e.set_level(1, 9, 80), m, new_writes=0, possible=False)


def unverified_address(m, lease, e):
    m.add_gear(1, 11, 33)
    qualify(e)
    expect_error(lambda: e.set_level(1, 11, 80), m, new_writes=0, possible=False)
    require(m.buses[1].levels[11] == 33, "unqualified gear changed")


def high_position_set(m, lease, e):
    m.prime(1, pointer=13)
    qualify(e)  # now pointer 14; reserve an independent readback slot for a set
    expect_error(lambda: e.set_level(1, 9, 70), m, new_writes=0, possible=False)


def high_position_query(m, lease, e):
    m.prime(2, pointer=15)
    expect_error(lambda: e.requalify(2, 9), m, new_writes=0, possible=False)


def same_route_second_engine(m, lease, e):
    qualify(e)
    m.fault(1, "ack_lost", match="set")
    expect_error(lambda: e.set_level(1, 9, 55), m, new_writes=1, possible=True)
    m.sleep(1)
    # Construct another client against the SAME IO/route/SN/generation, without
    # ever touching the engine's private domain registry. It must not bypass quarantine.
    e2 = DaliEngine(m, lease, clock=m.clock, sleep=m.sleep, timeout=0.6)
    expect_error(lambda: e2.requalify(1, 9), m, new_writes=0, possible=False)
    expect_error(lambda: e2.set_level(1, 9, 56), m, new_writes=0, possible=False)


def admission_expired(m, lease, e):
    qualify(e)
    called = []
    def expired():
        called.append(True)
        return False
    expect_error(lambda: e.set_level_guarded(1, 9, 65, expired), m, new_writes=0, possible=False)
    require(called == [True] and m.buses[1].levels[9] == 21, "expired final admission sent a DAPC")


def high_position_readback(m, lease, e):
    m.prime(2, pointer=12)
    qualify(e, 2)
    require(e.set_level(2, 9, 254) == 254, "pair before the pilot boundary should fit")
    require(m.buses[2].pointer == 15, "expected to stop at the guard after the full pair")
    expect_error(lambda: e.query(2, 9), m, new_writes=0, possible=False)


def query_fault(mode):
    def run(m, lease, e):
        qualify(e)
        m.fault(1, mode, match="query")
        expect_error(lambda: e.query(1, 9), m, new_writes=1, possible=False)
    return run


CASES = {
    "three-buses-same-address": all_buses, "stale-timeout": stale_stalled,
    "same-bf-no-observed-transition": same_without_fresh, "unaddressed-gear": absent,
    "two-pointer-steps": foreign_step, "late-completion-no-retry": late,
    "epoch-changed-during-actuation": wrong_epoch, "ack-lost-after-accept": ack_lost,
    "different-actual-level": readback_differs, "ambiguous-send-no-retry": unknown_set_status,
    "thermal-before-command": preflight_alarm, "missing-power-before-command": preflight_power,
    "foreign-tx-slot": foreign_busy_slot, "initially-unqualified": before_first,
    "other-short-address": unverified_address, "set-needs-two-slots": high_position_set,
    "no-wrap-on-pilot": high_position_query, "same-route-second-engine": same_route_second_engine,
    "guard-expired-at-dapc": admission_expired, "last-complete-pair": high_position_readback,
}
for fault in ("no_data", "no_bf", "damaged_bf", "no_power", "thermal", "old_length_error",
              "delivery_unknown", "unknown_status", "mask_bf"):
    CASES["query-" + fault.replace("_", "-")] = query_fault(fault)


def report(selected, trace=False):
    results = []
    for case in selected:
        m, lease, engine = rig()
        record = {"case": case}
        try:
            CASES[case](m, lease, engine)
            record["verdict"] = "SIM_PASS"
        except Exception as exc:
            record["verdict"] = "SIM_FAIL"
            record["error"] = f"{type(exc).__name__}: {exc}"
        record["accepted_fc16"] = len(m.accepted)
        record["dapc_frames"] = sum(x["op"] == "set" for x in m.accepted)
        record["sim_clock_ms"] = round(m.time * 1000)
        if trace:
            record["trace"] = m.trace
        results.append(record)
    return {"basis": "real candidate engine, original in-memory queue; no RS-485, no DALI lamps",
            "hardware": "NOT_TESTED", "pass": sum(x["verdict"] == "SIM_PASS" for x in results),
            "total": len(results), "scenarios": results}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--list", action="store_true", help="list named scenarios")
    parser.add_argument("--case", action="append", choices=CASES, help="run chosen case; repeatable")
    parser.add_argument("--trace", action="store_true", help="print synthetic Modbus register trace")
    args = parser.parse_args()
    if args.list:
        print("\n".join(CASES))
        return 0
    result = report(args.case or list(CASES), args.trace)
    print(json.dumps(result, indent=2))
    return 0 if result["pass"] == result["total"] else 1


if __name__ == "__main__":
    sys.exit(main())

