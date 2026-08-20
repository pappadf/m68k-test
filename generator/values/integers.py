"""Boundary values for integer operands.

Branch coverage is blind to data corners: one `add.l` covers the same
branches whatever its operands, and yet the operand that breaks an
emulator is almost always a specific one — the carry across bit 31, the
sign boundary, the value that makes a shift count zero.  These lists say,
per group, which bug class each corner exists to catch.

Sizes matter on the m68k in a way they do not on a 32-bit-only machine:
byte, word and long forms of the same instruction share an encoding and
differ only in a size field, and an emulator that computes the flags from
the full 32-bit result rather than the operand's size fails only on the
narrow forms.  Every group therefore carries its corners at all three
widths.
"""

from __future__ import annotations

#: The extremes of each size, and the values one step away from them.
#: Catch: an operation implemented at the wrong width, and off-by-one at
#: the representable limits.
EXTREMES = (
    0x00000000, 0x00000001, 0xFFFFFFFF, 0xFFFFFFFE,
    0x0000007F, 0x00000080, 0x000000FF,
    0x00007FFF, 0x00008000, 0x0000FFFF,
    0x7FFFFFFF, 0x80000000,
)

#: Values straddling the sign bit of each size.  Catch: a comparison or a
#: condition code computed unsigned where the architecture says signed —
#: the single most common m68k condition-code bug, because the family has
#: both signed and unsigned conditions on the same flags.
SIGN_BOUNDARY = (
    0x0000007E, 0x00000081,
    0x00007FFE, 0x00008001,
    0x7FFFFFFE, 0x80000001,
    0xFFFFFF80, 0x00000100, 0x00010000,
)

#: Byte lanes that differ from each other, so that a wrong-endian or
#: wrong-lane store is visible in the result rather than symmetric.
BYTE_PATTERNS = (
    0x01020304, 0xDEADBEEF, 0xA5A5A5A5, 0x5A5A5A5A,
    0x000000AA, 0x0000AA00, 0x00AA0000, 0xAA000000,
    0xFF00FF00, 0x00FF00FF,
)

#: One bit set, and one bit clear, at each byte boundary and at the two
#: shift-count limits.  Catch: shifts and bit operations that mask their
#: count wrongly, and BTST/BSET/BCLR on the wrong bit number.
WALKING_ONES = (
    0x00000008, 0x00000010, 0x00008000, 0x00800000, 0x40000000,
    0xFFFFFFF7, 0xFFFF7FFF, 0xFF7FFFFF, 0xBFFFFFFF,
)

#: Shift and rotate counts.  The m68k takes a count modulo 64 from a data
#: register and 1-8 from an immediate, and a count of zero has its own
#: rule (C cleared, X untouched) that a naive implementation gets wrong.
SHIFT_COUNTS = (0, 1, 7, 8, 15, 16, 31, 32, 33, 63, 64, 65, 255)

#: Operands for the BCD instructions: valid packed BCD, and the invalid
#: digit patterns the manuals do not define but silicon still answers.
BCD_OPERANDS = (
    0x00, 0x01, 0x09, 0x10, 0x19, 0x50, 0x90, 0x99,
    0x0A, 0xA0, 0xFF, 0x9A,
)

#: Divisors, including the two that trap or overflow.
DIVISORS = (0, 1, 2, 0xFFFF, 0x7FFF, 0x8000, 0xFFFFFFFF, 0x00010000)


def all_corners() -> list[int]:
    return sorted({v for g in (EXTREMES, SIGN_BOUNDARY, BYTE_PATTERNS,
                               WALKING_ONES) for v in g})
