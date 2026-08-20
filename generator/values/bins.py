"""Functional coverage bins: what a tier is trying to *reach*.

Branch coverage over the model says which lines ran.  It says nothing
about whether the interesting *combinations* ran — a carry out of the
high bit, an access that straddles a word boundary, a shift by exactly
the operand width.  These bins name those combinations so that a tier can
report which it hit and which it did not, and so that `UNCOVERED.md` is
a work-list rather than a guess.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class Bin:
    name: str
    why: str


RESULT_BINS = (
    Bin("result-zero", "the Z condition, and the many instructions that "
                       "compute it from the wrong width"),
    Bin("result-negative", "the N condition at each operand size"),
    Bin("carry-out", "C and X, which the m68k sets from different rules "
                     "on different instructions"),
    Bin("overflow", "V from a signed overflow, as against a carry"),
    Bin("x-differs-from-c", "the one place the family's two carry flags "
                            "disagree; an emulator that aliases them "
                            "passes everything else"),
)

ADDRESS_BINS = (
    Bin("odd-word-access", "an address error on a 68000/010 and legal on "
                           "an 020+ — the sharpest family split there is"),
    Bin("crosses-longword", "a long access at an even-but-not-long address"),
    Bin("predecrement-a7", "the byte-size predecrement of A7, which "
                           "decrements by two, not one [PRM 2.2.3]"),
    Bin("data-area-edge", "an access at the first or last usable address"),
)

EXCEPTION_BINS = (
    Bin("trap-taken", "a vector taken as an ordinary outcome"),
    Bin("privilege-violation", "an instruction that traps only in user mode"),
    Bin("illegal-instruction", "the decoder's own trap"),
    Bin("address-error", "the group-0 frame, which is the largest and "
                         "most model-specific frame in the family"),
    Bin("zero-divide", "the only arithmetic trap"),
)

FP_BINS = (
    Bin("fp-rounding-mode", "each of the four rounding modes on a result "
                            "that is not exact"),
    Bin("fp-unnormalized", "an operand only the extended format can hold"),
    Bin("fp-exception-enabled", "an FPCR enable that turns a status bit "
                                "into a trap"),
)

ALL_BINS = RESULT_BINS + ADDRESS_BINS + EXCEPTION_BINS + FP_BINS
