"""The undefined map: output category 3."""

import unittest

from generator.undefined.entries import Context, ENTRIES, undefined_for


def ctx(mnemonic, exception=None, **final):
    return Context(mnemonic=mnemonic, exception=exception,
                   final=final, initial={})


class TestBCD(unittest.TestCase):
    def test_n_and_v_are_undefined_unconditionally(self):
        for m in ("abcd", "sbcd", "nbcd"):
            self.assertEqual(undefined_for(ctx(m)), {"sr.n", "sr.v"})

    def test_z_and_c_are_defined(self):
        # Z is the sticky kind and X/C are the decimal carry; the manual
        # defines all three.
        for m in ("abcd", "sbcd", "nbcd"):
            marked = undefined_for(ctx(m))
            self.assertNotIn("sr.z", marked)
            self.assertNotIn("sr.c", marked)
            self.assertNotIn("sr.x", marked)


class TestDivide(unittest.TestCase):
    def test_undefined_only_on_overflow(self):
        self.assertEqual(undefined_for(ctx("divu", **{"sr.v": 0})), set())
        self.assertEqual(undefined_for(ctx("divu", **{"sr.v": 1})),
                         {"sr.n", "sr.z"})

    def test_v_and_c_stay_defined_on_overflow(self):
        marked = undefined_for(ctx("divs", **{"sr.v": 1}))
        self.assertNotIn("sr.v", marked)
        self.assertNotIn("sr.c", marked)

    def test_zero_divide_marks_n_z_and_v_whatever_v_was(self):
        # The bug this exists to prevent: the overflow rule read the
        # final V, which on a zero divide is just the untouched input V,
        # so whether N and Z were marked depended on a random input flag
        # and V itself was asserted.
        for v in (0, 1):
            marked = undefined_for(ctx("divs", exception=5, **{"sr.v": v}))
            self.assertEqual(marked, {"sr.n", "sr.z", "sr.v"})
        for m in ("divu", "divul", "divsl"):
            self.assertIn("sr.v", undefined_for(ctx(m, exception=5)))

    def test_zero_divide_keeps_c(self):
        self.assertNotIn("sr.c", undefined_for(ctx("divu", exception=5)))


class TestInvalidBcdDigits(unittest.TestCase):
    def _ctx(self, mnemonic, reads=(), initial=None, mem_reads=None,
             writes=(), mem_writes=()):
        return Context(mnemonic=mnemonic, exception=None, final={},
                       initial=initial or {}, reads=frozenset(reads),
                       writes=frozenset(writes), mem_reads=mem_reads or {},
                       mem_writes=tuple(mem_writes))

    def test_valid_digits_mark_only_n_and_v(self):
        c = self._ctx("abcd", reads={"d0", "d1", "sr.x"},
                      initial={"d0": 0x99, "d1": 0x01}, writes={"d1"})
        self.assertEqual(undefined_for(c), {"sr.n", "sr.v"})

    def test_a_register_operand_above_9_marks_the_result(self):
        # 0x6A: the low digit is not BCD.
        c = self._ctx("abcd", reads={"d0", "d1", "sr.x"},
                      initial={"d0": 0x2C, "d1": 0x6A}, writes={"d1"})
        self.assertEqual(undefined_for(c),
                         {"sr.n", "sr.v", "sr.x", "sr.z", "sr.c", "d1"})

    def test_a_memory_operand_above_9_marks_the_byte(self):
        c = self._ctx("sbcd", reads={"a0", "a1", "sr.x"},
                      mem_reads={0x2FFF: 0xA0, 0x3FFF: 0x12},
                      mem_writes=[(0x3FFF, 1)])
        self.assertIn("mem:0x00003FFF+1", undefined_for(c))
        self.assertNotIn("d0", undefined_for(c))

    def test_only_the_bytes_read_count(self):
        # d2 holds an invalid digit but the instruction never read it.
        c = self._ctx("nbcd", reads={"d0", "sr.x"},
                      initial={"d0": 0x42, "d2": 0xFF}, writes={"d0"})
        self.assertEqual(undefined_for(c), {"sr.n", "sr.v"})


class TestPtest040(unittest.TestCase):
    def test_translation_off_marks_the_mmusr(self):
        c = Context(mnemonic="ptestr", exception=None, final={}, initial={},
                    present=frozenset({"mmusr040", "tc040"}))
        self.assertEqual(undefined_for(c), {"mmusr040"})

    def test_translation_on_does_not(self):
        c = Context(mnemonic="ptestw", exception=None, final={},
                    initial={"tc040": 0x8000},
                    present=frozenset({"mmusr040", "tc040"}))
        self.assertEqual(undefined_for(c), set())

    def test_a_68030_is_not_marked(self):
        c = Context(mnemonic="ptestr", exception=None, final={}, initial={},
                    present=frozenset({"mmusr030", "tc030"}))
        self.assertEqual(undefined_for(c), set())


class TestStackedFlags(unittest.TestCase):
    """An undefined flag that an exception stacked is undefined in the frame."""

    def _ctx(self, present, exception=6, **final):
        f = {"isp": 0x7FF4, "msp": 0x6000, "sr.m": 0}
        f.update(final)
        return Context(mnemonic="chk", exception=exception, final=f,
                       initial={}, present=frozenset(present))

    def test_the_ccr_byte_of_the_frame_is_marked(self):
        # A 68030's format $2 frame: SR at the top, CCR its low byte.
        marked = undefined_for(self._ctx({"vbr", "msp", "isp"}))
        self.assertIn("mem:0x00007FF5+1", marked)
        self.assertNotIn("mem:0x00007FF4+1", marked)

    def test_the_master_stack_when_m_is_set(self):
        marked = undefined_for(self._ctx({"vbr", "msp", "isp"}, **{"sr.m": 1}))
        self.assertIn("mem:0x00006001+1", marked)

    def test_a_68000_group_0_frame_keeps_the_sr_at_plus_8(self):
        marked = undefined_for(self._ctx({"isp"}, exception=3))
        self.assertIn("mem:0x00007FFD+1", marked)

    def test_a_68000_group_1_frame_has_the_sr_on_top(self):
        marked = undefined_for(self._ctx({"isp"}, exception=6))
        self.assertIn("mem:0x00007FF5+1", marked)

    def test_no_exception_no_frame(self):
        c = Context(mnemonic="chk", exception=None, final={"isp": 0x8000},
                    initial={}, present=frozenset({"isp"}))
        self.assertFalse(any(e.startswith("mem:") for e in undefined_for(c)))

    def test_an_unknown_machine_marks_nothing(self):
        # Without a presence set the frame layout cannot be known.
        self.assertFalse(any(e.startswith("mem:")
                             for e in undefined_for(ctx("chk", exception=6))))


class TestChk(unittest.TestCase):
    def test_on_a_trap_n_is_defined(self):
        marked = undefined_for(ctx("chk", exception=6))
        self.assertNotIn("sr.n", marked)
        self.assertEqual(marked, {"sr.z", "sr.v", "sr.c"})

    def test_with_no_trap_all_four_are_undefined(self):
        self.assertEqual(undefined_for(ctx("chk")),
                         {"sr.n", "sr.z", "sr.v", "sr.c"})

    def test_chk2_differs_from_chk(self):
        # CHK2's N is undefined even on a trap, where CHK's is not.
        self.assertEqual(undefined_for(ctx("chk2", exception=6)),
                         {"sr.n", "sr.v"})


class TestMapShape(unittest.TestCase):
    def test_every_entry_cites_a_manual_page(self):
        for e in ENTRIES:
            self.assertTrue(e.citation.strip(), e.mnemonic)
            self.assertTrue(e.why.strip(), e.mnemonic)

    def test_unknown_mnemonics_mark_nothing(self):
        self.assertEqual(undefined_for(ctx("add")), set())
        self.assertEqual(undefined_for(ctx("nop")), set())

    def test_entries_only_name_real_elements(self):
        from generator.core.state import ELEMENTS
        for e in ENTRIES:
            for name in e.elements:
                self.assertIn(name, ELEMENTS)


if __name__ == "__main__":
    unittest.main()
