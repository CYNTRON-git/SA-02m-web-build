"""Model self-checks with independent, literal Modbus/DALI vectors (no production imports)."""
from collections import namedtuple
import unittest

from wb_dali_lab import LabLease, LabRefusal, QueueLab


class ModelChecks(unittest.TestCase):
    def setUp(self):
        self.m = QueueLab()
        for b, level in ((1, 21), (2, 87), (3, 184)):
            self.m.add_gear(b, 9, level)

    def test_literal_vectors_all_buses_and_distinct_state(self):
        # addr 9: command first byte 0x13, DAPC first byte 0x12.
        for bus, regs, level in [(1, (1400, 1432, 1500), 21), (2, (2400, 2432, 2500), 87),
                                 (3, (3400, 3432, 3500), 184)]:
            h, ptr, inp = regs
            with self.subTest(bus=bus):
                self.m.write_holding(h, [0x13A0, 0x2000])
                self.assertEqual(self.m.read_holding(ptr, 1), [0])
                self.assertEqual(self.m.read_input(inp, 1), [0])
                self.assertEqual(self.m.read_holding(h, 2), [0x13A0, 0x2000])
                self.m.sleep(0.10)
                self.assertEqual(self.m.read_holding(ptr, 1), [1])
                self.assertEqual(self.m.read_input(inp, 1), [0x0100 + level])
                self.assertEqual(self.m.read_holding(h + 1, 1), [0])
        self.m.write_holding(2402, [0x1200, 0x2000])
        self.m.sleep(0.1)
        self.assertEqual(self.m.read_input(2501, 1), [0x0200])
        self.m.write_holding(2404, [0x13A0, 0x2000])
        self.m.sleep(0.1)
        self.assertEqual(self.m.read_input(2502, 1), [0x0100])
        self.assertEqual([self.m.buses[i].levels[9] for i in (1, 2, 3)], [21, 0, 184])

    def test_queue_ring_model_wrap_without_reset(self):
        self.m.prime(3, pointer=15, stale_word=0x0155)
        self.m.write_holding(3430, [0x13A0, 0x2000])
        self.m.sleep(0.2)
        self.assertEqual(self.m.read_input(3515, 1), [0x01B8])
        self.assertEqual(self.m.read_holding(3432, 1), [0])
        self.m.write_holding(3400, [0x13A0, 0x2000])
        self.m.sleep(0.2)
        self.assertEqual(self.m.read_holding(3432, 1), [1])

    def test_fc_banks_are_not_interchangeable(self):
        for callback, p in ((self.m.read_input, (1432, 1)), (self.m.read_holding, (1500, 1)),
                            (self.m.read_input, (1010, 1)), (self.m.read_holding, (1050, 1)),
                            (self.m.read_input, (1050, 1)), (self.m.read_input, (1020, 1)),
                            (self.m.read_holding, (1020, 1)), (self.m.read_discrete, (1022, 2)),
                            (self.m.read_discrete, (1050, 1)), (self.m.read_input, (1515, 2)),
                            (self.m.read_holding, (1432, 2))):
            with self.subTest(p=p), self.assertRaises(LabRefusal):
                callback(*p)
        self.m.buses[2].thermal = 1
        self.m.buses[3].power_state = 0
        self.assertEqual(self.m.read_discrete(1010, 3), [0, 1, 0])
        self.assertEqual(self.m.read_discrete(1020, 3), [1, 1, 0])

    def test_pilot_never_resets_or_submits_single_or_other_scope(self):
        denied = [(1432, [0]), (1432, [0, 0]), (1800, [0x13A0, 0x2000]), (1430, [0x13A0, 0x2000]),
                  (1401, [0x13A0, 0x2000]), (1400, [0xFFA0, 0x2000]), (1400, [0x80A0, 0x2000]),
                  (1400, [0x13A3, 0x2000]), (1400, [0x12FF, 0x2000]), (1400, [0x13A0, 0x3000]),
                  (1400, [0x13A0, 0]), (1400, [0x13A0, 0x2200]), (1400, [True, 0x2000])]
        for address, words in denied:
            with self.subTest(address=address, words=words), self.assertRaises(LabRefusal):
                self.m.write_holding(address, words)
        self.assertEqual(self.m.accepted, [])

    def test_repeated_bf_is_not_evidence_of_fresh_response(self):
        stale = 0x0115
        self.m.prime(1, pointer=1, stale_word=stale)
        self.m.fault(1, "stalled")
        self.m.write_holding(1402, [0x13A0, 0x2000])
        self.m.sleep(1000)
        self.assertEqual(self.m.read_holding(1432, 1), [1])
        self.assertEqual(self.m.read_input(1501, 1), [stale])
        self.assertFalse(any(x["event"] == "finished" for x in self.m.trace))

    def test_optional_pending_zero_not_assumed(self):
        m = QueueLab(clear_old_answer_on_submit=True)
        m.add_gear(1, 9, 21)
        m.prime(1, pointer=0, stale_word=0x0115)
        m.write_holding(1400, [0x13A0, 0x2000])
        self.assertEqual(m.read_input(1500, 1), [0])
        m.sleep(1)
        self.assertEqual(m.read_input(1500, 1), [0x0115])

    def test_dead_ack_has_already_accepted_a_physical_effect(self):
        self.m.fault(1, "ack_lost", match="set")
        with self.assertRaises(TimeoutError):
            self.m.write_holding(1400, [0x12FE, 0x2000])
        self.assertEqual(len(self.m.accepted), 1)
        self.assertEqual(self.m.buses[1].levels[9], 21)
        self.m.sleep(1)
        self.assertEqual(self.m.buses[1].levels[9], 254)
        self.assertEqual(self.m.read_input(1500, 1), [0x0200])

    def test_query_errors_do_not_become_a_level(self):
        for mode, word in (("no_data", 0), ("no_bf", 0x0200), ("damaged_bf", 0x0300),
                           ("no_power", 0x0400), ("thermal", 0x0500), ("old_length_error", 0x0600),
                           ("delivery_unknown", 0x0700), ("unknown_status", 0x8500), ("mask_bf", 0x01FF)):
            m = QueueLab()
            m.add_gear(1, 9, 77)
            m.fault(1, mode)
            m.write_holding(1400, [0x13A0, 0x2000])
            m.sleep(1)
            with self.subTest(mode=mode):
                self.assertEqual(m.read_input(1500, 1), [word])
                self.assertEqual(m.read_holding(1432, 1), [1])

    def test_unknown_delivery_and_mismatch_are_separate(self):
        self.m.fault(1, "delivery_unknown", match="set")
        self.m.write_holding(1400, [0x1244, 0x2000])
        self.m.sleep(1)
        self.assertEqual(self.m.read_input(1500, 1), [0x0700])
        self.assertEqual(self.m.buses[1].levels[9], 0x44)  # may have reached driver
        self.m.fault(1, "mismatch", match="set")
        self.m.write_holding(1402, [0x1245, 0x2000])
        self.m.sleep(1)
        self.assertEqual(self.m.read_input(1501, 1), [0x0200])
        self.assertEqual(self.m.buses[1].levels[9], 0x44)  # e.g. fade/bound/driver mismatch

    def test_concurrent_lanes_pending_late_and_foreign_cursor(self):
        self.m.fault(1, "late")
        self.m.fault(2, "foreign_step")
        for register in (1400, 2400, 3400):
            self.m.write_holding(register, [0x13A0, 0x2000])
        self.m.sleep(0.1)
        self.assertEqual([self.m.read_holding(n, 1) for n in (1432, 2432, 3432)], [[0], [2], [1]])
        with self.assertRaises(LabRefusal):
            self.m.write_holding(1400, [0x13A0, 0x2000])
        self.m.sleep(31)
        self.assertEqual(self.m.read_holding(1432, 1), [1])
        self.assertEqual(len(self.m.accepted), 3)

    def test_epoch_revocation_and_identity(self):
        lease = LabLease(self.m, namedtuple("Epoch", ("route", "gateway_serial", "generation")))
        before = lease.check()
        self.assertIs(lease.bound_io, self.m)
        self.m.fault(1, "epoch_change")
        self.m.write_holding(1400, [0x13A0, 0x2000])
        self.m.sleep(1)
        self.assertNotEqual(before.generation, lease.check().generation)
        self.assertEqual(before.gateway_serial, lease.check().gateway_serial)
        lease.active = False
        with self.assertRaises(RuntimeError):
            lease.check()


if __name__ == "__main__":
    unittest.main()

