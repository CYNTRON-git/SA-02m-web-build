"""SA-02m pilot: addressed, transaction-correlated WB-DALI3 level operations.

No device discovery, file descriptors, transport retries, resets or broker clients.
All physical authority belongs to a separately verified, fenced I/O owner. See
ENGINE.ru.md for the capability and firmware contracts. Public register facts:
https://wiki.wirenboard.com/wiki/WB-DALI3_Registers
"""
import math
import threading
import time
from collections.abc import Sequence
from dataclasses import dataclass, field


# FC02 uses consecutive bits per bus, unlike the per-bus queue register banks.
DI_POWER = 1020
DI_OVERHEAT = 1010


class DaliError(Exception):
    """Stable failure code; False means this invocation did not attempt DAPC."""
    def __init__(self, code, *, actuation_possible=False):
        super().__init__(code)
        self.code = code
        self.actuation_possible = actuation_possible


class InvalidArgument(DaliError):
    pass


class NotAdmitted(DaliError):
    pass


class Busy(DaliError):
    pass


class Uncertain(DaliError):
    pass


class ReadbackMismatch(Uncertain):
    def __init__(self, requested, observed):
        super().__init__("readback_mismatch", actuation_possible=True)
        self.requested = requested
        self.observed = observed


@dataclass(frozen=True)
class Epoch:
    """Canonical exact route+unit and physical gateway serial, opaque fencing token."""
    route: str
    gateway_serial: int
    generation: str


@dataclass
class _Proof:
    pointer: int
    observed: set = field(default_factory=set)


class _Domain:
    def __init__(self):
        # Serialize even different DALI buses because the Modbus endpoint is shared.
        self.lock = threading.Lock()
        self.generation = None
        self.retired = set()
        self.ready = {}       # bus -> Proof, for this generation only
        self.blocked = set()  # bus -> needs new fencing token + explicit query

    def change_generation(self, token):
        if self.generation == token:
            return
        if token in self.retired:
            raise NotAdmitted("retired_generation")
        if self.generation is not None:
            self.retired.add(self.generation)
        self.generation = token
        self.ready.clear()
        self.blocked.clear()

    def invalidate(self, bus):
        self.ready.pop(bus, None)
        self.blocked.add(bus)

    def invalidate_all(self):
        for bus in (1, 2, 3):
            self.invalidate(bus)


# Multiple clients/engine objects in the same process cannot avoid the latch.
# Across processes/restarts the authoritative owner must persist the fence.
_domains_lock = threading.Lock()
_domains = {}


def _integer(value, low, high, code):
    if type(value) is not int or not low <= value <= high:
        raise InvalidArgument(code)
    return value


def _seconds(value, low, high, code):
    if type(value) not in (int, float) or not low <= value <= high or not math.isfinite(value):
        raise InvalidArgument(code)
    return float(value)


def _token_text(value):
    return type(value) is str and 0 < len(value) <= 512 and value == value.strip() and value.isprintable()


def _get_epoch(lease):
    try:
        witness = lease.check()
    except Exception as exc:
        raise NotAdmitted("lease_unavailable") from exc
    if (type(witness) is not Epoch or not _token_text(witness.route)
            or not _token_text(witness.generation) or type(witness.gateway_serial) is not int
            or not 1 <= witness.gateway_serial <= 0xFFFFFFFE):
        raise NotAdmitted("invalid_lease")
    return witness


def _words(raw, count, bits=False):
    if (not isinstance(raw, Sequence) or isinstance(raw, (str, bytes, bytearray, memoryview))
            or len(raw) != count):
        raise Uncertain("malformed_register_reply")
    if bits:
        if any(type(x) not in (int, bool) or x not in (0, 1) for x in raw):
            raise Uncertain("malformed_discrete_reply")
    elif any(type(x) is not int or not 0 <= x <= 0xFFFF for x in raw):
        raise Uncertain("malformed_register_reply")
    return tuple(raw)


def _marker(word):
    # The low octet has meaning only for a valid backward frame. Garbage in a
    # low octet for "no answer" must never masquerade as a fresh completion.
    status = word >> 8
    if status > 7:
        raise Uncertain("unknown_gateway_status")
    return status, (word & 255 if status == 1 else None)


class _Exchange:
    def __init__(self, engine, domain, witness, bus, authorize=None):
        self.engine = engine
        self.authorize = authorize
        self.domain = domain
        self.witness = witness
        self.bus = bus
        self.tx = 1400 + 1000 * (bus - 1)
        self.rx = 1500 + 1000 * (bus - 1)
        self.ptr = self.tx + 32
        self.first = self._now()
        self.last = self.first
        self.deadline = self.first + engine.timeout
        self.attempted = False
        self.dapc_attempted = False
        self.prior_fault = False

    def _now(self):
        try:
            t = self.engine.clock()
            valid = type(t) in (float, int) and math.isfinite(t)
        except Exception as exc:
            raise NotAdmitted("invalid_clock") from exc
        if not valid:
            raise NotAdmitted("invalid_clock")
        return t

    def _time_left(self):
        now = self._now()
        if now < self.last:
            raise Uncertain("clock_regressed")
        self.last = now
        if now >= self.deadline:
            raise Uncertain("deadline")

    def guard(self):
        self._time_left()
        try:
            if (self.engine.io is not self.engine.lease
                    and getattr(self.engine.lease, "bound_io", None) is not self.engine.io):
                raise NotAdmitted("lease_transport_mismatch")
            if _get_epoch(self.engine.lease) != self.witness:
                raise NotAdmitted("lease_changed")
            if (self.engine.io is not self.engine.lease
                    and getattr(self.engine.lease, "bound_io", None) is not self.engine.io):
                raise NotAdmitted("lease_transport_mismatch")
        except DaliError:
            self.domain.invalidate_all()
            raise
        # The owner may itself spend time checking its fence; the deadline
        # must still hold when we actually invoke the I/O primitive.
        self._time_left()

    def read(self, fn, addr, count):
        self.guard()
        try:
            raw = getattr(self.engine.io, fn)(addr, count)
        except Exception as exc:
            raise Uncertain("io_read_failed") from exc
        self.guard()
        return _words(raw, count, fn == "read_discrete")

    def p(self):
        p = self.read("read_holding", self.ptr, 1)[0]
        if p > 15:
            raise Uncertain("invalid_pointer")
        return p

    def health(self):
        if self.read("read_discrete", DI_POWER + self.bus - 1, 1)[0] != 1:
            self.prior_fault = True
            raise NotAdmitted("bus_not_normal")
        if self.read("read_discrete", DI_OVERHEAT + self.bus - 1, 1)[0] != 0:
            self.prior_fault = True
            raise NotAdmitted("overtemperature")

    def queue(self):
        return self.read("read_holding", self.tx, 32)

    @staticmethod
    def occupied(words):
        return [i for i in range(16) if words[2*i+1] & 0xE000]

    def response(self, p):
        return _marker(self.read("read_input", self.rx + p, 1)[0])

    def send(self, p, frame, dapc):
        self.guard()
        if dapc and self.authorize is not None:
            # Final MQTT capability check after preflight, immediately before
            # FC16 handoff. No Modbus calls occur between these two operations.
            try:
                allowed = self.authorize() is True
            except Exception:
                allowed = False
            now = self._now()
            if not allowed or now < self.last or now >= self.deadline:
                raise NotAdmitted("command_expired")
        # Persist an in-process fail-closed latch BEFORE crossing the uncertain
        # I/O boundary (including KeyboardInterrupt). Only complete evidence
        # below restores admission. Never replay a missing FC16 ACK.
        self.domain.invalidate(self.bus)
        self.attempted = True
        self.dapc_attempted |= dapc
        try:
            ack = self.engine.io.write_holding(self.tx + 2*p, [frame, 0x2000])
        except Exception as exc:
            raise Uncertain("fc16_ack_unconfirmed") from exc
        # Adapter must validate unit/FC/start/count, CRC or TCP transaction,
        # synchronously, then return None ONLY. A boolean/raw PDU is not proof.
        if ack is not None:
            raise Uncertain("invalid_ack_contract")
        self.guard()

    def execute_frame(self, frame, dapc, expected, needed):
        self.health()
        p = self.p()
        if expected is not None and p != expected:
            self.prior_fault = True
            raise NotAdmitted("pointer_moved_since_last_receipt")
        if self.occupied(self.queue()):
            self.prior_fault = True
            raise NotAdmitted("queue_not_idle")
        # No H1432 write, guessed wrap or operation that can fit a DAPC but not
        # its addressed readback. Reserve the entire pair before its first FC16.
        if p + needed > 15:
            raise NotAdmitted("wrap_not_qualified")
        old = self.response(p)
        if self.p() != p:
            self.prior_fault = True
            raise NotAdmitted("pointer_changed_before_submit")

        self.send(p, frame, dapc)
        pending_seen = old[0] == 0
        advanced = False
        for n in range(self.engine.max_polls):
            pos = self.p()
            if pos not in (p, p + 1) or (advanced and pos == p):
                raise Uncertain("unexpected_pointer")
            advanced |= pos == p + 1
            reply = self.response(p)
            if reply[0] == 0:
                pending_seen = True
            queue = self.queue()
            active = self.occupied(queue)
            if active and active != [p]:
                raise Uncertain("other_slot_queued")
            if active and (queue[2*p], queue[2*p+1]) != (frame, 0x2000):
                raise Uncertain("submitted_slot_replaced")
            if advanced and not active and reply[0] and (pending_seen or reply != old):
                # Exact newly populated response + consumed TX priority + DONE
                # marker. Bracket again; do not infer a BF from the pointer.
                if self.p() != p + 1 or self.response(p) != reply:
                    raise Uncertain("unstable_receipt")
                self.health()
                if self.p() != p + 1:
                    raise Uncertain("unstable_pointer")
                self.guard()
                status, value = reply
                if status != (2 if dapc else 1):
                    raise Uncertain("gateway_status_%d" % status)
                if not dapc and value == 255:
                    raise Uncertain("reserved_level")
                return value, p + 1
            if n + 1 < self.engine.max_polls:
                self.guard()
                self.engine.sleep(min(self.engine.poll_interval, self.deadline - self.last))
        raise Uncertain("no_fresh_completion")


class DaliEngine:
    """Requires an exclusive, verified owner; never opens a tty or network."""
    def __init__(self, io, lease, *, clock=time.monotonic, sleep=time.sleep,
                 timeout=1.5, poll_interval=0.02, max_polls=100):
        if io is not lease and getattr(lease, "bound_io", None) is not io:
            raise NotAdmitted("lease_transport_mismatch")
        methods = ("read_holding", "read_input", "read_discrete", "write_holding")
        if (not callable(getattr(lease, "check", None))
                or any(not callable(getattr(io, m, None)) for m in methods)):
            raise NotAdmitted("adapter_unavailable")
        if not callable(clock) or not callable(sleep):
            raise InvalidArgument("invalid_clock")
        self.io, self.lease = io, lease
        self.clock, self.sleep = clock, sleep
        self.timeout = _seconds(timeout, 0.001, 60, "invalid_timeout")
        self.poll_interval = _seconds(poll_interval, 0.0001, 2, "invalid_poll_interval")
        self.max_polls = _integer(max_polls, 1, 1000, "invalid_max_polls")
        self._key = None
        self._domain = None
        self._local = threading.Lock()

    def can_set_cached(self, bus, address):
        """Non-I/O eligibility hint using the current owner epoch and queue proof.

        Never grants write authority. The real exchange re-checks the lease,
        current queue, health and command authorization at the point of use.
        """
        if not self._local.acquire(False):
            return False
        try:
            domain = self._domain
            if domain is None or not domain.lock.acquire(False):
                return False
            try:
                witness = _get_epoch(self.lease)
                proof = domain.ready.get(bus)
                return bool(self._key == (witness.route, witness.gateway_serial)
                            and domain.generation == witness.generation and bus not in domain.blocked
                            and proof is not None and address in proof.observed and proof.pointer + 2 <= 15)
            except DaliError:
                return False
            finally:
                domain.lock.release()
        finally:
            self._local.release()

    def requalify(self, bus, address):
        """Explicit harmless addressed query on an owner-fenced, drained route."""
        return self._run(bus, address, None, initial=True)

    def query(self, bus, address):
        """Fresh addressed actual level; no background scans or requalification."""
        return self._run(bus, address, None, initial=False)

    def set_level(self, bus, address, level):
        """One absolute command then a separate addressed read; never retries."""
        level = _integer(level, 0, 254, "invalid_level")
        return self._run(bus, address, level, initial=False)

    def set_level_guarded(self, bus, address, level, authorize):
        """As set_level, with a final nonblocking command-expiry/cancellation gate."""
        level = _integer(level, 0, 254, "invalid_level")
        if not callable(authorize):
            raise InvalidArgument("invalid_authorizer")
        return self._run(bus, address, level, initial=False, authorize=authorize)

    def _run(self, bus, address, level, initial, authorize=None):
        _integer(bus, 1, 3, "invalid_bus")
        _integer(address, 0, 63, "invalid_address")
        if not self._local.acquire(False):
            raise Busy("operation_in_flight")
        try:
            first_witness = None
            if self._key is None:
                if not initial:
                    raise NotAdmitted("requalification_required")
                w = first_witness = _get_epoch(self.lease)
                self._key = (w.route, w.gateway_serial)
                with _domains_lock:
                    self._domain = _domains.setdefault(self._key, _Domain())
            d = self._domain
            if not d.lock.acquire(False):
                raise Busy("operation_in_flight")
            try:
                try:
                    w = _get_epoch(self.lease)
                    if first_witness is not None and first_witness != w:
                        raise NotAdmitted("lease_changed")
                    if self._key != (w.route, w.gateway_serial):
                        raise NotAdmitted("gateway_identity_changed")
                    if self.io is not self.lease and getattr(self.lease, "bound_io", None) is not self.io:
                        raise NotAdmitted("lease_transport_mismatch")
                except DaliError:
                    d.invalidate_all()
                    raise
                d.change_generation(w.generation)
                if bus in d.blocked:
                    raise NotAdmitted("new_generation_required")
                proof = d.ready.get(bus)
                if proof is None and not initial:
                    raise NotAdmitted("requalification_required")
                if level is not None and address not in proof.observed:
                    raise NotAdmitted("address_not_observed")

                ctx = _Exchange(self, d, w, bus, authorize)
                observed = set() if proof is None else set(proof.observed)
                expected = None if proof is None else proof.pointer
                try:
                    if level is not None:
                        _, expected = ctx.execute_frame((address << 9) | level, True, expected, 2)
                    value, expected = ctx.execute_frame((address << 9) | 0x01A0, False, expected, 1)
                    if level is not None and value != level:
                        raise ReadbackMismatch(level, value)
                    ctx.guard()
                    observed.add(address)
                    d.ready[bus] = _Proof(expected, observed)
                    d.blocked.discard(bus)
                    return value
                except DaliError as exc:
                    if ctx.prior_fault or ctx.attempted or isinstance(exc, Uncertain):
                        d.invalidate(bus)
                    exc.actuation_possible = ctx.dapc_attempted
                    raise
                except Exception as exc:
                    d.invalidate(bus)
                    raise Uncertain("adapter_failure",
                                    actuation_possible=ctx.dapc_attempted) from exc
            finally:
                d.lock.release()
        finally:
            self._local.release()
