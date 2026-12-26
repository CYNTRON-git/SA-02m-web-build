"""Engine isolation and negative paths. No serial/network imports, files or wall waits."""
import itertools
import threading
import unittest

from sa02m_dali_engine import DaliEngine, DaliError, Epoch, ReadbackMismatch


class Clock:
    def __init__(self):
        self.now = 10.0

    def __call__(self):
        return self.now

    def sleep(self, duration):
        self.now += duration


class Gateway:
    counter = itertools.count()
    all_bases = {1: (1400, 1432, 1500), 2: (2400, 2432, 2500), 3: (3400, 3432, 3500)}

    def __init__(self):
        self.route = "virtual:%s/unit:63" % next(self.counter)
        self.serial = 4294921001
        self.generation = "lease-a"
        self.bound_io = self
        self.live = True
        self.ops = []
        self.writes = []
        self.pointer = {x: 0 for x in self.all_bases}
        self.slots = {x: [0]*32 for x in self.all_bases}
        self.answers = {x: [0]*16 for x in self.all_bases}
        self.power = {x: 1 for x in self.all_bases}
        self.heat = {x: 0 for x in self.all_bases}
        self.gear = {(bus, short): 73 for bus in self.all_bases for short in (0, 5, 23, 63)}
        self.on_submit = None
        self.on_access = None
        self.check_code = None

    def check(self):
        if not self.live:
            raise OSError("revoked")
        if self.check_code:
            return self.check_code()
        return Epoch(self.route, self.serial, self.generation)

    def visit(self, kind, a, n):
        self.ops.append((kind, a, n))
        if self.on_access:
            return self.on_access(kind, a, n)
        return None

    def read_holding(self, a, n):
        answer = self.visit("H", a, n)
        if answer is not None:
            return answer
        for bus, (tx, ptr, _) in self.all_bases.items():
            if (a, n) == (ptr, 1):
                return [self.pointer[bus]]
            if (a, n) == (tx, 32):
                return self.slots[bus][:]
        raise AssertionError(("forbidden H read", a, n))

    def read_input(self, a, n):
        answer = self.visit("I", a, n)
        if answer is not None:
            return answer
        for bus, (_, _, rx) in self.all_bases.items():
            if n == 1 and rx <= a < rx+16:
                return [self.answers[bus][a-rx]]
        raise AssertionError(("forbidden I read", a, n))

    def read_discrete(self, a, n):
        answer = self.visit("D", a, n)
        if answer is not None:
            return answer
        if n == 1 and 1010 <= a <= 1012:
            return [self.heat[a-1009]]
        if n == 1 and 1020 <= a <= 1022:
            return [self.power[a-1019]]
        raise AssertionError(("forbidden D read", a, n))

    def finish(self, bus, slot, answer):
        if answer is not None:
            self.answers[bus][slot] = answer
        self.slots[bus][2*slot+1] &= 0x1FFF
        self.pointer[bus] = (slot+1) % 16

    def write_holding(self, a, words):
        if len(words) != 2 or words[1] != 0x2000:
            raise AssertionError(("bad FC16", a, words))
        for bus, (base, _, _) in self.all_bases.items():
            if a in range(base, base+32, 2):
                break
        else:
            raise AssertionError(("forbidden write", a))
        slot = (a - base)//2
        if self.pointer[bus] != slot:
            raise AssertionError("not next response slot")
        raw = tuple(words)
        self.writes.append((a, raw))
        self.ops.append(("W", a, raw))
        self.slots[bus][2*slot:2*slot+2] = words
        if self.on_submit:
            return self.on_submit(bus, slot, words[0])
        return self.normal(bus, slot, words[0])

    def normal(self, bus, slot, frame):
        raw = frame.to_bytes(2, "big")
        addr = raw[0] // 2
        if raw[0] & 1:
            if raw[1] != 0xA0:
                raise AssertionError("not ACTUAL LEVEL")
            val = self.gear.get((bus, addr))
            self.finish(bus, slot, 0x200 if val is None else 0x100 + val)
        else:
            if raw[1] == 255:
                raise AssertionError("command MASK is forbidden")
            if (bus, addr) in self.gear:
                self.gear[bus, addr] = raw[1]
            self.finish(bus, slot, 0x200)


class EngineTests(unittest.TestCase):
    def make(self, g=None, **kw):
        g = g or Gateway()
        c = Clock()
        e = DaliEngine(g, g, clock=c, sleep=c.sleep,
                       max_polls=kw.pop("max_polls", 5), **kw)
        return g, c, e

    def code(self, code, fn, *args, acted=False):
        with self.assertRaises(DaliError) as caught:
            fn(*args)
        self.assertEqual((caught.exception.code, caught.exception.actuation_possible), (code, acted))
        return caught.exception

    def test_wire_vectors_bus_address_extremes(self):
        # Literal frames/word order calculated independently from address byte.
        for bus, address, q, d, tx, level in [
                (1, 0, 0x01A0, 0x0000, 1400, 0),
                (2, 5, 0x0BA0, 0x0A80, 2400, 128),
                (3, 63, 0x7FA0, 0x7EFE, 3400, 254)]:
            with self.subTest(bus=bus):
                g, _, e = self.make()
                self.assertEqual(e.requalify(bus, address), 73)
                self.assertEqual(e.set_level(bus, address, level), level)
                self.assertEqual(g.writes, [(tx, (q, 8192)), (tx+2, (d, 8192)), (tx+4, (q, 8192))])
                self.assertIn(("I", tx+102, 1), g.ops)
                self.assertIn(("D", 1009+bus, 1), g.ops)

    def test_non_sequential_bus_calls_isolated(self):
        g, _, e = self.make()
        for b in (3, 1, 2):
            self.assertEqual(e.requalify(b, 23), 73)
        self.assertEqual(e.set_level(2, 23, 10), 10)
        self.assertEqual(e.query(1, 23), 73)
        self.assertEqual(e.query(3, 23), 73)
        self.assertEqual(g.pointer, {1: 2, 2: 3, 3: 2})

    def test_input_ranges_and_types_no_io(self):
        g, _, e = self.make()
        for v in (0, 4, True, 1.0, "1", None):
            self.code("invalid_bus", e.requalify, v, 0)
        for v in (-1, 64, 127, 254, False, 2.0, "5", None):
            self.code("invalid_address", e.query, 1, v)
        for v in (-1, 255, 256, True, 2.0, "3", None):
            self.code("invalid_level", e.set_level, 1, 0, v)
        self.assertEqual(g.ops, [])

    def test_configuration_rejects_nonfinite_or_unbounded(self):
        g = Gateway()
        for k, v in (("timeout", float("nan")), ("timeout", 0), ("timeout", 1000),
                     ("poll_interval", 0), ("max_polls", False), ("max_polls", 1001)):
            with self.subTest(k=k, v=v), self.assertRaises(DaliError):
                DaliEngine(g, g, **{k: v})

    def test_no_automatic_initial_or_cross_bus_qualification(self):
        g, _, e = self.make()
        self.code("requalification_required", e.query, 1, 5)
        self.code("requalification_required", e.set_level, 1, 5, 5)
        self.assertEqual(g.ops, [])
        self.assertEqual(e.requalify(1, 5), 73)
        self.code("requalification_required", e.set_level, 2, 5, 22)
        self.assertEqual(len(g.writes), 1)

    def test_unknown_target_needs_a_prior_addressed_query(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        self.code("address_not_observed", e.set_level, 1, 23, 10)
        self.assertEqual(len(g.writes), 1)
        self.assertEqual(e.query(1, 23), 73)
        self.assertEqual(e.set_level(1, 23, 10), 10)

    def test_absent_gear_is_not_level_zero(self):
        g, _, e = self.make()
        self.code("gateway_status_2", e.requalify, 1, 7)
        self.assertEqual(len(g.writes), 1)

    def test_lease_unavailable_unknown_and_arbitrary_unbound(self):
        g, _, e = self.make()
        g.live = False
        self.code("lease_unavailable", e.requalify, 1, 5)
        self.code("lease_transport_mismatch", DaliEngine, g, Gateway())
        g.live = True
        for token in (None, True, ("route", 123, "g"), Epoch("", 123, "x"),
                      Epoch("x", True, "g"), Epoch("x", 0xFFFFFFFF, "g"),
                      Epoch("x", 1, ""), Epoch("x", 1, " g"), Epoch("x", 1, "g\n")):
            g.check_code = lambda: token
            self.code("invalid_lease", e.requalify, 1, 5)
        self.assertEqual(g.ops, [])

    def test_new_generation_requires_explicit_probe_reusing_old_rejected(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        g.generation = "lease-b"
        self.code("requalification_required", e.set_level, 1, 5, 10)
        e.requalify(1, 5)
        g.generation = "lease-a"
        self.code("retired_generation", e.query, 1, 5)
        self.assertEqual(len(g.writes), 2)

    def test_route_or_serial_change_cannot_self_rebind(self):
        for attr, new in (("route", "other"), ("serial", 941)):
            with self.subTest(attr=attr):
                g, _, e = self.make()
                e.requalify(1, 5)
                setattr(g, attr, new)
                self.code("gateway_identity_changed", e.requalify, 1, 5)
                self.assertEqual(len(g.writes), 1)

    def test_mid_read_ownership_loss_never_actuates(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        def drop(k, a, n):
            if k == "H" and n == 32:
                g.live = False
        g.on_access = drop
        self.code("lease_unavailable", e.set_level, 1, 5, 220)
        self.assertEqual(len(g.writes), 1)
        g.live, g.on_access = True, None
        self.code("new_generation_required", e.query, 1, 5)

    def test_midtransaction_epoch_change_after_dapc_no_retry(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        def lose(b, p, f):
            g.normal(b, p, f)
            g.generation = "lease-b"
        g.on_submit = lose
        self.code("lease_changed", e.set_level, 1, 5, 110, acted=True)
        self.assertEqual(len(g.writes), 2)
        self.code("requalification_required", e.set_level, 1, 5, 110)

    def test_wb_dali3_130_power_and_heat_bracket_each_frame(self):
        # Captured health values on all three buses. The queue and lamp are synthetic.
        for bus, power, thermal in ((1, 1020, 1010), (2, 1021, 1011), (3, 1022, 1012)):
            with self.subTest(bus=bus):
                g, _, e = self.make()
                def snapshot(kind, addr, n):
                    if kind == "I" and 1050 <= addr <= 1052:
                        return [65534]
                g.on_access = snapshot
                self.assertEqual(e.requalify(bus, 5), 73)
                self.assertEqual(e.set_level(bus, 5, 84), 84)
                checks = [("D", power, 1), ("D", thermal, 1)]
                self.assertFalse(any(k == "I" and 1050 <= a <= 1052 for k, a, _ in g.ops))
                first, command, readback = g.writes
                self.assertEqual([op for op in g.ops if op[0] in ("D", "W")],
                                 checks + [("W", *first)] + checks +
                                 checks + [("W", *command)] + checks +
                                 checks + [("W", *readback)] + checks)

    def test_discrete_adapter_with_boolean_bits(self):
        g, _, e = self.make()
        g.power[2], g.heat[2] = True, False
        self.assertEqual(e.requalify(2, 5), 73)
        g.power[2] = False
        self.code("bus_not_normal", e.set_level, 2, 5, 80)
        self.assertEqual(len(g.writes), 1)

    def test_power_unreadable_never_falls_back_to_plausible_input_word(self):
        for reply, code in ((TimeoutError(), "io_read_failed"), ([], "malformed_register_reply"),
                            ([1, 1], "malformed_register_reply"), ([65534], "malformed_discrete_reply"),
                            (["1"], "malformed_discrete_reply"), ([1.0], "malformed_discrete_reply"),
                            ([0], "bus_not_normal")):
            with self.subTest(reply=reply):
                g, _, e = self.make()
                e.requalify(3, 5)
                g.ops.clear()
                def faulty(kind, addr, n):
                    if (kind, addr) == ("I", 1052):
                        return [1]
                    if (kind, addr) == ("D", 1022):
                        if isinstance(reply, Exception):
                            raise reply
                        return reply
                g.on_access = faulty
                self.code(code, e.set_level, 3, 5, 80)
                self.assertEqual(g.ops, [("D", 1022, 1)])
                self.assertFalse(e.can_set_cached(3, 5))
                g.on_access = None
                self.code("new_generation_required", e.requalify, 3, 5)
                self.assertEqual(len(g.writes), 1)

    def test_thermal_and_non_normal_power_new_generation_mandatory(self):
        for kind, v, code in (("power", 0, "bus_not_normal"), ("power", 2, "malformed_discrete_reply"),
                              ("power", 3, "malformed_discrete_reply"), ("power", 99, "malformed_discrete_reply"),
                              ("heat", 1, "overtemperature")):
            with self.subTest(kind=kind, v=v):
                g, _, e = self.make()
                e.requalify(2, 5)
                getattr(g, kind)[2] = v
                self.code(code, e.set_level, 2, 5, 80)
                g.power[2], g.heat[2] = 1, 0
                self.code("new_generation_required", e.set_level, 2, 5, 80)
                self.assertEqual(len(g.writes), 1)
                g.generation = "restored"
                self.assertEqual(e.requalify(2, 5), 73)

    def test_power_fault_after_dapc_unconfirmed_no_readback(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        def power_cut(b, p, f):
            g.normal(b, p, f)
            g.power[b] = 0
        g.on_submit = power_cut
        self.code("bus_not_normal", e.set_level, 1, 5, 82, acted=True)
        self.assertEqual(len(g.writes), 2)

    def test_corrupt_read_and_short_response(self):
        for value in (None, object(), [], [0, 0], ["1"], [True], [-1], [65536], b"\0\1"):
            with self.subTest(value=repr(value)):
                g, _, e = self.make()
                g.read_input = lambda *_: value
                self.code("malformed_register_reply", e.requalify, 1, 5)
                self.assertEqual(g.writes, [])
        g, _, e = self.make()
        g.read_discrete = lambda *_: [2]
        self.code("malformed_discrete_reply", e.requalify, 1, 5)
        self.assertFalse(g.writes)

    def test_nonempty_queue_any_slot_refuses_even_healthy_current(self):
        for slot in (0, 3, 15):
            g, _, e = self.make()
            g.slots[3][2*slot+1] = 0xA000
            self.code("queue_not_idle", e.requalify, 3, 23)
            self.assertFalse(g.writes)
            self.code("new_generation_required", e.requalify, 3, 23)

    def test_external_pointer_movement_or_reset_between_calls(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        g.pointer[1] = 0
        self.code("pointer_moved_since_last_receipt", e.set_level, 1, 5, 100)
        self.assertEqual(len(g.writes), 1)

    def test_pointer_changed_during_preflight_no_write(self):
        g, _, e = self.make()
        def move(k, a, n):
            if k == "I" and a == 1500:
                g.pointer[1] = 1
        g.on_access = move
        self.code("pointer_changed_before_submit", e.requalify, 1, 5)
        self.assertFalse(g.writes)

    def test_wrap_and_insufficient_readback_space_block_before_action(self):
        g, _, e = self.make()
        g.pointer[1] = 13
        e.requalify(1, 5)
        self.code("wrap_not_qualified", e.set_level, 1, 5, 152)
        self.assertEqual(len(g.writes), 1)
        self.assertEqual(e.query(1, 5), 73)   # 14 -> 15 proved, no crossing 15
        self.code("wrap_not_qualified", e.query, 1, 5)
        self.assertEqual(len(g.writes), 2)
        for p in (16, 255, 65535):
            g, _, e = self.make()
            g.pointer[2] = p
            self.code("invalid_pointer", e.requalify, 2, 5)
            self.assertFalse(g.writes)

    def test_only_exact_slot_is_evidence(self):
        g, _, e = self.make()
        g.pointer[2] = 4
        def wrong_slot(b, p, f):
            g.finish(b, p, None)
            g.answers[b][p+1] = 0x149
        g.on_submit = wrong_slot
        self.code("no_fresh_completion", e.requalify, 2, 5)
        self.assertEqual(g.writes, [(2408, (0x0BA0, 8192))])

    def test_previous_identical_bf_with_advance_never_returns_success(self):
        g, _, e = self.make()
        g.answers[1][0] = 0x149
        # Simulate ACK+pointer+consumed priority with no new BF write.
        g.on_submit = lambda b, p, f: g.finish(b, p, None)
        self.code("no_fresh_completion", e.requalify, 1, 5)
        self.assertEqual(len(g.writes), 1)
        self.code("new_generation_required", e.requalify, 1, 5)

    def test_observed_postwrite_pending_then_same_bf_is_fresh(self):
        g, _, e = self.make()
        g.answers[1][0] = 0x149
        def submit(b, p, f):
            g.answers[b][p] = 0
            samples = [0]
            def complete(k, a, n):
                if k == "I" and a == 1500:
                    if samples:
                        samples.pop()
                        return [0]
                    g.finish(b, p, 0x149)
            g.on_access = complete
        g.on_submit = submit
        self.assertEqual(e.requalify(1, 5), 73)

    def test_buffer_changed_but_no_pointer_completion_is_not_success(self):
        g, _, e = self.make()
        def no_ptr(b, p, f):
            g.answers[b][p] = 0x149
            g.slots[b][2*p+1] = 0
        g.on_submit = no_ptr
        self.code("no_fresh_completion", e.requalify, 1, 5)
        self.assertEqual(len(g.writes), 1)

    def test_ignore_garbage_low_octet_on_no_answer_not_fresh(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        g.answers[1][1] = 0x2BB
        # Normal DAPC will finish with 0x0200. Arbitrary low byte change
        # without an observed pending state is NOT proof of fresh completion.
        self.code("no_fresh_completion", e.set_level, 1, 5, 21, acted=True)
        self.assertEqual(len(g.writes), 2)

    def test_unexpected_postsubmit_pointer_never_retargets_or_retries(self):
        g, _, e = self.make()
        def jump(b, p, f):
            g.normal(b, p, f)
            g.pointer[b] = 7
        g.on_submit = jump
        self.code("unexpected_pointer", e.requalify, 1, 5)
        self.assertEqual(len(g.writes), 1)

    def test_statuses_not_levels_and_reserved_mask(self):
        for status in (2, 3, 4, 5, 6, 7):
            g, _, e = self.make()
            g.on_submit = lambda b,p,f: g.finish(b, p, status*256)
            self.code("gateway_status_%s" % status, e.requalify, 1, 5)
            self.assertEqual(len(g.writes), 1)
        for word, code in ((0x1FF, "reserved_level"), (0x800, "unknown_gateway_status")):
            g, _, e = self.make()
            g.on_submit = lambda b,p,f: g.finish(b, p, word)
            self.code(code, e.requalify, 3, 23)

    def test_dapc_with_unexpected_bf_is_not_confirmed(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        g.on_submit = lambda b,p,f: g.finish(b, p, 0x100+22)
        self.code("gateway_status_1", e.set_level, 1, 5, 22, acted=True)
        self.assertEqual(len(g.writes), 2)

    def test_different_readback_minimum_fade_is_not_requested_success(self):
        g, _, e = self.make()
        e.requalify(3, 5)
        def fade(b, p, f):
            if not (f >> 8 & 1):
                g.finish(b, p, 0x200)
            else:
                g.normal(b, p, f)
        g.on_submit = fade
        exc = self.code("readback_mismatch", e.set_level, 3, 5, 12, acted=True)
        self.assertIsInstance(exc, ReadbackMismatch)
        self.assertEqual((exc.requested, exc.observed), (12, 73))
        self.assertEqual(len(g.writes), 3)
        self.code("new_generation_required", e.requalify, 3, 5)

    def test_same_level_fresh_receipt_succeeds(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        self.assertEqual(e.set_level(1, 5, 73), 73)
        self.assertEqual(len(g.writes), 3)

    def test_dapc_lost_ack_mutates_gear_but_never_retransmitted(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        def drop(b, p, f):
            g.normal(b, p, f)
            raise TimeoutError("lost ack")
        g.on_submit = drop
        self.code("fc16_ack_unconfirmed", e.set_level, 1, 5, 15, acted=True)
        self.assertEqual(g.gear[(1, 5)], 15)
        self.code("new_generation_required", e.query, 1, 5)
        self.assertEqual(len(g.writes), 2)
        g.generation, g.on_submit = "lease-b", None
        self.assertEqual(e.requalify(1, 5), 15)
        self.assertEqual(len(g.writes), 3)

    def test_ack_bad_value_is_not_acceptance(self):
        for v in (False, True, [], b"OK", 0):
            g, _, e = self.make()
            g.on_submit = lambda b,p,f: v
            self.code("invalid_ack_contract", e.requalify, 1, 5)
            self.assertEqual(len(g.writes), 1)

    def test_frozen_clock_max_polls_and_hard_deadline(self):
        g, c, e = self.make(max_polls=3)
        e.sleep = lambda _: None  # intentionally non-advancing
        g.on_submit = lambda *_: None
        self.code("no_fresh_completion", e.requalify, 1, 5)
        self.assertLess(len(g.ops), 40)
        g, c, e = self.make(timeout=.05, max_polls=50)
        g.on_submit = lambda *_: None
        self.code("deadline", e.requalify, 1, 5)
        self.assertLess(len(g.ops), 40)

    def test_occupied_foreign_slot_and_replaced_own_slot(self):
        for sibling in (True, False):
            g, _, e = self.make()
            def clash(b, p, f):
                j = p + 1 if sibling else p
                g.slots[b][2*j:2*j+2] = [f ^ 7, 0x2000]
            g.on_submit = clash
            self.code("other_slot_queued" if sibling else "submitted_slot_replaced", e.requalify, 1, 5)
            self.assertEqual(len(g.writes), 1)

    def test_valid_marker_does_not_override_active_own_priority(self):
        g, _, e = self.make()
        def still_queued(b, p, f):
            g.answers[b][p] = 0x149
            g.pointer[b] = p+1
        g.on_submit = still_queued
        self.code("no_fresh_completion", e.requalify, 1, 5)

    def test_late_marker_change_on_second_read(self):
        g, _, e = self.make()
        def alter(b, p, f):
            g.normal(b, p, f)
            count = [0]
            def mutate(k, a, n):
                if k == "I" and a == 1500:
                    count[0] += 1
                    return [0x149 if count[0] == 1 else 0x1AA]
            g.on_access = mutate
        g.on_submit = alter
        self.code("unstable_receipt", e.requalify, 1, 5)

    def test_process_shared_mutex_covers_reentrant_other_engine_and_set_pair(self):
        g, c, e = self.make()
        other = DaliEngine(g, g, clock=c, sleep=c.sleep, max_polls=5)
        e.requalify(1, 5)
        def compete(b, p, f):
            self.code("operation_in_flight", other.requalify, b, 5)
            self.code("operation_in_flight", e.query, b, 5)
            g.normal(b, p, f)
        g.on_submit = compete
        self.assertEqual(e.set_level(1, 5, 191), 191)
        self.assertEqual(len(g.writes), 3)

    def test_separate_thread_cannot_interleave_other_bus_on_shared_gateway(self):
        g, _, e = self.make()
        _, _, other = self.make(g)
        active, release = threading.Event(), threading.Event()
        result = []
        def block(b, p, f):
            active.set()
            if not release.wait(2):
                raise AssertionError("test timed out")
            g.normal(b, p, f)
        def first():
            result.append(e.requalify(1, 5))
        g.on_submit = block
        t = threading.Thread(target=first)
        t.start()
        self.assertTrue(active.wait(2))
        try:
            self.code("operation_in_flight", other.requalify, 3, 23)
        finally:
            release.set()
            t.join(2)
        self.assertEqual(result, [73])
        self.assertEqual(len(g.writes), 1)

    def test_reconstructing_engine_does_not_erase_ambiguous_generation(self):
        g, _, e = self.make()
        g.on_submit = lambda *_: None
        self.code("no_fresh_completion", e.requalify, 1, 5)
        _, _, another = self.make(g)
        self.code("new_generation_required", another.requalify, 1, 5)
        self.assertEqual(len(g.writes), 1)

    def test_final_authorization_withdrawal_after_preflight(self):
        for token in (False, None, 1, "yes", "exception"):
            g, _, e = self.make()
            e.requalify(1, 5)
            before = len(g.ops)
            n = []
            def final_gate():
                n.append(len(g.ops))
                if token == "exception":
                    raise RuntimeError("session down")
                return token
            self.code("command_expired", e.set_level_guarded, 1, 5, 123, final_gate)
            self.assertEqual(len(g.writes), 1)
            self.assertEqual(len(n), 1)
            self.assertGreater(n[0], before)
            self.assertEqual(n[0], len(g.ops))
            self.assertEqual(e.query(1, 5), 73)  # command cancellation, no ambiguity

    def test_guarded_success_only_one_authorization_and_no_intervening_io(self):
        g, _, e = self.make()
        e.requalify(1, 5)
        events = []
        def yes():
            events.append(len(g.ops))
            return True
        self.assertEqual(e.set_level_guarded(1, 5, 123, yes), 123)
        self.assertEqual(len(events), 1)
        self.assertEqual(g.ops[events[0]], ("W", 1402, (0x0A7B, 0x2000)))

    def test_late_authorizer_deadline(self):
        g, c, e = self.make()
        e.requalify(1, 5)
        def expired():
            c.now += 2
            return True
        self.code("command_expired", e.set_level_guarded, 1, 5, 123, expired)
        self.assertEqual(len(g.writes), 1)

    def test_mutated_separate_lease_transport_binding_fails_before_queue(self):
        class Lease:
            def __init__(self, io):
                self.bound_io = io
            def check(self):
                return g.check()
        g = Gateway()
        lease = Lease(g)
        e = DaliEngine(g, lease)
        e.requalify(1, 5)
        def detach(k, a, n):
            if k == "I" and a == 1501:
                lease.bound_io = Gateway()
        g.on_access = detach
        self.code("lease_transport_mismatch", e.set_level, 1, 5, 70)
        self.assertEqual(len(g.writes), 1)

    def test_hardware_restarted_during_requalify(self):
        g, _, e = self.make()
        initial = [True]
        def change():
            if initial:
                initial.clear()
                return Epoch(g.route, g.serial, "before")
            return Epoch(g.route, g.serial, "after")
        g.check_code = change
        self.code("lease_changed", e.requalify, 1, 5)
        self.assertEqual(g.ops, [])


if __name__ == "__main__":
    unittest.main()
