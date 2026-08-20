# Using these vectors in your emulator

You need none of this repository's tooling, no submodule and no Sail. A tier
is a tree of gzipped JSON files; a loader is an afternoon.

## The short version

1. Pick a tier. The in-tree one is [`vectors/smoke/`](vectors/smoke/), laid out
   as `vectors/smoke/<cpu>/<mnemonic>.json.gz`.
2. Read [`spec/FORMAT.md`](spec/FORMAT.md) §3 and §4 — the state vocabulary and
   the per-vector object.
3. Read [`spec/RUNNING.md`](spec/RUNNING.md) §11 — the conformance checklist.
   It is a list you can work straight through.
4. Either adapt [`runners/reference/`](runners/reference/) — you replace one
   function — or write your own loader.

## The five things people get wrong

These are worth reading before you start, because each one produces a runner
that passes when it should not.

**1. Unmentioned means unchanged, and you have to check it.** Every element the
vector does not list must still hold the value it had before the step. That is
half the value of the suite, and it is the half that catches an instruction
writing a register it should not have touched. A runner that only checks the
elements in `final` is not conforming.

**2. Randomize the rest.** The vectors are sparse, which makes them a claim
about *every* value of everything unlisted. Establishing unlisted state as zero
throws that away and turns a strong suite into a weak one. Randomize from a
seed, log the seed, and replay each vector several times.

**3. X and C are different flags.** The m68k has two carry bits with different
rules — a shift by zero clears C and leaves X alone. An emulator that aliases
them passes nearly everything else in the suite. The format keeps them as
separate elements so that this is checkable, and a runner that compares them
together silently gives that up.

**4. A7 is not a register.** The vectors name `usp`, `isp` and `msp`. Which one
the A7 *encoding* means depends on `sr.s` and `sr.m`. Map them onto your
emulator's representation with that in mind; a push through A7 in supervisor
mode with M clear moves `isp`.

**5. Exception frames are bytes.** The vector states the frame the model wrote,
byte by byte, in `final.mem`, and the stack pointer it moved as an ordinary
output. Compare them as memory. Do not parse the frame and compare it field by
field — the family builds eleven frame formats and a runner that reimplemented
that logic could disagree with the vector about a frame both of them got right.

## Choosing which vectors to run

- `provenance.machine` names the family member. Configure your emulator as
  that member, or report the file as unsupported. Do not run a 68020 file on a
  68000 core: the same operation word is a different instruction.
- `provenance.normative` is `false` for `model-choice/` files. Those are places
  where the manuals allow two readings and the model picked one. Disagreement
  there is information, not a bug — run them if you like, but never let them
  affect a pass/fail.
- `flags.halted` vectors leave the processor halted. `flags.stopped` ones leave
  it waiting for an interrupt.

## When your emulator disagrees

**Please file it.** A disagreement is one of two useful things, and both are
worth having:

- a bug in your emulator, or
- a bug in the model — which is exactly what this project needs to find, since
  nobody has checked the model against silicon.

File it at [m68k-test issues](https://github.com/pappadf/m68k-test/issues)
using the **vector disagreement** template, and include:

| Field | Why |
|---|---|
| the file, the vector `name`, and its `opcode` | identifies it exactly |
| `provenance.model.commit` | says which model revision you are disagreeing with |
| `provenance.machine` | the family member |
| `provenance.choices` | says which reading of the open questions the file was generated under; a disagreement about one of those is a different conversation |
| the element that differs, expected and observed | in the flat vocabulary of FORMAT.md §3.1, please — `sr.c`, not "the carry flag" |
| your seed and replay index, if you randomize | so it can be reproduced exactly |
| **what your emulator does and why you think it is right** | a citation to a Motorola manual page settles most of these immediately |

That last row is the one that matters. The model is written from the primary
sources and every semantic statement in it carries a citation; if you can point
at the page it got wrong, the fix is quick.

## If you have real hardware

Then you have the thing this project most needs. A disagreement between a real
68000 and these vectors is a measurement, and it is worth more than any amount
of reasoning about the manuals. Say so in the report — it changes what happens
next.
