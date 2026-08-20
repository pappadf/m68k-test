"""Which outputs the architecture leaves undefined, per instruction.

Output category 3 (spec/RUNNING.md §5): a location the instruction *does*
write, but whose value the architecture does not define.  A runner must
neither check it nor assume it unchanged.  Getting this list wrong in
either direction is a real cost — marking too much weakens the vector,
marking too little makes a *correct* emulator fail — so every entry here
cites the manual page it comes from, and the list is deliberately short
rather than speculative.

The entries are not invented here.  m68k-sail already had to decide what
to compute in each of these places, and it wrote down every such decision
as a `choices.sail` entry tagged `TODO(hw)` — "the manual says undefined
and means it; here is the placeholder, and only hardware settles it".
That tag is the model's own admission that a value is a choice rather
than a requirement, so it is exactly the right source for this map, and
`REVIEW.md` records which of the model's 20 tags are covered here and
which are not yet.

An entry is a predicate, not a constant, because whether a result is
undefined usually depends on the operands: an overflowing DIVU leaves N
and Z undefined, a non-overflowing one does not.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Callable

#: The condition-code elements, by flat name.
N, Z, V, C, X = "sr.n", "sr.z", "sr.v", "sr.c", "sr.x"


@dataclass(frozen=True)
class Entry:
    """One rule: for mnemonic `mnemonic`, these elements are undefined."""

    mnemonic: str
    elements: tuple[str, ...]
    citation: str
    why: str
    #: Applies only when this returns True of the step's outcome.
    when: Callable[["Context"], bool] = lambda ctx: True


@dataclass(frozen=True)
class Context:
    """What a predicate may look at: the step, not the instruction's guts."""

    mnemonic: str
    exception: int | None
    final: dict          # flat element name -> value after the step
    initial: dict        # flat element name -> value before the step


def _v_set(ctx: Context) -> bool:
    return bool(ctx.final.get(V, ctx.initial.get(V, 0)))


ENTRIES: tuple[Entry, ...] = (
    # --- BCD -----------------------------------------------------------
    # "N — Undefined.  V — Undefined." on all three, with Z sticky and
    # X/C the decimal carry.  m68k-sail computes emulator-consensus
    # values for N and V and says plainly that consensus is evidence
    # about silicon rather than a specification.
    Entry("abcd", (N, V), "PRM 4-3",
          "the decimal correction's effect on bit 7 is not specified"),
    Entry("sbcd", (N, V), "PRM 4-179",
          "as ABCD, with the correction running the other way"),
    Entry("nbcd", (N, V), "PRM 4-141",
          "as ABCD; NBCD is the one-operand form"),
    Entry("pack", (), "PRM 4-149", "PACK sets no condition codes at all"),
    Entry("unpk", (), "PRM 4-193", "UNPK sets no condition codes at all"),

    # --- divide --------------------------------------------------------
    # On overflow V is set, C cleared and the destination unchanged --
    # all three defined -- but N and Z are undefined.  Real 68000s are
    # reported to leave N reflecting an internal partial result, which no
    # model of this kind has a notion of.
    Entry("divu", (N, Z), "PRM 4-97",
          "N and Z are undefined when the quotient overflows",
          when=_v_set),
    Entry("divs", (N, Z), "PRM 4-93",
          "N and Z are undefined when the quotient overflows",
          when=_v_set),
    Entry("divul", (N, Z), "PRM 4-97", "as DIVU", when=_v_set),
    Entry("divsl", (N, Z), "PRM 4-93", "as DIVS", when=_v_set),

    # --- bounds checks -------------------------------------------------
    # CHK is the awkward one: on a trap N IS defined (set if the operand
    # is negative, cleared if it exceeds the bound) but Z, V and C are
    # not; with no trap all four are undefined.
    Entry("chk", (Z, V, C), "PRM 4-69",
          "Z, V and C are undefined whether or not the check traps",
          when=lambda ctx: ctx.exception is not None),
    Entry("chk", (N, Z, V, C), "PRM 4-69",
          "with no trap the manual defines none of the four",
          when=lambda ctx: ctx.exception is None),
    # CHK2 differs from CHK: its N is undefined even on a trap.
    Entry("chk2", (N, V), "PRM 4-71",
          "N and V are undefined; Z and C the page defines exactly"),
    Entry("cmp2", (N, V), "PRM 4-83", "as CHK2, without the trap"),
)


def undefined_for(ctx: Context) -> set[str]:
    """The elements this step leaves architecturally undefined."""
    out: set[str] = set()
    for entry in ENTRIES:
        if entry.mnemonic == ctx.mnemonic and entry.when(ctx):
            out.update(entry.elements)
    return out


def covered_mnemonics() -> set[str]:
    return {e.mnemonic for e in ENTRIES}
