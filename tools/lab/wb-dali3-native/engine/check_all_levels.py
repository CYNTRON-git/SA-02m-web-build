"""Finite exhaustive entry-point test of every admitted bus/address/raw level.

Each trace is an independent VIRTUAL gateway boot, with a returned fence and
empty slots, not a way to reset a physical gateway. Never imports serial/network.
"""
import json

from sa02m_dali_engine import DaliEngine
from test_dali_engine import Clock, Gateway


def run():
    model = Gateway()
    clock = Clock()
    driver = DaliEngine(model, model, clock=clock, sleep=clock.sleep)
    traces = 0
    for bus, base in ((1, 1400), (2, 2400), (3, 3400)):
        for address in range(64):
            qword = int.from_bytes(bytes((2*address+1, 160)), "big")
            for level in range(255):
                model.generation = "isolated-episode-%d" % traces
                model.ops.clear()
                model.writes.clear()
                model.pointer[bus] = 0
                model.slots[bus][:] = [0]*32
                model.answers[bus][:] = [0]*16
                before = (level + address + 1) % 255
                model.gear[(bus, address)] = before
                got = driver.requalify(bus, address)
                if got != before:
                    raise AssertionError(("preflight", bus, address, level, before, got))
                got = driver.set_level_guarded(bus, address, level, lambda: True)
                dword = int.from_bytes(bytes((2*address, level)), "big")
                want = [(base, (qword, 8192)), (base+2, (dword, 8192)), (base+4, (qword, 8192))]
                if got != level or model.writes != want or model.gear[(bus, address)] != level:
                    raise AssertionError(("mismatch", bus, address, level, got, model.writes))
                traces += 1
    print(json.dumps({"result":"PASS", "virtual_traces":traces,
                      "one_dapc_two_queries_per_trace":True,
                      "buses":3, "short_addresses":64, "raw_levels":255,
                      "hardware":False}, sort_keys=True))


if __name__ == "__main__":
    run()
