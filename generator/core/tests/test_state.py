"""The state vocabulary: the contract every other component reads."""

import unittest

from generator.core import state


class TestVocabulary(unittest.TestCase):
    def test_a7_is_not_an_element(self):
        # It is not storage of its own: the A7 encoding names whichever of
        # USP/ISP/MSP the S and M bits select.  Naming both would give a
        # vector two ways to state one fact.
        self.assertNotIn("a7", state.ELEMENTS)
        for name in ("usp", "isp", "msp"):
            self.assertIn(name, state.ELEMENTS)

    def test_order_puts_sr_before_the_stack_pointers(self):
        # Writing SR can change which stack pointer A7 aliases, so the
        # harness has to apply sr.* first.  The canonical order is what
        # makes that automatic.
        order = state.ELEMENT_ORDER
        self.assertLess(order.index("sr.s"), order.index("usp"))
        self.assertLess(order.index("sr.m"), order.index("isp"))
        self.assertLess(order.index("sr.m"), order.index("msp"))

    def test_pc_is_first(self):
        self.assertEqual(state.ELEMENT_ORDER[0], "pc")

    def test_widths(self):
        self.assertEqual(state.width_of("d0"), 32)
        self.assertEqual(state.width_of("fp3"), 80)
        self.assertEqual(state.width_of("sr.i"), 3)
        self.assertEqual(state.width_of("sr.c"), 1)
        self.assertEqual(state.width_of("mmusr030"), 16)
        self.assertEqual(state.width_of("mem:0x00002000+4"), 32)

    def test_unknown_element_raises(self):
        with self.assertRaises(KeyError):
            state.width_of("a7")


class TestEnvelope(unittest.TestCase):
    def test_system_byte_is_never_randomizable(self):
        for field in state.SR_SYSTEM_FIELDS:
            self.assertFalse(state.is_randomizable(f"sr.{field}"),
                             f"sr.{field} must never be randomized")

    def test_condition_codes_are_randomizable(self):
        for field in state.SR_CCR_FIELDS:
            self.assertTrue(state.is_randomizable(f"sr.{field}"))

    def test_mmu_and_vbr_are_pinned(self):
        # TC[E]=1 turns translation on; VBR relocates the vector table.
        for name in ("tc030", "tc040", "vbr", "cacr", "urp", "srp"):
            self.assertFalse(state.is_randomizable(name))
            self.assertIn(name, state.MANDATED_DEFAULTS)

    def test_outputs_are_not_inputs(self):
        for name in state.OUTPUT_ONLY:
            self.assertFalse(state.is_randomizable(name))


class TestEncoding(unittest.TestCase):
    def test_zero_padding_to_full_width(self):
        self.assertEqual(state.format_value("d0", 0xC), "0x0000000C")
        self.assertEqual(state.format_value("sr.c", 1), "0x1")
        self.assertEqual(state.format_value("sr.i", 7), "0x7")
        self.assertEqual(state.format_value("fp0", 1), "0x" + "0" * 19 + "1")

    def test_values_are_masked_to_the_element(self):
        self.assertEqual(state.format_value("sr.c", 0xFF), "0x1")

    def test_readers_tolerate_underscores(self):
        self.assertEqual(state.parse_value("0x0000_000C"), 12)


class TestSR(unittest.TestCase):
    def test_pack_and_unpack_round_trip(self):
        regs = {"sr.t": 0b10, "sr.s": 1, "sr.m": 0, "sr.i": 7,
                "sr.x": 1, "sr.n": 0, "sr.z": 1, "sr.v": 0, "sr.c": 1}
        word = state.sr_word(regs)
        self.assertEqual(word, 0xA715)
        self.assertEqual(state.sr_unpack(word), regs)

    def test_supervisor_bit_position(self):
        self.assertEqual(state.sr_word({"sr.s": 1}), 1 << 13)


class TestFillStream(unittest.TestCase):
    def test_deterministic(self):
        self.assertEqual(state.fill_bytes(32, 7), state.fill_bytes(32, 7))

    def test_different_seeds_differ(self):
        self.assertNotEqual(state.fill_bytes(32, 7), state.fill_bytes(32, 8))

    def test_matches_the_c_implementation(self):
        # The harness computed this for FILL 0x0 0x10000 0x1234; the two
        # implementations must agree bit for bit or the generator does not
        # know what is in the window it told the harness to fill.
        self.assertEqual(state.fill_bytes(0x2004, 0x1234)[0x2000:0x2004].hex().upper(),
                         "0237B333")

    def test_prefix_is_stable_across_lengths(self):
        self.assertEqual(state.fill_bytes(64, 3), state.fill_bytes(1024, 3)[:64])


class TestStateObject(unittest.TestCase):
    def test_unset_bytes_come_from_the_fill(self):
        s = state.State()
        s.fill(99)
        self.assertEqual(s.byte(0x2000), state.fill_bytes(0x2001, 99)[0x2000])

    def test_explicit_bytes_win(self):
        s = state.State()
        s.fill(99)
        s.write_bytes(0x2000, b"\xAA")
        self.assertEqual(s.byte(0x2000), 0xAA)

    def test_window_confinement(self):
        self.assertTrue(state.in_window(state.CODE_BASE, 2))
        self.assertFalse(state.in_window(state.WINDOW_BASE + state.WINDOW_SIZE, 1))
        self.assertFalse(state.in_window(state.WINDOW_BASE + state.WINDOW_SIZE - 1, 2))

    def test_generator_layout_is_inside_the_window(self):
        for addr in (state.VECTOR_TABLE, state.CODE_BASE, state.DATA_BASE,
                     state.DATA_END, state.STACK_TOP):
            self.assertTrue(state.in_window(addr), f"0x{addr:X}")


if __name__ == "__main__":
    unittest.main()
