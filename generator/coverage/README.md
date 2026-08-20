# generator/coverage/

**Not implemented.** This directory exists to say so precisely, because "we
have vectors for every instruction" and "we have measured what those vectors
reach" are very different claims and only the first is true today.

## What the tier is, and is not

The `smoke` tier has a few vectors for every instruction of every family
member. That is broad. It is not *measured*: nothing here knows which branches
of the model those vectors exercise, so nothing can say whether four `add`
vectors reach four interesting cases or the same case four times.

The drop counters a generation run prints are the only coverage signal there
is at the moment, and they measure the sampler rather than the model.

## What it would take

Sail has coverage instrumentation, and `sailcov` reads what it emits. The loop
is well understood — the sibling project powerpc-test built one:

1. A second harness binary built with coverage instrumentation, emitting a
   per-step branch bitmap. (`make harness-cov`; it does not exist —
   see [TODO.md](../../TODO.md).)
2. Generate a large candidate pool, keeping each candidate's bitmap.
3. Greedy set-cover over the stored bitmaps to pick a minimal subset that
   reaches everything reachable.
4. Store the bitmaps beside the tier, so a suite can be **re-minimized without
   regenerating anything** when the model changes.
5. An `UNCOVERED.md` work-list of model locations nothing reaches, which is the
   most useful artifact of the lot: it names the corners of the specification
   that no test has visited.

## What functional coverage would add on top

Branch coverage is blind to data corners — one `add.l` covers the same branches
whatever its operands. [`../values/bins.py`](../values/bins.py) names the
combinations that matter for this family: the carry that differs from the
extend, an odd-address access that faults on a 68000 and does not on an 020, a
predecrement of A7 by two rather than one, each floating-point rounding mode on
an inexact result. A tier should report which bins it hit. None of that is
wired up either.
