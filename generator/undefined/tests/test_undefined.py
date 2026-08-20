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
