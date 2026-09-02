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
`REVIEW.md` records which of the model's tags are covered here and which
are not yet.

An entry is a predicate, not a constant, because whether a result is
undefined usually depends on the operands: an overflowing DIVU leaves N
and Z undefined, a non-overflowing one does not.  Some entries also have
to *name* their elements from the step — the byte a memory-form ABCD
wrote, the register a BCD instruction happened to target — which is what
`also` is for.

One rule lives outside the table because it applies to every entry: an
undefined condition code that an exception then stacks is undefined in
the frame too (`stacked_ccr_byte`).
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Callable, Iterable

#: The condition-code elements, by flat name.
N, Z, V, C, X = "sr.n", "sr.z", "sr.v", "sr.c", "sr.x"
CCR = frozenset({X, N, Z, V, C})

DATA_REGS = frozenset(f"d{i}" for i in range(8))


@dataclass(frozen=True)
class Entry:
    """One rule: for mnemonic `mnemonic`, these elements are undefined."""

    mnemonic: str
    elements: tuple[str, ...]
    citation: str
    why: str
    #: Applies only when this returns True of the step's outcome.
    when: Callable[["Context"], bool] = lambda ctx: True
    #: Elements that can only be named once the step is known — a result
    #: byte in memory, whichever register the instruction wrote.  Marked
    #: in addition to `elements`.
    also: Callable[["Context"], Iterable[str]] = lambda ctx: ()


@dataclass(frozen=True)
class Context:
    """What a predicate may look at: the step, not the instruction's guts."""

    mnemonic: str
    exception: int | None
    final: dict          # flat element name -> value after the step
    initial: dict        # flat element name -> value before the step
    #: The register read-set and write-set the analysis derived.  Empty
    #: when the caller has none, in which case entries that need them
    #: mark nothing rather than guess.
    reads: frozenset = frozenset()
    writes: frozenset = frozenset()
    #: The bytes the instruction read, by address, and the (addr, width)
    #: runs it wrote.
    mem_reads: dict = field(default_factory=dict)
    mem_writes: tuple = ()
    #: The elements the family member has, as the harness reports them.
    #: Empty when unknown.
    present: frozenset = frozenset()


def _v_set(ctx: Context) -> bool:
    return bool(ctx.final.get(V, ctx.initial.get(V, 0)))


def _overflowed(ctx: Context) -> bool:
    # V is only the overflow flag when the instruction completed.  On a
    # zero divide the model traps before touching the CCR, so `final` V
    # is just the input V, and reading it as "overflowed" made the
    # marking depend on a randomized input flag.
    return ctx.exception is None and _v_set(ctx)


def _zero_divide(ctx: Context) -> bool:
    return ctx.exception == 5


def _bcd_operands(ctx: Context) -> list[int]:
    """The operand bytes a BCD instruction consumed.

    The low byte of every data register it read, and every byte it read
    from memory: the register form reads Dy and Dx, the memory form the
    two bytes at -(Ay) and -(Ax), and NBCD its one destination.
    """
    regs = [ctx.initial.get(r, 0) & 0xFF for r in sorted(ctx.reads & DATA_REGS)]
    return regs + list(ctx.mem_reads.values())


def _bcd_invalid(ctx: Context) -> bool:
    return any((b & 0xF) > 9 or (b >> 4) > 9 for b in _bcd_operands(ctx))


def _bcd_result(ctx: Context) -> set[str]:
    """Where a BCD instruction put its result: the register or the byte."""
    out = {r for r in ctx.writes if r in DATA_REGS}
    out |= {f"mem:0x{addr:08X}+{width}" for addr, width in ctx.mem_writes}
    return out


def _translation_disabled_040(ctx: Context) -> bool:
    # TC[E] is bit 15 of the 68040's 16-bit TC.  The element is absent
    # from `initial` when the generator left it at its mandated default
    # of zero, which is translation off.
    return ("mmusr040" in ctx.present
            and not (ctx.initial.get("tc040", 0) & 0x8000))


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
    # An operand digit above 9 is outside the instruction's definition:
    # the pages define ABCD, SBCD and NBCD over "packed binary-coded
    # decimal numbers" and over nothing else, and give no result, carry
    # or flag for anything else.  The model runs its ordinary correction
    # on such a digit (m68k-sail CHOICE_bcd_invalid_digits_corrected),
    # which is one extension of the rule among several.
    Entry("abcd", (X, Z, C), "PRM 4-3",
          "the operands are defined only for BCD digits; a digit above 9 "
          "has no specified result, carry or flags",
          when=_bcd_invalid, also=_bcd_result),
    Entry("sbcd", (X, Z, C), "PRM 4-179", "as ABCD",
          when=_bcd_invalid, also=_bcd_result),
    Entry("nbcd", (X, Z, C), "PRM 4-141", "as ABCD",
          when=_bcd_invalid, also=_bcd_result),
    Entry("pack", (), "PRM 4-149", "PACK sets no condition codes at all"),
    Entry("unpk", (), "PRM 4-193", "UNPK sets no condition codes at all"),

    # --- divide --------------------------------------------------------
    # On overflow V is set, C cleared and the destination unchanged --
    # all three defined -- but N and Z are undefined.  Real 68000s are
    # reported to leave N reflecting an internal partial result, which no
    # model of this kind has a notion of.
    Entry("divu", (N, Z), "PRM 4-97",
          "N and Z are undefined when the quotient overflows",
          when=_overflowed),
    Entry("divs", (N, Z), "PRM 4-93",
          "N and Z are undefined when the quotient overflows",
          when=_overflowed),
    Entry("divul", (N, Z), "PRM 4-97", "as DIVU", when=_overflowed),
    Entry("divsl", (N, Z), "PRM 4-93", "as DIVS", when=_overflowed),
    # On a zero divisor the same pages make N, Z and V "undefined if
    # divide by zero occurs".  C is "always cleared", and the model leaves
    # it alone on the way to the trap; whether the CCR is written at all
    # before the trap is the model's open question, not this map's.
    Entry("divu", (N, Z, V), "PRM 4-97",
          "N, Z and V are undefined on a divide by zero",
          when=_zero_divide),
    Entry("divs", (N, Z, V), "PRM 4-93",
          "N, Z and V are undefined on a divide by zero",
          when=_zero_divide),
    Entry("divul", (N, Z, V), "PRM 4-97", "as DIVU", when=_zero_divide),
    Entry("divsl", (N, Z, V), "PRM 4-93", "as DIVS", when=_zero_divide),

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

    # --- the 68040 MMU with translation off ----------------------------
    # "PTEST results are undefined if the MMU is disabled and no table
    # search occurs."  The core family runs with TC[E] = 0 throughout, so
    # every PTEST vector there reports an MMUSR the manual disowns; the
    # model searches anyway (m68k-sail
    # CHOICE_040_ptest_searches_with_translation_disabled).
    Entry("ptestr", ("mmusr040",), "UM040 3.1.2",
          "PTEST results are undefined when translation is disabled",
          when=_translation_disabled_040),
    Entry("ptestw", ("mmusr040",), "UM040 3.1.2",
          "PTEST results are undefined when translation is disabled",
          when=_translation_disabled_040),
)


def stacked_ccr_byte(ctx: Context, marked: set[str]) -> str | None:
    """The frame byte an undefined condition code was stacked into.

    An exception frame carries the SR at the point the exception is
    taken, not the SR the instruction started with — "the processor makes
    an internal copy of the status register" after the instruction has
    set its flags [UM030 8.1, UM040 8.1].  A CHK that traps has already
    left Z, V and C wherever its placeholder puts them, and the frame
    then carries the placeholder as bytes.  A vector that marked the
    flags undefined and asserted the frame would fail every emulator that
    chose another legal value, in memory rather than in the register.

    The SR word is at the top of every frame the family builds except the
    68000's group-0 one, where it sits behind the access information at
    +8 [UM000 Figure 6-7].  Only the CCR byte — the SR's low byte — is
    marked; the system byte the frame carries stays checkable.
    """
    if ctx.exception is None or not (marked & CCR) or not ctx.present:
        return None
    on_master = ctx.final.get("sr.m", 0) and "msp" in ctx.present
    sp = ctx.final.get("msp" if on_master else "isp")
    if sp is None:
        return None
    is_68000 = "vbr" not in ctx.present
    offset = 8 if is_68000 and ctx.exception in (2, 3) else 0
    return f"mem:0x{(sp + offset + 1) & 0xFFFFFFFF:08X}+1"


def undefined_for(ctx: Context) -> set[str]:
    """The elements this step leaves architecturally undefined."""
    out: set[str] = set()
    for entry in ENTRIES:
        if entry.mnemonic == ctx.mnemonic and entry.when(ctx):
            out.update(entry.elements)
            out.update(entry.also(ctx))
    frame = stacked_ccr_byte(ctx, out)
    if frame:
        out.add(frame)
    return out


def covered_mnemonics() -> set[str]:
    return {e.mnemonic for e in ENTRIES}
