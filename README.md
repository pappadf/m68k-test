# m68k-test — single-instruction test vectors for the Motorola 68000 family

Test vectors for validating m68k emulators, generated from the
[`m68k-sail`](https://github.com/pappadf/m68k-sail) formal model — and,
eventually, for validating that model against real 68000-family silicon.

A vector is a triple: **input state** (the architected register and memory
state the instruction's result depends on), **one instruction**, and **output
state** (the state the instruction produces). The direct inspiration is
[SingleStepTests](https://github.com/SingleStepTests) (Tom Harte's
ProcessorTests), whose 68000 sets are the closest thing this project has to a
predecessor.

Two things make these vectors different from that precedent.

**Inputs are sparse.** A vector lists only the state its result depends on,
which makes it a *universally quantified* claim: for all values of everything
unlisted, this instruction produces exactly this result and touches nothing
else. A runner may therefore randomize every unlisted register on every
replay, and an emulator that reads a register it shouldn't fails almost surely
— where a fixed full-state vector would pass by coincidence.

**They cover the whole family.** One model is five processors — 68000, 68010,
68020, 68030, 68040 — plus the 68881/68882 coprocessors, and the same
operation word is often a different instruction, or no instruction, on a
different member. Every file names its machine, and a tier is a tree of
per-member directories.

## A note on AI

**AI tools were used in the making of this project** — writing the generator,
the harness and the reference runner, drafting the specification, and deriving
the vectors. That is worth stating plainly up front, because these vectors are
offered as a *reference* against which other people will judge their
emulators, and you should know how they were produced before trusting them as
ground truth.

## What the vectors assert — honest framing

The `m68k-sail` model **has not been validated against real 68000-family
hardware**, and neither have these vectors. They assert **conformance to the
model, not to silicon**.

- The model *will* contain bugs. Vectors are **versioned, correctable
  artifacts** — exactly as SingleStepTests' vectors were shipped, found wrong
  in places by the community, and corrected across releases. Every file
  carries provenance (generator commit, model commit, seed, family member, and
  the model's own open-question settings), so a consumer knows precisely which
  model revision they are disagreeing with.
- If your emulator disagrees, that is a bug report worth filing either way: it
  is either a bug in your emulator or a bug in the model, and both are useful.
  See [INTEGRATING.md](INTEGRATING.md) for how to report one.
- The model documents 29 places where the manuals say "undefined" and mean it.
  Those it can name, this suite marks as undefined and does not check
  ([`generator/undefined/REVIEW.md`](generator/undefined/REVIEW.md) says which
  are marked and which are not yet). A vector touching an unmarked one may
  assert a value the architecture does not require; that is the honest
  position, and it is why corrections are expected.
- A future bare-metal runner for real hardware ([hardware/](hardware/)) is what
  would upgrade the claim from "conformance to the model" to "conformance to
  silicon", and its results would flow back into `m68k-sail` as the hardware
  validation its README asks for.

## Status

> **Pre-release.** No vector tier has been released yet; the in-tree `smoke`
> tier is generated, verified and replayed by CI, but it is a few vectors per
> instruction rather than the exhaustive set it is meant to become.

| Piece | State |
|---|---|
| Vector format specification — [spec/FORMAT.md](spec/FORMAT.md), [RUNNING.md](spec/RUNNING.md), JSON Schema, dependency-free validator | **done** |
| Single-step harness over the model — exact memory footprints, no patch to the model | **done** |
| Generator — encoding catalogue harvested from the model's own decoder, boundary-value libraries, read-set derivation with self-fuzz, model-choice screening | **done** |
| Portable C reference runner — the executable definition of the spec | **done** |
| Second, independent replayer in Python | **done** |
| `smoke` tier | **952 files, 3,611 vectors** — every instruction the model executes, on all five family members, four vectors each |
| Coverage closure against the model's branches | **not started** — see [generator/coverage/](generator/coverage/) |
| `full` tier at SingleStepTests scale | not started |
| `mmu/` and `model-choice/` families | format supports them; not yet generated |
| Bare-metal hardware runner | not started — deliberately last |

## Validation

> These checks establish that the vectors are *self-consistent and faithful to
> the model*. None of them can catch a bug in the model itself; that is what
> the hardware runner is for, and it does not exist yet.

1. **Round-trip** — every vector is replayed back through the model by the C
   reference runner, with all unlisted state randomized afresh on each replay.
   Currently 43,332 executions per seed across four seeds, plus a fifth run at
   a fresh random seed with sixteen replays per vector — zero failures.
2. **A second, independent replayer** (`generator/replay.py`, Python) checks
   the same tier — 7,222 replays. A misunderstanding of the format has to
   occur twice, in two languages, written from the spec rather than from each
   other, to escape both; this has already caught a defect in the C runner
   that nothing else would have.
3. **Self-fuzz at generation time** — before a vector is emitted, everything
   outside its derived read-set is randomized N times, *including the whole
   memory window*, and the outputs must be identical. A vector that fails is
   rejected and counted, never shipped; the whole point is that a missed input
   dependency would make a *correct* emulator fail nondeterministically.
4. **Exhaustive condition-code derivation** — the read-set of the five CCR
   flags is derived by enumerating all 32 combinations rather than by sampling.
   This is not belt-and-braces: sampling them has already been shown to fail
   silently here, and 23 vectors shipped in an earlier draft without listing
   the flags their condition was computed from
   ([`docs/DECISIONS.md` §D10](docs/DECISIONS.md)). Where the input space is
   too large to enumerate, probing walks a deterministic value ladder *and*
   samples, and self-fuzz samples only — because a schedule that covers the
   cases you thought of is not the same as one that covers the ones you did
   not.
5. **Model-choice screening** — m68k-sail makes the documented open questions
   it implements both ways selectable at run time (fourteen at the pinned
   commit). Every candidate is re-stepped with each one flipped, and any
   whose outcome moves is excluded from the normative tier. No such check was
   possible in the sibling PowerPC project.
6. **Schema and spec validation** — every file is checked against
   `spec/vector.schema.json` and against `spec/validate.py`, which enforces the
   rules JSON Schema cannot express (window confinement, `undefined`/`final`
   disjointness, per-family-member element presence, provenance agreement).
7. **Provenance and pin hygiene** — CI fails if the submodule is dirty, ahead
   of the recorded pointer, or if any vector claims a model commit other than
   the pinned one.

## Three audiences

### 1. Vector consumers (emulator authors)

You need **none** of this repository's tooling, the submodule, or Sail.
Download a tier, read [INTEGRATING.md](INTEGRATING.md), and either adapt the
reference runner in [runners/reference/](runners/reference/) — you replace one
function — or write your own loader against [spec/FORMAT.md](spec/FORMAT.md).
The `smoke` tier lives in-tree under [vectors/smoke/](vectors/smoke/).

### 2. Generator contributors

```sh
git clone --recurse-submodules https://github.com/pappadf/m68k-test.git
cd m68k-test
make harness               # builds the pinned model and the harness (needs Sail)
make runner
make test                  # replay the smoke tier back through the model
```

See [CONTRIBUTING.md](CONTRIBUTING.md) for the toolchain, and
[docs/DECISIONS.md](docs/DECISIONS.md) for the contracts every component
implements against. **This repository contains no Sail code and no patches to
the model**: the model is a black-box oracle behind a documented interface, and
the submodule pointer records which oracle produced which vectors.

### 3. Hardware-runner users

Later milestone. [hardware/](hardware/) will hold a bare-metal supervisor-mode
harness for real 68000-family machines.

## Building

Needs a C compiler and `zlib` for the reference runner — nothing else, so it
can be dropped into your own tree. Building the harness additionally needs the
`sail` compiler (developed against 0.20.2; the relocatable
[binary release](https://github.com/rems-project/sail/releases) works without
an OCaml toolchain), `z3`, `libgmp-dev` and Python 3.

```sh
make -C runners/reference   # ./m68k-runner, the only thing consumers build
make harness                # the model and the single-step harness
make generate               # regenerate a tier
make test                   # round-trip the smoke tier
make lint                   # schema, validator, python, size gate
make help                   # every target and what it needs
```

## Layout

```
spec/               The vector format — the durable artifact everything else
                    conforms to: FORMAT.md, RUNNING.md, JSON Schema, validator
docs/DECISIONS.md   The binding contracts: state vocabulary, wire protocol,
                    memory window, and the reasoning behind each
harness/            The single-step harness: one instruction per command,
                    with exact memory footprints and no patch to the model
generator/          Turns the model into vector sets
runners/reference/  Portable C reference runner; the executable definition of
                    the spec, and what emulator authors adapt
vectors/smoke/      The small in-tree tier, one directory per family member;
                    larger tiers ship as releases and never enter git history
hardware/           Bare-metal runner for real silicon (later milestone)
m68k-sail/          The formal model, as a pinned git submodule
```

## License

MIT, matching `m68k-sail`. See [LICENSE](LICENSE).

---

*All trademarks referenced in this project are the property of their respective
owners and are used for identification purposes only; no endorsement by or
affiliation with the trademark holders is claimed.*
