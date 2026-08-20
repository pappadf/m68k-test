"""The encoding catalogue and the file-naming rules."""

import unittest

from generator.encodings import extract, table


class TestBaseMnemonic(unittest.TestCase):
    def test_size_suffix_is_a_field_and_is_stripped(self):
        # add.b, add.w and add.l are one instruction and share a file
        # (spec/FORMAT.md §1.1).
        for text in ("add.b d0,d1", "add.w d0,d1", "add.l d0,d1"):
            self.assertEqual(extract.base_mnemonic(text), "add")

    def test_condition_is_not_a_suffix(self):
        # The model renders each condition as its own mnemonic, and a
        # consumer looking for the BEQ tests expects a file named for it.
        self.assertEqual(extract.base_mnemonic("beq.s 0x1000"), "beq")
        self.assertEqual(extract.base_mnemonic("bne.w 0x1000"), "bne")

    def test_no_operands(self):
        self.assertEqual(extract.base_mnemonic("nop"), "nop")

    def test_empty(self):
        self.assertEqual(extract.base_mnemonic(""), "")


class TestEscape(unittest.TestCase):
    def test_ordinary_mnemonics_are_unchanged(self):
        for name in ("add", "moveq", "dbf", "fmove", "bfextu", "cas2"):
            self.assertEqual(table.escape(name), name)

    def test_punctuation_is_escaped(self):
        self.assertEqual(table.escape("a.b"), "a_dotb")
        self.assertEqual(table.escape("fgen[0x05]"), "fgen_x5b0x05_x5d")

    def test_escaped_names_are_filename_safe(self):
        for name in ("fgen[0x05]", "a.b", "x/y"):
            escaped = table.escape(name)
            self.assertNotIn("/", escaped)
            self.assertNotIn("[", escaped)
            self.assertNotIn(".", escaped)


class TestSyntheticNames(unittest.TestCase):
    def test_bracketed_renders_are_not_instructions(self):
        # `fgen[0x05]` is how the model names a coprocessor opmode the
        # manuals leave unspecified.  It can never be normative.
        self.assertTrue(table.SYNTHETIC_RE.search("fgen[0x05]"))
        self.assertFalse(table.SYNTHETIC_RE.search("fadd"))


class TestCatalogue(unittest.TestCase):
    """The checked-in catalogue is a cache, but it must still be sane."""

    def test_68000_has_the_expected_shape(self):
        names = table.mnemonics("68000", "none")
        self.assertGreater(len(names), 100)
        for expected in ("add", "moveq", "trap", "divu", "bra", "movem"):
            self.assertIn(expected, names)

    def test_later_members_are_supersets_in_the_places_that_matter(self):
        early = set(table.mnemonics("68000", "none"))
        late = set(table.mnemonics("68020", "68881"))
        self.assertTrue(early <= late,
                        f"missing on the 68020: {sorted(early - late)}")

    def test_the_fpu_appears_only_with_a_coprocessor(self):
        self.assertNotIn("fadd", table.mnemonics("68000", "none"))
        self.assertIn("fadd", table.mnemonics("68020", "68881"))

    def test_synthetic_names_are_filtered_from_the_normative_set(self):
        names = table.mnemonics("68020", "68881")
        self.assertFalse([n for n in names if table.SYNTHETIC_RE.search(n)])

    def test_seeds_are_whole_words(self):
        for seed in table.seeds("68000", "none", "add"):
            self.assertGreaterEqual(len(seed), 2)
            self.assertEqual(len(seed) % 2, 0)
            self.assertLessEqual(len(seed), 22)

    def test_unknown_mnemonic_raises(self):
        with self.assertRaises(KeyError):
            table.seeds("68000", "none", "fadd")


class TestMutate(unittest.TestCase):
    def test_mutation_changes_something_and_keeps_the_length(self):
        import random
        rng = random.Random(0)
        code = bytes.fromhex("D000")
        changed = 0
        for _ in range(20):
            out = table.mutate(rng, code)
            self.assertEqual(len(out), len(code))
            changed += out != code
        self.assertGreater(changed, 15)


if __name__ == "__main__":
    unittest.main()
