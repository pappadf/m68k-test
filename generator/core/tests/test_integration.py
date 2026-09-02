"""End-to-end checks against a real harness.

These are the tests that can catch a protocol misunderstanding, and they
need a built harness.  Without one they skip themselves and say so —
never pass quietly, because a green run that tested nothing is worse than
a skipped one.
"""

import unittest

from generator.core.harness import DEFAULT_HARNESS, Harness
from generator.core.readset import analyze, ccr_read_set, observable
from generator.core.state import CODE_BASE, DATA_BASE, STACK_TOP, State

HAVE_HARNESS = DEFAULT_HARNESS.exists()
REASON = f"no harness at {DEFAULT_HARNESS}; run `make harness`"


def base_state(**regs):
    s = State()
    s.fill(0x1234)
    s.set("pc", CODE_BASE)
    s.set("sr.s", 1)
    s.set("sr.i", 7)
    s.set("isp", STACK_TOP)
    s.set("usp", STACK_TOP)
    for k, v in regs.items():
        s.set(k.replace("__", "."), v)
    return s


@unittest.skipUnless(HAVE_HARNESS, REASON)
class TestHarness(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Harness(cpu="68000")

    @classmethod
    def tearDownClass(cls):
        cls.h.close()

    def test_add_computes(self):
        r = self.h.step(base_state(d0=5, d1=7), bytes.fromhex("D200"))
        self.assertEqual(r.final.regs["d1"], 12)
        self.assertEqual(r.final.regs["pc"], CODE_BASE + 2)
        self.assertIsNone(r.exception)

    def test_a_step_is_deterministic(self):
        s = base_state(d0=0x1234, d1=0x5678)
        a = self.h.step(s, bytes.fromhex("D200"))
        b = self.h.step(s, bytes.fromhex("D200"))
        self.assertEqual(observable(a, a.writes), observable(b, b.writes))

    def test_the_fetch_is_reported_and_is_not_data(self):
        r = self.h.step(base_state(), bytes.fromhex("4E71"))
        self.assertEqual([(a.addr, a.width) for a in r.fetches()],
                         [(CODE_BASE, 2)])
        self.assertEqual(r.data_accesses(), [])

    def test_memory_reads_are_exact(self):
        s = base_state(a0=DATA_BASE)
        r = self.h.step(s, bytes.fromhex("2010"))          # move.l (a0),d0
        self.assertEqual([(a.addr, a.width) for a in r.mem_reads()],
                         [(DATA_BASE, 4)])
        self.assertEqual(r.final.regs["d0"],
                         int.from_bytes(s.read_bytes(DATA_BASE, 4), "big"))

    def test_absent_elements_are_omitted_not_zeroed(self):
        # A 68000 has no VBR, no master stack pointer and no FPU.  The
        # harness omitting them is what lets every other component agree
        # about the presence set without a second table.
        r = self.h.step(base_state(), bytes.fromhex("4E71"))
        for absent in ("vbr", "msp", "fp0", "fpcr", "tc040"):
            self.assertNotIn(absent, r.final.regs)
        self.assertIn("usp", r.final.regs)

    def test_a_trap_takes_its_vector_and_pushes_a_frame(self):
        s = base_state()
        s.write_bytes(0x88, (0x3000).to_bytes(4, "big"))    # vector 34
        r = self.h.step(s, bytes.fromhex("4E42"))           # trap #2
        self.assertEqual(r.exception, 34)
        self.assertEqual(r.final.regs["pc"], 0x3000)
        self.assertLess(r.final.regs["isp"], STACK_TOP)
        self.assertTrue(r.mem_writes())

    def test_dis_is_the_encoding_oracle(self):
        status, words, text = self.h.dis(CODE_BASE, bytes.fromhex("D200"))
        self.assertEqual((status, words, text), ("O", 1, "add.b d0,d1"))

    def test_dis_reports_an_illegal_word(self):
        status, _, _ = self.h.dis(CODE_BASE, bytes.fromhex("4AFC0000"))
        self.assertIn(status, "OIRF")

    def test_a_model_stub_does_not_desynchronize_the_protocol(self):
        # CALLM and RTM are deliberately not modelled and the model says
        # so on stdout.  One such line used to put the reader a command
        # behind for the rest of the session.
        h = Harness(cpu="68020", fpu="68881")
        try:
            h.step(base_state(), bytes.fromhex("06C0"))     # rtm
            status, _, text = h.dis(CODE_BASE, bytes.fromhex("D200"))
            self.assertEqual((status, text), ("O", "add.b d0,d1"))
        finally:
            h.close()

    def test_an_address_outside_the_store_is_recorded_not_fatal(self):
        # An 020+ can drive all 32 address lines and a candidate with a
        # random address register does.  The access must be *reported* —
        # that is how the generator knows to drop the candidate — and the
        # harness must survive it.  An unclamped dirty-range once made
        # the next RESET memset four gigabytes from a 16 MiB buffer, and
        # the harness died mid-run with an empty stderr.
        h = Harness(cpu="68020", fpu="68881")
        try:
            s = base_state(a0=0xFFFFFFF0)
            for _ in range(10):
                r = h.step(s, bytes.fromhex("2010"))       # move.l (a0),d0
            self.assertIn((0xFFFFFFF0, 4),
                          [(a.addr, a.width) for a in r.mem_reads()])
        finally:
            h.close()

    def test_dis_answers_as_the_requested_member_before_any_step(self):
        # The harness starts as a 68000, and `dis` does not reset.  A
        # 68020 client that decoded before its first step used to get a
        # 68000's answer, which rejected every CMP2 candidate as "not
        # that instruction" — and could have labelled a word that decodes
        # differently on two members with the wrong one.
        h = Harness(cpu="68020", fpu="68881")
        try:
            status, _, text = h.dis(CODE_BASE, bytes.fromhex("00D00000"))
            self.assertEqual(status, "O")
            self.assertTrue(text.startswith("cmp2"), text)
        finally:
            h.close()

    def test_many_model_diagnostics_do_not_deadlock(self):
        # The harness gives the model stderr so that its diagnostics
        # cannot land inside a protocol response.  The model prints one
        # per unimplemented instruction, and a generation run asks for a
        # great many; an unread stderr pipe holds 64 KiB and then blocks
        # its writer, and a harness blocked writing to stderr never
        # answers the STEP the client is waiting for.  Both processes
        # then sleep forever using no CPU, which looks exactly like slow
        # progress.  400 steps is well past the pipe's capacity.
        h = Harness(cpu="68020", fpu="68881")
        try:
            s = base_state()
            for _ in range(400):
                r = h.step(s, bytes.fromhex("06C0"))       # rtm, not modelled
            self.assertEqual(r.todo, "model-stub")
            self.assertTrue(h.stderr_tail())
        finally:
            h.close()

    def test_choices_are_reported(self):
        # As many as the model says it has, contiguously numbered from
        # zero: the harness asks api_choice_count rather than holding a
        # table of its own, so a model that adds one is not silently
        # screened against fewer.
        choices = self.h.choices()
        self.assertEqual(sorted(choices), list(range(len(choices))))
        self.assertGreaterEqual(len(choices), 14)


@unittest.skipUnless(HAVE_HARNESS, REASON)
class TestAnalysis(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.h = Harness(cpu="68000")

    @classmethod
    def tearDownClass(cls):
        cls.h.close()

    def test_add_reads_exactly_its_two_operands(self):
        a = analyze(self.h, base_state(d0=5, d1=7), bytes.fromhex("D200"))
        self.assertTrue(a.ok)
        self.assertEqual({r for r in a.reads if r.startswith("d")}, {"d0", "d1"})
        self.assertIn("d1", a.writes)
        self.assertIn("sr.c", a.writes)

    def test_a_same_value_write_is_still_a_write(self):
        # `moveq #0,d0` with d0 already zero changes nothing, and the
        # change-set cannot see it.  A runner randomizes d0, so a vector
        # that omitted it would fail a correct emulator.
        a = analyze(self.h, base_state(d0=0), bytes.fromhex("7000"))
        self.assertIn("d0", a.writes)

    def test_a_read_modify_write_register_counts_as_written(self):
        # The 68040's F-line path clears FPSR's sticky exception status
        # byte.  A baseline whose FPSR was already zero shows no change,
        # and a probe that asks "does it come back to the baseline's
        # value?" answers no — because a read-modify-write register never
        # does.  The right question is whether it still holds what it was
        # forced to.
        h = Harness(cpu="68040", fpu="68040")
        try:
            s = base_state()
            s.set("fpsr", 0)
            s.write_bytes(0, bytes.fromhex("00000800"))
            op = bytes.fromhex("F23847150000")          # flog10.s (0).w,fp6
            a = analyze(h, s, op, seed=11)
            self.assertIn("fpsr", a.writes)
            self.assertTrue(a.ok)
        finally:
            h.close()

    def test_lt_depends_on_both_n_and_v(self):
        # The bug this exists to prevent: perturbing N and V together
        # left `N xor V` constant, so 23 vectors shipped without listing
        # the flags their condition was computed from.
        s = base_state()
        reads, steps = ccr_read_set(self.h, s, bytes.fromhex("5DC0"),  # slt d0
                                    self.h.step(s, bytes.fromhex("5DC0")),
                                    watch={"d0"})
        self.assertEqual(reads, {"sr.n", "sr.v"})
        self.assertEqual(steps, 32)

    def test_hi_depends_on_both_c_and_z(self):
        s = base_state()
        reads, _ = ccr_read_set(self.h, s, bytes.fromhex("52C0"),      # shi d0
                                self.h.step(s, bytes.fromhex("52C0")),
                                watch={"d0"})
        self.assertEqual(reads, {"sr.c", "sr.z"})

    def test_an_unconditional_instruction_reads_no_flags(self):
        s = base_state(d0=1)
        reads, _ = ccr_read_set(self.h, s, bytes.fromhex("7042"),      # moveq
                                self.h.step(s, bytes.fromhex("7042")),
                                watch={"d0"})
        self.assertEqual(reads, set())

    def test_a_branch_to_itself_lists_its_flag(self):
        # `bvs.s` with displacement -2 branches to itself: the taken path
        # leaves `pc` where it was, so the change-set never mentions it
        # and the flag that decides the path was invisible to every
        # probe.  With V set on entry the vector shipped asserting the
        # taken `pc` and listing no flag at all.
        s = base_state(sr__v=1)
        a = analyze(self.h, s, bytes.fromhex("69FE"), seed=3)
        self.assertTrue(a.ok)
        self.assertIn("sr.v", a.reads)
        self.assertIn("pc", a.writes)

    def test_a_loop_whose_paths_share_a_pc_lists_its_flag(self):
        # `dbne d5,+2` reaches the same `pc` either way and differs only
        # in whether d5 was decremented — which happens on the path the
        # baseline (Z clear, condition true) does not take.
        s = base_state(sr__z=0, d5=5)
        a = analyze(self.h, s, bytes.fromhex("56CD0002"), seed=3)
        self.assertTrue(a.ok)
        self.assertIn("sr.z", a.reads)
        self.assertIn("d5", a.writes)

    def test_an_fpu_conditional_lists_the_fpsr_it_reads_and_writes(self):
        # `fbnlt.w` with displacement 0: the taken and not-taken paths
        # reach the same pc, and the only effect a NaN has is to set
        # BSUN and IOP in the FPSR.  With the FPSR at zero on entry the
        # write never happens in the baseline, so nothing but an
        # exhaustive sweep of the condition codes finds it.
        h = Harness(cpu="68030", fpu="68882")
        try:
            s = base_state(fpsr=0, fpcr=0)
            a = analyze(h, s, bytes.fromhex("F29B0000"), seed=5)
            self.assertTrue(a.ok)
            self.assertIn("fpsr", a.reads)
            self.assertIn("fpsr", a.writes)
        finally:
            h.close()

    def test_addx_reads_the_extend_flag_and_not_the_carry(self):
        s = base_state(d0=1, d1=2)
        op = bytes.fromhex("D301")                                    # addx.b
        reads, _ = ccr_read_set(self.h, s, op, self.h.step(s, op),
                                watch={"d1", "sr.x", "sr.z"})
        self.assertIn("sr.x", reads)
        self.assertNotIn("sr.c", reads)


if __name__ == "__main__":
    unittest.main()
