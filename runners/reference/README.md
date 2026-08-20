# runners/reference/

The portable C reference runner — the executable definition of
[`spec/RUNNING.md`](../../spec/RUNNING.md). Where that document and this code
disagree, **this code governs** and the prose is the bug.

```sh
make                                    # -> ./m68k-runner ; needs zlib only
./m68k-runner --backend dry-run ../../vectors/smoke
./m68k-runner --harness ../../harness/m68k-harness ../../vectors/smoke
```

## Adapting it to your emulator

You replace **one function**: the `step` member of a `backend`
(`include/runner.h`). It receives a fully established input state — every
element set, memory placed, the instruction already written at `pc` inside the
window — and must execute exactly one instruction and leave the result in the
same structure.

`src/backend_dryrun.c` is the smallest possible example; `src/backend_harness.c`
is a real one that drives another process. Everything else — loading, the
randomization envelope, the three output categories, the canonical report — is
emulator-independent and you should not need to touch it.

## The two backends

**`harness`** replays through the m68k-sail model itself. This is the
round-trip check: the vectors were generated from the model, and this puts
them back through it with every unlisted element randomized afresh. It is what
`make test` runs, and it is what would catch a vector whose read-set the
generator got wrong.

**`dry-run`** applies the vector's own `final` state and calls that the result.
Every vector passes, which is the point and also the danger:

> This is **not** the round-trip check and must never be described as one.
> With the vector as its own oracle it cannot catch model drift, harness drift
> or a wrong expected output.

What it does catch is a malformed vector, a loader regression and a
comparison-engine regression — without Sail, without the submodule and without
a built model, which is why CI can run it on every commit. `--fault
<element>=<value>` is the negative control that keeps it honest: it corrupts
one element after the step, and the run is then *required* to fail. A
comparison engine that reported nothing would otherwise make a green dry-run
mean nothing at all.

## What the runner is strict about

Strictness in a runner is not fussiness; a runner that quietly accepts a
malformed vector will one day report a pass it did not earn.

- **Category 2 is checked.** Every element the vector does not mention, and
  every byte of the window, must still hold its pre-step value — including the
  value the runner randomized into it. This is half the value of the suite and
  it is the half that catches spurious writes.
- **`sr` is compared field by field**, and `sr.x` and `sr.c` separately. An
  implementation that aliases the two carry flags passes nearly everything
  else.
- **The family member comes from the file.** A runner that cannot be the
  machine `provenance.machine` names reports `unsupported`, never a pass.
- **An element the machine does not have is not compared** — comparing a zero
  the runner invented against a zero the vector invented and calling the
  agreement a pass would be worse than not running it.
- **The window comes from `provenance.mem_window`**, never hard-coded.
- **Zero vector files is a failure**, not a 100% pass rate.
- The JSON parser rejects duplicate keys, trailing commas, trailing data,
  non-ASCII escapes and deep nesting, each with a byte offset.

## Exit status

Non-zero if any verdict is `fail` or `unsupported`; zero if every verdict is
`pass`, `skip` or `informative`. A `model-choice/` result is `informative` and
never affects it (RUNNING.md §8).
