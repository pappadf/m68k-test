"""Operands for the 68881/68882/68040 floating-point unit.

The FPU's data registers hold the **80-bit extended** format, not an IEEE
double: a sign, a 15-bit exponent, an *explicit* integer bit, and a
63-bit fraction [FPU Table 3-3].  That explicit bit is the whole reason
this file exists rather than a list of doubles.  It makes representable
several classes of value that no IEEE format has, and every one of them
is a place an emulator that stores extended values as doubles gets a
different answer:

  - **unnormalized** numbers: integer bit clear with a non-minimum
    exponent, which the manual requires the FPU to accept and normalize;
  - **pseudo-denormals**: integer bit set with a zero exponent;
  - **pseudo-infinities and pseudo-NaNs**: the 68881's reserved
    encodings, which the 68040 treats as NaNs.

The finite values are chosen the way a TestFloat case sequence is: the
extremes of the format, the powers of two around the rounding boundaries,
and the pairs whose exact sum or product needs a rounding decision.
"""

from __future__ import annotations

#: (sign_exp, mantissa) -> the 80-bit image, high 16 bits then 64.
def ext(sign: int, exponent: int, mantissa: int) -> int:
    """Assemble an extended-precision image [FPU 3.2]."""
    return (((sign & 1) << 79) | ((exponent & 0x7FFF) << 64)
            | (mantissa & ((1 << 64) - 1)))


BIAS = 0x3FFF

# --- the classes -------------------------------------------------------------

ZERO = ext(0, 0, 0)
NEG_ZERO = ext(1, 0, 0)
ONE = ext(0, BIAS, 1 << 63)
NEG_ONE = ext(1, BIAS, 1 << 63)
TWO = ext(0, BIAS + 1, 1 << 63)
HALF = ext(0, BIAS - 1, 1 << 63)

INF = ext(0, 0x7FFF, 0)
NEG_INF = ext(1, 0x7FFF, 0)
#: A quiet NaN has the fraction's top bit set; a signalling one does not.
QNAN = ext(0, 0x7FFF, (1 << 63) | (1 << 62))
SNAN = ext(0, 0x7FFF, (1 << 63) | 1)

#: Largest and smallest finite normals, and the denormal boundary.
MAX_NORMAL = ext(0, 0x7FFE, (1 << 64) - 1)
MIN_NORMAL = ext(0, 0x0001, 1 << 63)
MAX_DENORMAL = ext(0, 0x0000, (1 << 63) - 1)
MIN_DENORMAL = ext(0, 0x0000, 1)

#: Integer bit clear with a live exponent: unnormalized, which only the
#: extended format can be.  The FPU normalizes on use [FPU 3.2.2].
UNNORMAL = ext(0, BIAS + 3, 1 << 60)
UNNORMAL_TINY = ext(0, 0x0002, 1)

#: Integer bit set with a zero exponent.
PSEUDO_DENORMAL = ext(0, 0x0000, 1 << 63)

#: The 68881's reserved encodings: exponent all ones with the integer bit
#: clear.  A 68040 reads them as NaNs; a 68881 does not, which is a
#: family difference worth a vector of its own.
PSEUDO_INF = ext(0, 0x7FFF, 0) ^ 0  # explicit: integer bit already clear
PSEUDO_NAN = ext(0, 0x7FFF, 1 << 40)

#: Values that force a rounding decision: a mantissa exactly on the
#: halfway point, and one just either side of it, so that
#: round-to-nearest-even and the three directed modes disagree.
TIE_EVEN = ext(0, BIAS, (1 << 63) | 1)
TIE_ODD = ext(0, BIAS, (1 << 63) | 3)

INTEGRAL = tuple(ext(0, BIAS + n, 1 << 63) for n in range(0, 8))

#: The operand pool, in the order the generator draws from it: the
#: ordinary values first, so that a small vector count still produces
#: arithmetic anyone can check by hand, and the exotic encodings after.
POOL = (
    ZERO, ONE, TWO, HALF, NEG_ONE, NEG_ZERO,
    *INTEGRAL,
    MAX_NORMAL, MIN_NORMAL, MAX_DENORMAL, MIN_DENORMAL,
    TIE_EVEN, TIE_ODD,
    INF, NEG_INF, QNAN, SNAN,
    UNNORMAL, UNNORMAL_TINY, PSEUDO_DENORMAL, PSEUDO_NAN,
)

#: FPCR rounding modes and precisions [FPU 3.5]: the field is bits 7..4,
#: precision in 7..6 (extended, single, double) and rounding in 5..4
#: (nearest, zero, minus, plus).  Listed because rounding mode changes
#: the *result*, not merely a status bit, so a vector that does not pin
#: it is asserting less than it looks like it is.
ROUNDING_MODES = (0x00, 0x10, 0x20, 0x30)
PRECISIONS = (0x00, 0x40, 0x80)


def fpcr_values() -> list[int]:
    return sorted({p | r for p in PRECISIONS for r in ROUNDING_MODES})
