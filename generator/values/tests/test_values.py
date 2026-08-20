"""The boundary-value libraries."""

import unittest

from generator.values import addresses, bins, fp, integers
from generator.core import state


class TestIntegers(unittest.TestCase):
    def test_corners_fit_in_32_bits(self):
        for v in integers.all_corners():
            self.assertTrue(0 <= v <= 0xFFFFFFFF, hex(v))

    def test_each_size_has_its_own_boundary(self):
        # An emulator that computes flags from the full 32-bit result
        # rather than the operand's size fails only on the narrow forms,
        # so every width needs its own sign boundary.
        for boundary in (0x7F, 0x80, 0x7FFF, 0x8000, 0x7FFFFFFF, 0x80000000):
            self.assertIn(boundary, integers.EXTREMES)

    def test_shift_counts_cover_the_special_cases(self):
        # Zero has its own rule (C cleared, X untouched); 64 is the
        # modulo boundary for a register count.
        for n in (0, 1, 8, 32, 64):
            self.assertIn(n, integers.SHIFT_COUNTS)

    def test_divisors_include_zero(self):
        self.assertIn(0, integers.DIVISORS)


class TestAddresses(unittest.TestCase):
    def test_register_pool_is_in_the_data_area(self):
        for a in addresses.register_pool():
            self.assertTrue(state.DATA_BASE <= a < state.DATA_END, hex(a))
            self.assertEqual(a % 4, 0)

    def test_alignment_corners_include_an_odd_address(self):
        # An odd word access is an address error on a 68000/010 and legal
        # on an 020+; it is the sharpest family split there is.
        corners = addresses.alignment_corners()
        self.assertTrue(any(a % 2 for a in corners))

    def test_window_corners_are_in_the_window(self):
        for a in addresses.window_corners():
            self.assertTrue(state.in_window(a, 4), hex(a))


class TestFloatingPoint(unittest.TestCase):
    def test_images_are_80_bits(self):
        for v in fp.POOL:
            self.assertTrue(0 <= v < (1 << 80), hex(v))

    def test_one_is_one(self):
        # sign 0, exponent 0x3FFF, explicit integer bit set.
        self.assertEqual(fp.ONE, (0x3FFF << 64) | (1 << 63))

    def test_pool_has_the_encodings_no_ieee_format_has(self):
        # These are the whole reason the pool is extended-format images
        # rather than doubles.
        for v in (fp.UNNORMAL, fp.PSEUDO_DENORMAL, fp.PSEUDO_NAN):
            self.assertIn(v, fp.POOL)

    def test_unnormal_has_a_clear_integer_bit(self):
        self.assertEqual((fp.UNNORMAL >> 63) & 1, 0)
        self.assertNotEqual((fp.UNNORMAL >> 64) & 0x7FFF, 0)

    def test_pseudo_denormal_has_a_set_integer_bit_and_zero_exponent(self):
        self.assertEqual((fp.PSEUDO_DENORMAL >> 63) & 1, 1)
        self.assertEqual((fp.PSEUDO_DENORMAL >> 64) & 0x7FFF, 0)

    def test_all_rounding_modes_are_offered(self):
        self.assertEqual(len(fp.ROUNDING_MODES), 4)
        self.assertEqual(len(set(fp.fpcr_values())), 12)


class TestBins(unittest.TestCase):
    def test_every_bin_says_why_it_exists(self):
        for b in bins.ALL_BINS:
            self.assertTrue(b.why.strip(), b.name)

    def test_names_are_unique(self):
        names = [b.name for b in bins.ALL_BINS]
        self.assertEqual(len(names), len(set(names)))

    def test_the_x_versus_c_bin_exists(self):
        # The one place the family's two carry flags disagree; an
        # emulator that aliases them passes everything else.
        self.assertIn("x-differs-from-c", [b.name for b in bins.ALL_BINS])


if __name__ == "__main__":
    unittest.main()
