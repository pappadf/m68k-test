"""Read-set derivation and the sparseness self-check.

This module carries the correctness burden of the whole project.  The
sparseness contract (spec/FORMAT.md §6.1) makes a vector's omissions a
*universally quantified* claim — for all values of unlisted state, the
listed outputs follow — so a missed input dependency does not make a
vector merely imprecise, it makes it fail nondeterministically on a
*correct* emulator, which is the worst possible bug report.

Two mechanisms, per decision D4 (docs/DECISIONS.md):

1. **Memory reads need no probing.**  The harness owns memory and sees
   every byte the model touches (harness/src/mem.c), so the read
   footprint is exact.  Those byte ranges become the vector's
   `initial.mem` directly.

2. **Register reads are derived by differential probing**: perturb
   candidate elements, re-step, and see whether anything observable
   changes.  Recursive group bisection turns a ~36-element scan into
   roughly (reads x log(elements)) steps.

Self-fuzz then verifies the result: randomize *everything* outside the
derived read-set at once — including the whole memory window, by
redrawing the fill seed — N times, and require byte-identical
observables.  A failure means probing missed a dependency; such a vector
is rejected and reported, never silently dropped.

Over-approximation is always safe (a listed input that did not matter
only makes the vector slightly larger); under-approximation is the bug.
Every judgement call here therefore errs toward including.
"""

from __future__ import annotations

import random
from dataclasses import dataclass

from .harness import FootprintOverflow, Harness, StepResult
from .state import (ELEMENTS, RESERVED_BITS, State, is_randomizable,
                    width_of)

# How many perturbations per probe decision.  Six rather than three
# because of a real miss in the sibling project: an instruction that
# copies one flag bit into another is invisible if all three random
# 1-bit draws happen to land on the baseline value, which happens 12% of
# the time.
DEFAULT_PROBE_TRIALS = 10

# Fields at or below this width are swept instead of sampled.  For a
# 1-bit field "random" is a coin flip that can miss the only value that
# matters; a sweep cannot.  Three bits so the interrupt mask and the
# function-code registers are swept whole.
NARROW_FIELD_BITS = 3

# Multiplier cap for the retry when bisection loses a signal it saw at
# the parent level.  Bounded, because a genuinely joint dependency will
# never localize no matter how many trials it is given.
MAX_PROBE_EFFORT = 9

DEFAULT_SELFFUZZ_TRIALS = 24

#: Values a wide element is driven through before random sampling starts.
#:
#: The small integers are the load-bearing part.  A bit-manipulation
#: instruction takes its bit *number* from a register — `bclr d4,(a5)`
#: clears bit `d4 mod 8` of a byte — so whether perturbing that register
#: changes anything depends on whether the bit it selects happens to be
#: set.  With a byte of 0x4C only three of eight bit numbers produce a
#: signal, so six uniform random draws miss the dependency about six
#: percent of the time and eight self-fuzz trials let a quarter of those
#: through.  That is not a hypothetical rate: over a thousand vectors it
#: shipped a `bclr` without listing the register its result depends on.
#:
#: Walking 0-7 makes every bit number reachable, so a bit-select
#: dependency is found rather than sampled for.  The extremes that follow
#: are the ordinary corner values, which uniform sampling also misses.
#:
#: The ladder takes **every other trial**, not every trial, and that
#: split is the second half of the lesson.  A first attempt let it take
#: all of them, and `cmp2.b` — which compares a register against bounds
#: read from memory — then shipped without listing the register: the
#: bounds happened to be 0x41 and 0xB2, every ladder value has a low byte
#: outside that range, and so every probe produced the same answer.  A
#: deterministic ladder covers the cases you thought of; random draws
#: cover the ones you did not.  Neither alone is enough.
VALUE_LADDER = (0, 1, 2, 3, 4, 5, 6, 7, 8, 15, 16, 31)

#: How many memory-derived probe values to keep.  Each is tried against
#: each candidate element in a pass of its own, so this multiplies the
#: cost of that pass directly.
MAX_MEMORY_VALUES = 12
DEFAULT_WRITESET_TRIALS = 4

#: Elements an FP instruction rewrites whichever path it takes, and which
#: therefore may be unioned from a run that reached a different outcome.
#: Kept deliberately short: everything else about a divergent run belongs
#: to a different vector.
RECOMPUTED_ANYWAY = frozenset({"fpsr", "fpiar"})


def observable(result: StepResult, watch: frozenset[str] | set[str]) -> tuple:
    """The part of a step's outcome a vector actually asserts.

    Comparing only this — rather than the whole final state — is what
    makes probing meaningful: unlisted state that was perturbed is
    *expected* to differ, and only the written values, the exception and
    the memory effects are claims.

    The memory **read** footprint is part of the outcome too, not only
    the writes.  A MOVEM's register list decides how many longwords it
    loads and from where; perturbing something that changes the address
    changes which bytes are read even when the register the value lands
    in is already in the watch set.  Comparing writes alone would make
    that invisible, the read-set would come out short, and the vector
    would then fail a correct implementation whenever the runner's
    randomization happened to put a different value in the bytes that
    were really read.
    """
    written = tuple(sorted((n, result.final.regs.get(n, 0)) for n in watch))
    mem_writes = tuple(sorted(
        (a.addr, a.width, result.final.read_bytes(a.addr, a.width))
        for a in result.mem_writes()
    ))
    mem_reads = tuple(sorted((a.addr, a.width) for a in result.mem_reads()))
    return (written, result.exception, result.stopped, result.halted,
            mem_writes, mem_reads)


def values_from_memory(initial: State, mem_reads) -> tuple[int, ...]:
    """Probe values taken from the bytes this instruction actually read.

    A comparison against a *bound* is the case neither a fixed ladder nor
    random draws handle well.  `cmp2.w 0x0(a5),d0` sets C when the
    register is outside a range held in memory, and that range was
    `0x190E`-`0x2275`: seven percent of sixteen-bit values are inside it,
    so twenty-nine perturbations miss the dependency about one time in
    eight hundred, and the register its result depends on goes unlisted.

    No general-purpose value list can contain `0x190E`.  But the
    instruction read it, and the harness reports exactly which bytes:
    interpreting those bytes at each width, **widest and aligned first**,
    and taking each neighbour, puts the bound itself into the probe set.

    The ordering is not cosmetic.  An earlier version sorted the values
    numerically and kept the first two dozen, which threw away every
    longword bound in favour of the byte-sized interpretations that
    happened to be smaller — and `cmp2.l` went on failing for exactly
    that reason.
    """
    values: list[int] = []

    def add(v: int) -> None:
        for cand in (v, (v + 1) & 0xFFFFFFFF, (v - 1) & 0xFFFFFFFF):
            if cand not in values:
                values.append(cand)

    for addr, width in mem_reads:
        data = initial.read_bytes(addr, width)
        for w in (4, 2, 1):
            for off in range(0, len(data) - w + 1, w):
                add(int.from_bytes(data[off:off + w], "big"))
    return tuple(values[:MAX_MEMORY_VALUES])


def values_read_set(harness: Harness, initial: State, opcode: bytes,
                    baseline: StepResult, watch: set[str],
                    values: tuple[int, ...],
                    candidates: list[str]) -> tuple[set[str], int]:
    """Try each memory-derived value on each candidate, one at a time.

    A dedicated pass rather than more rungs on the ladder, because the
    ladder is *cycled* — each element visits a few consecutive rungs
    chosen by a per-name offset — so putting a value in it does not mean
    the value is ever tried.  That is why `cmp2` survived two attempts at
    this: the bound was in the probe set both times and neither probe
    reached it.

    Here every value is tried against every candidate that is not already
    known to be read, with nothing else perturbed, so the answer does not
    depend on a draw.  It is the most expensive pass in the analysis and
    the only one that makes bounds comparisons reliable.
    """
    if not values or not candidates:
        return set(), 0
    watch = frozenset(watch)
    base_obs = observable(baseline, watch)
    reads: set[str] = set()
    steps = 0
    for name in candidates:
        base_value = initial.regs.get(name, 0)
        for value in values:
            if value == base_value:
                continue
            probe = initial.copy()
            probe.regs[name] = value & ((1 << width_of(name)) - 1)
            steps += 1
            try:
                if observable(harness.step(probe, opcode), watch) != base_obs:
                    reads.add(name)
                    break
            except FootprintOverflow:
                reads.add(name)
                break
    return reads, steps


def candidate_elements(exclude: set[str] | None = None,
                       present: set[str] | None = None) -> list[str]:
    """Elements that could plausibly be read and are safe to perturb.

    Excludes `pc` and the SR system byte (every vector states them), the
    mandated-default machine configuration (a random MMU root pointer
    does not test the instruction, it tests the MMU), and the two
    output-only elements.

    `present` is the set of elements the machine under test actually has,
    which the harness reports per step: a 68000 has no VBR, no master
    stack pointer and no floating-point registers.  Filtering by it is
    not tidiness.  An absent element reads back as nothing, so the
    same-value write probe below would force it to all-ones, read zero,
    and conclude the instruction had written it — which is how every
    68000 vector came to claim it wrote all eight FP registers.
    """
    exclude = exclude or set()
    return [n for n in ELEMENTS
            if n not in exclude and is_randomizable(n)
            and (present is None or n in present)]


def _stable_offset(name: str) -> int:
    """A run-independent per-element offset (Python's hash() is salted)."""
    return sum(name.encode()) % 251


def _random_value(rng: random.Random, name: str, trial: int = 0,
                  sweep: bool = False, ladder: bool = True,
                  extra: tuple[int, ...] = ()) -> int:
    """A perturbation value for an element, inside the envelope.

    The envelope keeps the FPU control registers' reserved bits clear
    (spec/RUNNING.md §3.1), and so does every perturbation: a probe that
    set them would be asking the instruction a question the vector never
    asks a runner.
    """
    return _raw_random_value(rng, name, trial, sweep, ladder, extra) \
        & ~RESERVED_BITS.get(name, 0)


def _raw_random_value(rng: random.Random, name: str, trial: int = 0,
                      sweep: bool = False, ladder: bool = True,
                      extra: tuple[int, ...] = ()) -> int:
    """A perturbation value for an element.

    `sweep` drives a narrow field through its whole domain across trials
    instead of sampling it, and is used **only when the field is being
    perturbed on its own**.  Sweeping a *group* of narrow fields together
    was a real defect, not a theoretical one: driving each from
    `trial + hash(name)` made `sr.n` and `sr.v` take the same value in
    every trial, so `N xor V` never moved, and every LT and GE vector was
    emitted without listing the two flags its condition is computed from.
    The same accident put `sr.c` and `sr.z` permanently in opposition and
    did the same to HI and LS.  Within a group the draws must be
    independent, and they come from the shared stream so that they are.

    Wider fields are weighted toward extremes: a dependency that only
    shows up at a sign boundary or an all-ones pattern is exactly the
    kind uniform sampling misses, and those patterns cost nothing to try.
    """
    bits = width_of(name)
    mask = (1 << bits) - 1
    if bits <= NARROW_FIELD_BITS:
        if sweep:
            return (trial + _stable_offset(name)) & mask
        return rng.getrandbits(bits) & mask
    # Wide elements alternate: even trials walk the ladder, offset per
    # element so that two of them are never driven through the same value
    # in lockstep; odd trials sample.
    if ladder and trial % 2 == 0:
        rungs = VALUE_LADDER + extra + (mask, mask >> 1, 1 << (bits - 1))
        return rungs[(trial // 2 + _stable_offset(name)) % len(rungs)] & mask
    roll = rng.random()
    if roll < 0.15:
        return 0
    if roll < 0.30:
        return mask
    if roll < 0.40 and bits >= 32:
        return 1 << (bits - 1)
    if roll < 0.50 and bits >= 32:
        return mask >> 1
    return rng.getrandbits(bits) & mask


def _perturbed(base: State, names, rng: random.Random, trial: int = 0,
               fill_seed: int | None = None, ladder: bool = True,
               extra: tuple[int, ...] = ()) -> State:
    s = base.copy()
    sweep = len(names) == 1
    for name in names:
        s.regs[name] = _random_value(rng, name, trial, sweep=sweep,
                                     ladder=ladder, extra=extra)
    if fill_seed is not None and base.fill_seed is not None:
        # Redraw the whole window.  Every byte the instruction reads is
        # pinned by an explicit `mem` entry, so anything the redraw
        # changes is by construction unlisted state — which is exactly
        # what the sparseness claim says must not matter.
        s.fill(fill_seed, base.fill_base, base.fill_size)
        s.mem = dict(base.mem)
    return s


def derive_write_set(harness: Harness, initial: State, opcode: bytes,
                     baseline: StepResult, seed: int = 0,
                     trials: int = DEFAULT_WRITESET_TRIALS,
                     present: set[str] | None = None,
                     extra: tuple[int, ...] = ()) -> set[str]:
    """The set of register elements the instruction writes.

    The harness derives register writes by diffing state around the step,
    so what it reports is a **change-set**, not a write-set: an
    instruction that writes a register with the value it already held
    leaves no trace.  That distinction is not cosmetic.  A runner
    randomizes every unlisted element, so an output the vector failed to
    list is compared against the runner's random value under the
    untouched rule, and a *correct* emulator fails.  `add.b` whose N
    result happens to match the randomizer's N is exactly that bug.

    So the change-set is completed two ways:

    1. **Union across randomized runs.**  An instruction whose write-set
       depends on its inputs writes different things for different
       inputs; unioning covers that.  Only runs that reach the same
       outcome as the baseline are unioned — a perturbation that
       redirects the instruction down an exception path is a different
       vector, and folding its frame bookkeeping in here would put
       registers in the watch set the baseline never touches, which
       probing would then read as dependencies that do not exist.

    2. **A targeted per-element probe** (`_probe_writes`), which is what
       makes the result exact rather than probable.

    The elements neither pass covers are the ones a runner never
    randomizes either — `pc`, the SR system byte and the mandated
    defaults — so a same-value write to one of them is invisible *and*
    harmless: the runner establishes the same fixed value the generator
    did, and "unchanged" and "written with that value" agree.  `pc` is
    the one element listed unconditionally by the vector builder, since a
    branch to itself would otherwise drop it.
    """
    rng = random.Random(seed ^ 0x317E5E7)
    writes = set(baseline.writes)
    free = candidate_elements(present=present)
    for trial in range(trials):
        probe = _perturbed(initial, free, rng, trial, extra=extra)
        try:
            result = harness.step(probe, opcode)
        except FootprintOverflow:
            continue
        if (result.exception == baseline.exception
                and result.halted == baseline.halted
                and result.stopped == baseline.stopped):
            writes |= result.writes
        else:
            # A run that took a different exception is a different vector
            # and must not contribute its bookkeeping — folding in its
            # frame writes would put registers in the watch set the
            # baseline never touches, and probing would then read their
            # leftover values as dependencies that do not exist.
            #
            # The floating-point status and instruction-address registers
            # are the exception to that exception: an FP instruction
            # recomputes them whichever way it went, so dropping those
            # runs hides the write entirely. It hid one: the 68040's
            # unimplemented-data-type path clears FPSR's exception status
            # byte, the generator's baseline had FPSR at zero so nothing
            # moved, and every randomized run that would have shown it
            # took a different FP exception and was discarded. The vector
            # then told a runner FPSR was untouched, and a runner that
            # randomized it failed a correct implementation.
            writes |= {w for w in result.writes if w in RECOMPUTED_ANYWAY}
    writes |= _probe_writes(harness, initial, opcode, baseline, writes,
                            present=present)
    return writes


def _probe_writes(harness: Harness, initial: State, opcode: bytes,
                  baseline: StepResult, known: set[str],
                  present: set[str] | None = None) -> set[str]:
    """Find writes the change-set could not see, exactly.

    One step per element not already known to be written: force the
    element to a value it does not hold after the step, and look at what
    it holds when the step is over.

        if it no longer holds the forced value, the instruction wrote it.

    That is the whole test, and it is exact rather than probabilistic —
    nothing else can have changed the element.  It covers both shapes the
    change-set misses:

    - **written with a constant.**  `moveq #0,d0` with `d0` already zero
      moves nothing, so the diff is silent; forced to all-ones, `d0`
      comes back zero.
    - **written with a value derived from the old one.**  FPSR's
      exception status byte is sticky, and the 68040's
      unimplemented-instruction path *clears* it; a baseline whose FPSR
      was already zero shows no change at all.  Forced to all-ones, the
      status byte comes back clear.

    An earlier version asked only whether the element came back to its
    baseline-final value, which answers the first case and gets the
    second exactly wrong: a read-modify-write register never returns to
    the baseline's answer, and FPSR was therefore reported as untouched
    on every 68040 vector that took the F-line path.  A runner that
    randomized it then failed a correct implementation.

    A perturbation that also changes the *outcome* is discarded rather
    than guessed at: those elements are read as well as written, so their
    value moved and the ordinary change-set already saw them.
    """
    found: set[str] = set()
    for name in candidate_elements(present=present):
        if name in known:
            continue
        after = baseline.final.regs.get(name, 0)
        mask = (1 << width_of(name)) - 1
        forced = (after ^ mask) & mask
        if forced == after:
            continue
        probe = initial.copy()
        probe.regs[name] = forced
        try:
            result = harness.step(probe, opcode)
        except FootprintOverflow:
            continue
        if (result.exception != baseline.exception
                or result.halted != baseline.halted
                or result.stopped != baseline.stopped):
            continue
        if result.final.regs.get(name, 0) != forced:
            found.add(name)
    return found


@dataclass
class ReadSetResult:
    reads: set[str]
    probe_steps: int
    inconclusive: list[str]


def derive_read_set(harness: Harness, initial: State, opcode: bytes,
                    baseline: StepResult, watch: set[str], seed: int = 0,
                    trials: int = DEFAULT_PROBE_TRIALS,
                    candidates: list[str] | None = None,
                    present: set[str] | None = None,
                    extra: tuple[int, ...] = ()) -> ReadSetResult:
    """Which register elements the instruction's outcome depends on.

    Recursive group bisection: if randomizing a whole group never changes
    the observable outcome, no element in it is read and the group is
    dismissed in one probe instead of |group| probes.
    """
    rng = random.Random(seed)
    watch = frozenset(watch)
    base_obs = observable(baseline, watch)
    cands = (candidates if candidates is not None
             else candidate_elements(present=present))
    reads: set[str] = set()
    inconclusive: list[str] = []
    steps = 0

    def group_matters(names: list[str], effort: int = 1) -> bool:
        nonlocal steps
        for trial in range(trials * effort):
            probe = _perturbed(initial, names, rng, trial, extra=extra)
            steps += 1
            try:
                if observable(harness.step(probe, opcode), watch) != base_obs:
                    return True
            except FootprintOverflow:
                # Perturbing this group moved the memory footprint far
                # enough to overflow the tracker.  That is not an error
                # to route around — it is the strongest possible evidence
                # that something in the group feeds an address.
                return True
        return False

    def bisect(names: list[str], effort: int = 1) -> None:
        if not names:
            return
        if not group_matters(names, effort):
            return
        if len(names) == 1:
            reads.add(names[0])
            return
        mid = len(names) // 2
        before = len(reads)
        bisect(names[:mid], effort)
        bisect(names[mid:], effort)
        if len(reads) > before:
            return
        # The group as a whole changed the outcome but neither half did.
        # Usually that is a weak signal — a dependency visible for only a
        # few input values — rather than a genuine joint one, so try
        # harder before giving up: retrying at higher effort localizes it
        # and avoids dragging innocent elements into the read-set.
        if effort < MAX_PROBE_EFFORT:
            bisect(names, effort * 3)
            if len(reads) > before:
                return
        reads.update(names)
        inconclusive.append(",".join(names))

    bisect(list(cands))
    return ReadSetResult(reads=reads, probe_steps=steps, inconclusive=inconclusive)


#: The condition-code flags, in SR bit order.  Small enough to enumerate
#: exhaustively, and the place m68k input dependencies concentrate: the
#: sixteen condition tests are computed from these five bits and from
#: nothing else.
CCR_FLAGS = ("sr.x", "sr.n", "sr.z", "sr.v", "sr.c")


@dataclass
class CcrSweep:
    """Every combination of the condition-code flags, stepped.

    Kept as step results rather than reduced on the spot, because the
    sweep answers two questions and they need different watch sets: what
    the instruction *writes* on the paths the baseline did not take, and
    then — against a watch set completed with those writes — which flags
    it *reads*.
    """

    flags: list[str]
    results: dict[int, StepResult]
    overflowed: bool
    steps: int


def ccr_sweep(harness: Harness, initial: State, opcode: bytes,
              present: set[str] | None = None) -> CcrSweep:
    """Thirty-two steps: every combination of the five flags, with the
    rest of the state held at the candidate's own values."""
    flags = [f for f in CCR_FLAGS if present is None or f in present]
    results: dict[int, StepResult] = {}
    steps = 0
    for combo in range(1 << len(flags)):
        probe = initial.copy()
        for i, name in enumerate(flags):
            probe.regs[name] = (combo >> i) & 1
        steps += 1
        try:
            results[combo] = harness.step(probe, opcode)
        except FootprintOverflow:
            # The flags moved the memory footprint out of range, which is
            # itself a dependency: mark them all and stop guessing.
            return CcrSweep(flags, results, True, steps)
    return CcrSweep(flags, results, False, steps)


def ccr_writes_from(sweep: CcrSweep, baseline: StepResult) -> set[str]:
    """What the other flag settings made the instruction write.

    The change-set of a step shows only what moved, so a conditional
    instruction whose baseline took the path that leaves a register
    alone reports no write to it at all — and that register is then
    absent from the watch set, and the flag that decides the path is
    invisible to every probe.  Two shapes of this shipped as vectors:
    `bvs.s` with displacement -2, which branches to itself, so the taken
    path leaves `pc` where it was and the not-taken path is the only one
    that changes it; and `dbne` with displacement +2, whose two paths
    reach the same `pc` and differ only in whether the count register
    was decremented.  With the flag unlisted, a runner that randomized it
    failed a correct emulator half the time.

    The randomized write-set trials could catch this only by luck.  The
    sweep is exhaustive over exactly the inputs a conditional instruction
    decides on, so unioning what its same-outcome runs changed makes the
    watch set complete for every path a flag can select.  Runs that took
    a different exception are left out, as in `derive_write_set`, and
    for the same reason.
    """
    writes: set[str] = set()
    for result in sweep.results.values():
        if (result.exception == baseline.exception
                and result.halted == baseline.halted
                and result.stopped == baseline.stopped):
            writes |= result.writes
        else:
            writes |= {w for w in result.writes if w in RECOMPUTED_ANYWAY}
    return writes


def ccr_reads_from(sweep: CcrSweep, watch: set[str] | frozenset[str]) -> set[str]:
    """Exactly which condition-code flags the step depends on.

    A flag is read iff flipping it changes the outcome for at least one
    setting of the other four.

    This is a *complete* answer where bisection gives a probabilistic
    one, and it exists because sampling cannot be trusted here.  A
    condition like LT is `N xor V`: no single-flag perturbation reveals
    it unless the other flag happens to sit still, and a sampler that
    moves them together reveals it never.  Thirty-two steps is nothing
    beside the hundreds probing already costs, and the m68k's whole
    conditional instruction set — sixteen Bcc, sixteen DBcc, sixteen Scc,
    sixteen TRAPcc — rests on getting it right.
    """
    if sweep.overflowed:
        return set(sweep.flags)
    watch = frozenset(watch)
    outcomes = {combo: observable(r, watch) for combo, r in sweep.results.items()}
    reads: set[str] = set()
    for i, name in enumerate(sweep.flags):
        bit = 1 << i
        for combo in range(1 << len(sweep.flags)):
            if combo & bit:
                continue
            if outcomes[combo] != outcomes[combo | bit]:
                reads.add(name)
                break
    return reads


def ccr_read_set(harness: Harness, initial: State, opcode: bytes,
                 baseline: StepResult, watch: set[str],
                 present: set[str] | None = None) -> tuple[set[str], int]:
    """The sweep and its read-set in one call, against a given watch set."""
    sweep = ccr_sweep(harness, initial, opcode, present=present)
    return ccr_reads_from(sweep, watch), sweep.steps


#: The floating-point condition codes: FPSR bits 27-24, N Z I NAN
#: [PRM 1.2.3.1].  The thirty-two FPU predicates are computed from N, Z
#: and NAN and from nothing else, which makes this the CCR's situation
#: over again — sixteen combinations, small enough to enumerate.
FPCC_SHIFT = 24
FPCC_MASK = 0x0F00_0000


def fpcc_sweep(harness: Harness, initial: State, opcode: bytes,
               present: set[str] | None = None) -> CcrSweep:
    """Sixteen steps: every setting of the FPU condition codes, with the
    rest of the FPSR and the rest of the state held at the candidate's own
    values.

    The same lesson as the CCR sweep, learned a second time.  A
    conditional FPU instruction reads N, Z and NAN; a nonaware predicate
    on a NaN also *writes* the FPSR — BSUN and IOP — and nothing else
    about it moves.  With a baseline FPSR of zero the write never
    happens, `fpsr` never enters the watch set, and a random probe of a
    32-bit register lands on the one combination that shows the write
    a fraction of the time.  `fbnlt.w` with displacement 0 shipped that
    way: same `pc` either way, a write that only a NaN provokes, and no
    `fpsr` in `initial` — so a runner that randomized it failed a
    correct implementation.

    Reported through the CCR sweep's result type so the same two
    reductions apply: what the other combinations wrote completes the
    watch set, and against that watch set a difference between any two
    combinations makes `fpsr` an input.
    """
    if present is not None and "fpsr" not in present:
        return CcrSweep(["fpsr"], {}, False, 0)
    base = initial.regs.get("fpsr", 0) & ~FPCC_MASK
    results: dict[int, StepResult] = {}
    steps = 0
    for combo in range(16):
        probe = initial.copy()
        probe.regs["fpsr"] = base | (combo << FPCC_SHIFT)
        steps += 1
        try:
            results[combo] = harness.step(probe, opcode)
        except FootprintOverflow:
            return CcrSweep(["fpsr"], results, True, steps)
    return CcrSweep(["fpsr"], results, False, steps)


def fpcc_reads_from(sweep: CcrSweep, watch: set[str] | frozenset[str]) -> set[str]:
    """`{"fpsr"}` if any two settings of the condition codes differ in
    outcome, else nothing.  The element is one register, so the answer
    is one name; which of the four bits mattered is not the vector's
    business."""
    if sweep.overflowed:
        return {"fpsr"}
    watch = frozenset(watch)
    outcomes = {observable(r, watch) for r in sweep.results.values()}
    return {"fpsr"} if len(outcomes) > 1 else set()


#: FPCR's mode field: rounding precision in bits 7..6 and rounding mode
#: in 5..4 [FPU 3.5].  Sixteen combinations, and they change the
#: *result* rather than a status bit.
FPCR_MODE_VALUES = tuple(v << 4 for v in range(16))

#: FPCR's exception enables, bits 15..8.  Tested one at a time: an
#: enabled exception traps, and the traps are independent, so a
#: combination cannot fire where no single bit does.
FPCR_ENABLE_BITS = tuple(1 << b for b in range(8, 16))


def fpcr_matters(harness: Harness, initial: State, opcode: bytes,
                 baseline: StepResult, watch: set[str],
                 present: set[str] | None = None) -> tuple[bool, int]:
    """Does this step depend on the floating-point control register?

    Twenty-four steps: every rounding-precision and rounding-mode
    combination, then each exception enable on its own.

    Enumerated rather than sampled, for the same reason the condition
    codes are (docs/DECISIONS.md §D10) and after the same kind of
    failure.  Only *one* of FPCR's four precision encodings — single —
    makes `fneg.s` of a denormal signal underflow; double and the
    reserved encoding do not, and neither does any rounding mode, since
    a negation is exact.  A random 32-bit draw lands on it a quarter of
    the time, so twenty-four random trials miss it once in a thousand
    vectors — which over a tier with a coprocessor is not "unlikely",
    it is "once or twice, silently".

    The mode field is four bits wide.  Enumerating it costs sixteen
    steps and ends the argument.
    """
    if present is not None and "fpcr" not in present:
        return False, 0
    watch = frozenset(watch)
    base_obs = observable(baseline, watch)
    base_fpcr = initial.regs.get("fpcr", 0)
    steps = 0
    for value in (tuple(v | (base_fpcr & ~0xF0) for v in FPCR_MODE_VALUES)
                  + tuple(base_fpcr | b for b in FPCR_ENABLE_BITS)):
        if value == base_fpcr:
            continue
        probe = initial.copy()
        probe.regs["fpcr"] = value
        steps += 1
        try:
            if observable(harness.step(probe, opcode), watch) != base_obs:
                return True, steps
        except FootprintOverflow:
            return True, steps
    return False, steps


@dataclass
class SelfFuzzResult:
    ok: bool
    trials: int
    first_divergence: str | None = None


def self_fuzz(harness: Harness, initial: State, opcode: bytes,
              baseline: StepResult, reads: set[str], watch: set[str],
              seed: int = 0, trials: int = DEFAULT_SELFFUZZ_TRIALS,
              present: set[str] | None = None) -> SelfFuzzResult:
    """Verify the sparseness claim by randomizing everything unlisted at once.

    This is the check that stands between a subtle probing gap and a
    vector that fails nondeterministically in someone else's CI.  It runs
    on every emitted vector, not on a sample.

    Memory is randomized too, by redrawing the fill seed: every byte the
    instruction was observed to read is pinned as an explicit entry, so
    the redraw moves exactly the bytes the vector claims cannot matter.
    """
    rng = random.Random(seed ^ 0x5EEDF0FF)
    watch = frozenset(watch)
    base_obs = observable(baseline, watch)
    free = [n for n in candidate_elements(present=present) if n not in reads]
    for i in range(trials):
        # Purely random, no ladder.  Probing's job is to *find* a
        # dependency, and a deterministic ladder is the right tool for
        # that; self-fuzz's job is to *falsify* the answer probing gave,
        # and it must therefore look somewhere probing did not.
        probe = _perturbed(initial, free, rng, i, ladder=False,
                           fill_seed=rng.getrandbits(64))
        try:
            result = harness.step(probe, opcode)
        except FootprintOverflow:
            return SelfFuzzResult(
                ok=False, trials=i + 1,
                first_divergence="memory footprint moved (unlisted address input)")
        if observable(result, watch) != base_obs:
            return SelfFuzzResult(ok=False, trials=i + 1,
                                  first_divergence=_describe(baseline, result, watch))
    return SelfFuzzResult(ok=True, trials=trials)


def _describe(baseline: StepResult, other: StepResult,
              watch: frozenset[str]) -> str:
    for name in sorted(watch):
        a = baseline.final.regs.get(name, 0)
        b = other.final.regs.get(name, 0)
        if a != b:
            return f"{name}: 0x{a:X} -> 0x{b:X}"
    if baseline.exception != other.exception:
        return f"exception: {baseline.exception} -> {other.exception}"
    ba = sorted((a.kind, a.addr, a.width) for a in baseline.data_accesses())
    oa = sorted((a.kind, a.addr, a.width) for a in other.data_accesses())
    if ba != oa:
        return f"memory footprint: {ba} -> {oa}"
    return "memory contents differ at a written address"


@dataclass
class Analysis:
    """Everything needed to emit one vector, with its claims verified."""

    baseline: StepResult
    writes: set[str]
    reads: set[str]
    mem_reads: list
    selffuzz: SelfFuzzResult
    probe_steps: int
    inconclusive: list[str]

    @property
    def ok(self) -> bool:
        return self.selffuzz.ok


def analyze(harness: Harness, initial: State, opcode: bytes, seed: int = 0,
            probe_trials: int = DEFAULT_PROBE_TRIALS,
            selffuzz_trials: int = DEFAULT_SELFFUZZ_TRIALS,
            writeset_trials: int = DEFAULT_WRITESET_TRIALS,
            repairs: int = 2, baseline: StepResult | None = None) -> Analysis:
    """Full footprint analysis of one (state, opcode): the workhorse.

    Order matters.  The write-set comes first because it defines what
    "the outcome" even means; the read-set is derived against it, and
    self-fuzz then tries to break the result.

    On a self-fuzz failure the read-set is *repaired* rather than
    immediately rejected: the same bisection is re-run over the unlisted
    elements with more trials, which localizes the dependency probing
    missed.  Repair is bounded — a vector that will not converge is a
    genuine tracing gap and must be reported, not quietly patched until
    it passes.
    """
    if baseline is None:
        baseline = harness.step(initial, opcode)

    # The memory read footprint is exact, so it needs no derivation at
    # all; pin it before probing so that redrawing the window during
    # self-fuzz cannot move it.
    mem_reads = [(a.addr, a.width) for a in baseline.mem_reads()]
    pinned = initial.copy()
    for addr, width in mem_reads:
        for off in range(width):
            pinned.mem[addr + off] = initial.byte(addr + off)

    present = set(baseline.final.regs)
    extra = values_from_memory(pinned, mem_reads)
    writes = derive_write_set(harness, pinned, opcode, baseline,
                              seed=seed, trials=writeset_trials,
                              present=present, extra=extra)
    # The flag sweep runs before any read-set is derived, because what it
    # saw written on the other paths belongs in the watch set first.
    sweep = ccr_sweep(harness, pinned, opcode, present=present)
    writes |= ccr_writes_from(sweep, baseline)
    fp_sweep = fpcc_sweep(harness, pinned, opcode, present=present)
    writes |= ccr_writes_from(fp_sweep, baseline)
    # `pc` is a write of every instruction and is listed in `final`
    # unconditionally, so it is watched unconditionally too.  A branch to
    # itself leaves `pc` unchanged, and the change-set alone would then
    # keep the one element that tells the taken path from the not-taken
    # one out of every comparison.
    writes.add("pc")
    rs = derive_read_set(harness, pinned, opcode, baseline, watch=writes,
                         seed=seed, trials=probe_trials, present=present,
                         extra=extra)
    reads, probe_steps, inconclusive = rs.reads, rs.probe_steps, list(rs.inconclusive)

    reads |= ccr_reads_from(sweep, writes)
    reads |= fpcc_reads_from(fp_sweep, writes)
    probe_steps += sweep.steps + fp_sweep.steps

    # The bounds pass: every value the instruction read, against every
    # element not already known to be read.  Wide elements only — a
    # three-bit function-code register cannot hold a bound.
    wide = [n for n in candidate_elements(present=present)
            if n not in reads and width_of(n) > NARROW_FIELD_BITS]
    from_mem, mem_steps = values_read_set(harness, pinned, opcode, baseline,
                                          watch=writes, values=extra,
                                          candidates=wide)
    reads |= from_mem
    probe_steps += mem_steps

    uses_fpcr, fpcr_steps = fpcr_matters(harness, pinned, opcode, baseline,
                                         watch=writes, present=present)
    if uses_fpcr:
        reads.add("fpcr")
    probe_steps += fpcr_steps

    sf = self_fuzz(harness, pinned, opcode, baseline, reads, watch=writes,
                   seed=seed, trials=selffuzz_trials, present=present)
    for attempt in range(repairs):
        if sf.ok:
            break
        free = [n for n in candidate_elements(present=present)
                if n not in reads]
        more = derive_read_set(harness, pinned, opcode, baseline, watch=writes,
                               seed=seed + 1000 * (attempt + 1),
                               trials=probe_trials * 2, candidates=free,
                               present=present, extra=extra)
        probe_steps += more.probe_steps
        inconclusive += more.inconclusive
        if not more.reads:
            break
        reads |= more.reads
        sf = self_fuzz(harness, pinned, opcode, baseline, reads, watch=writes,
                       seed=seed + attempt + 1, trials=selffuzz_trials,
                       present=present)

    return Analysis(baseline=baseline, writes=writes, reads=reads,
                    mem_reads=mem_reads, selffuzz=sf, probe_steps=probe_steps,
                    inconclusive=inconclusive)
