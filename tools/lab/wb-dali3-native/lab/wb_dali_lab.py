"""Original in-memory model of the WB-DALI3 *addressed level* pilot.

No OS, file/serial/network or Modbus client access. Only the public batch
register interface used by the pilot is modelled. This is not gateway firmware
and cannot validate timing, bus arbitration, a real lease or any real device.
See HIL-RU.md for assumptions and the release boundary.
"""

from collections import deque
from dataclasses import dataclass, field
import math
from itertools import count
from typing import Optional


class LabRefusal(ValueError):
    """The pilot attempted something outside the lab's deliberately narrow scope."""


def bounded(value, lo, hi, name):
    if type(value) is not int or not lo <= value <= hi:
        raise LabRefusal(f"{name} must be an integer in {lo}..{hi}")
    return value


MODES = {
    "ok", "instant", "stalled", "late", "ack_lost", "foreign_step", "epoch_change",
    "no_bf", "damaged_bf", "no_power", "thermal", "old_length_error",
    "delivery_unknown", "no_data", "unknown_status", "mask_bf", "mismatch",
}
STATUS = {
    "no_bf": 2, "damaged_bf": 3, "no_power": 4, "thermal": 5,
    "old_length_error": 6, "delivery_unknown": 7, "no_data": 0, "unknown_status": 133,
}


@dataclass(frozen=True)
class Fault:
    mode: str = "ok"
    match: str = "any"  # Consume only for the next matching frame on this bus.


@dataclass(frozen=True)
class Pending:
    slot: int
    address: int
    op: str
    level: int
    mode: str
    due: Optional[float]


@dataclass
class Bus:
    pointer: int = 0
    tx: list = field(default_factory=lambda: [0] * 32)
    answer: list = field(default_factory=lambda: [0] * 16)
    thermal: int = 0
    power_state: int = 1
    levels: dict = field(default_factory=dict)
    faults: deque = field(default_factory=deque)
    pending: Optional[Pending] = None


class QueueLab:
    """Three independent buses; also the engine's exact io and synthetic clock."""

    def __init__(self, *, latency=0.035, clear_old_answer_on_submit=False):
        if not math.isfinite(latency) or latency <= 0:
            raise ValueError("latency must be positive and finite")
        self.clear_old_answer_on_submit = clear_old_answer_on_submit
        self.latency = latency
        self.time = 0.0
        self.generation = 1
        self.buses = {n: Bus() for n in (1, 2, 3)}
        self.trace = []      # synthetic evidence only: io and independently finished frames
        self.accepted = []   # don't confuse an FC16 submission with an actual DALI reply

    def _bus(self, bus):
        return self.buses[bounded(bus, 1, 3, "bus")]

    def _record(self, event, **fields):
        self.trace.append({"t": round(self.time, 7), "event": event, **fields})

    def add_gear(self, bus, address, level):
        self._bus(bus).levels[bounded(address, 0, 63, "short address")] = bounded(level, 0, 254, "level")

    def prime(self, bus, *, pointer, stale_word=0):
        """Fixture-only preload; is NOT an implementation of a Modbus pointer write."""
        item = self._bus(bus)
        if item.pending is not None:
            raise LabRefusal("cannot preload a live fixture")
        item.pointer = bounded(pointer, 0, 15, "position")
        item.answer[:] = [bounded(stale_word, 0, 65535, "old response")] * 16

    def fault(self, bus, mode, *, match="any"):
        if mode not in MODES or match not in ("any", "query", "set"):
            raise ValueError("unknown fault or frame selector")
        self._bus(bus).faults.append(Fault(mode, match))

    def clock(self):
        return self.time

    def sleep(self, seconds):
        if not math.isfinite(seconds) or seconds < 0:
            raise ValueError("time step must be finite and nonnegative")
        self.time += seconds
        for bus, item in self.buses.items():
            task = item.pending
            if task is not None and task.due is not None and self.time >= task.due:
                self._finish(bus, item, task)

    def _finish(self, bus, item, task):
        present = task.address in item.levels
        mode = task.mode
        # Demonstrate the *worst* case for delivery_unknown and lost Modbus ACK:
        # a physical effect is possible even when the caller must report failure.
        if task.op == "set" and present and mode not in {"no_power", "thermal", "mismatch"}:
            item.levels[task.address] = task.level
        status = STATUS.get(mode, 1 if task.op == "query" and present else 2)
        bf = item.levels.get(task.address, 0) if status == 1 else 0
        if mode == "mask_bf":
            status, bf = 1, 255
        word = status * 256 + bf
        item.answer[task.slot] = word
        item.tx[2 * task.slot + 1] &= 0x1FFF  # use only public postcondition: priority clears
        item.pending = None
        item.pointer = (task.slot + 1) % 16
        if mode == "foreign_step":
            # Another writer finished a second transaction before next poll.
            item.answer[item.pointer] = 0x012D
            item.pointer = (item.pointer + 1) % 16
        if mode == "epoch_change":
            self.generation += 1
        self._record("finished", bus=bus, slot=task.slot, address=task.address, op=task.op,
                     status=status, bf=bf, pointer=item.pointer, mode=mode)

    @staticmethod
    def _range(address, quantity):
        bounded(address, 0, 65535, "register"); bounded(quantity, 1, 125, "word count")

    def read_holding(self, address, quantity):
        self._range(address, quantity)
        for bus, item in self.buses.items():
            start = 1000 * bus + 400
            i = address - start
            if 0 <= i and i + quantity <= 33:
                values = (item.tx + [item.pointer])[i:i + quantity]
                self._record("fc03", bus=bus, register=address, values=values.copy())
                return values
        raise LabRefusal(f"no holding region H{address}/{quantity}")

    def read_discrete(self, address, quantity):
        self._range(address, quantity)
        if 1010 <= address and address + quantity <= 1013:
            values = [self.buses[1 + i - 1010].thermal for i in range(address, address + quantity)]
            self._record("fc02", register=address, values=values.copy())
            return values
        raise LabRefusal(f"no discrete region DI{address}/{quantity}")

    def read_input(self, address, quantity):
        self._range(address, quantity)
        if 1050 <= address and address + quantity <= 1053:
            values = [self.buses[1 + i - 1050].power_state for i in range(address, address + quantity)]
            self._record("fc04", register=address, values=values.copy())
            return values
        for bus, item in self.buses.items():
            i = address - (1000 * bus + 500)
            if 0 <= i and i + quantity <= 16:
                values = item.answer[i:i + quantity]
                self._record("fc04", bus=bus, register=address, values=values.copy())
                return values
        raise LabRefusal(f"no input region I{address}/{quantity}")

    def write_holding(self, address, words):
        """One synthetic FC16, one slot. Reset, raw/commissioning and single enqueue refused."""
        if type(words) not in (tuple, list) or len(words) != 2:
            raise LabRefusal("one FC16 with exactly two words required")
        frame, flags = [bounded(w, 0, 65535, "word") for w in words]
        bounded(address, 0, 65535, "register")
        for bus, item in self.buses.items():
            i = address - (1000 * bus + 400)
            if not (0 <= i <= 30 and i % 2 == 0):
                continue
            slot = i // 2
            if item.pending is not None or any(w >> 13 for w in item.tx[1::2]):
                raise LabRefusal("an active or foreign slot cannot be overwritten")
            if item.pointer != slot:
                raise LabRefusal("this pilot may only submit at the current next-result position")
            if (flags >> 13) == 0 or flags & 0x1FFF:
                raise LabRefusal("expected a single 16-bit DALI frame with nonzero priority")
            target, data = divmod(frame, 256)
            if target > 127:
                raise LabRefusal("group, broadcast and special DALI addresses are outside this pilot")
            op, short = ("query" if target % 2 else "set"), target // 2
            if op == "query" and data != 0xA0 or op == "set" and data == 255:
                raise LabRefusal("only addressed DAPC 0..254 and QueryActualLevel are modelled")
            f = item.faults[0] if item.faults and item.faults[0].match in ("any", op) else Fault()
            if item.faults and item.faults[0] is f:
                item.faults.popleft()
            due = None if f.mode == "stalled" else self.time + (30.0 if f.mode == "late" else self.latency)
            if self.clear_old_answer_on_submit:
                # The public docs do not require a transition to zero on enqueue;
                # use both this and preserved-data variants to avoid hiding assumptions.
                item.answer[slot] = 0
            item.tx[i:i + 2] = [frame, flags]
            item.pending = Pending(slot, short, op, data, f.mode, due)
            observation = dict(bus=bus, slot=slot, address=short, op=op, wire=data,
                               register=address, words=[frame, flags], mode=f.mode)
            self.accepted.append(observation)
            self._record("fc16_accept", **observation)
            if f.mode == "instant":
                self._finish(bus, item, item.pending)
            if f.mode == "ack_lost":
                # Slot was accepted before the client lost the FC16 response.
                raise TimeoutError("simulated lost FC16 ACK after admission")
            return None  # successful transport callback has already validated FC16 ACK
        raise LabRefusal(f"not an allowed two-word batch write: H{address}")


class LabLease:
    """Synthetic identity only. Never use as a lease in a hardware adapter!"""

    _sim_rigs = count(1)

    def __init__(self, model, epoch_factory, *, serial=0x9E51002D, route=None):
        self.model, self.epoch_factory, self.serial = model, epoch_factory, serial
        self.route = route or f"simulated/isolated/rig-{next(self._sim_rigs)}"
        self.bound_io = model
        self.active = True

    def check(self):
        if not self.active:
            raise RuntimeError("synthetic lease revoked")
        return self.epoch_factory(self.route, self.serial, str(self.model.generation))

