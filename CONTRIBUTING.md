# Contributing

## Toolchain

| Task | Needs |
|---|---|
| Run vectors against your own emulator | a C compiler and `zlib` — nothing else |
| Build the reference runner | the same |
| Build the harness and generate vectors | `sail` 0.20.2, `z3`, `libgmp-dev`, a C compiler, Python 3 |
| Lint, validate, unit tests | Python 3 only |

Sail's relocatable
[binary release](https://github.com/rems-project/sail/releases/tag/0.20.2-binary)
works without an OCaml toolchain:

```sh
curl -sL -o sail.tar.gz \
  https://github.com/rems-project/sail/releases/download/0.20.2-binary/sail-Linux-x86_64.tar.gz
sudo mkdir -p /opt/sail && sudo tar xzf sail.tar.gz -C /opt/sail --strip-components=1
export PATH=/opt/sail/bin:$PATH
```

Then:

```sh
git clone --recurse-submodules https://github.com/pappadf/m68k-test.git
cd m68k-test
make harness runner
make test lint unittest
```

`make help` lists every target and what it needs.

## Ground rules

**No Sail code here, and no patches to the model.** The model is a black-box
oracle reached through `m68k-sail`'s own documented interfaces — `api.sail`
for state and stepping, the Sail C runtime's platform seam for memory. If
something needs a change in the model, it is an upstream change, and the
submodule pointer moves only after it is merged there. The pointer is the
record of which oracle produced which vectors, and that record is worth more
than the convenience of a local patch.

**Nothing is dropped in silence.** Every rejected candidate increments a named
counter that the generation run prints. A target must never succeed silently
after doing nothing: a target with nothing to do says exactly what is missing
and exits non-zero. Replaying zero vectors is not a 100% pass rate.

**The read-set invariants are not style.** They are in
[`generator/README.md`](generator/README.md) and each of them has a failure
mode behind it. Two of them record bugs that shipped in an earlier draft, and
the comments that explain them are the reason the code is shaped the way it is.

**A vector is a claim, and it must be checkable.** If you cannot state what
would falsify a field, it does not belong in the format. The exception object
lost its `sr_before` for exactly that reason.

## Build contracts

These names are shared between the Makefile, CI and the documentation. Change
them in all three or in none.

| Contract | Value |
|---|---|
| The submodule | `m68k-sail/`, built with `make -C m68k-sail model` |
| The model's C output | `m68k-sail/build/m68k_model.{c,h}` |
| The harness binary | `harness/m68k-harness` |
| The runner binary | `runners/reference/m68k-runner` |
| The wire protocol | `docs/DECISIONS.md` §4, as built in `generator/HARNESS.md` |
| The state vocabulary and its **order** | `docs/DECISIONS.md` §3.2 |
| The memory window | `docs/DECISIONS.md` §5 |

## Where changes belong

| You want to | Change |
|---|---|
| Add or fix a state element | `docs/DECISIONS.md` §3 **first**, then `spec/FORMAT.md`, the schema, `spec/validate.py`, `harness/src/state.c`, `generator/core/state.py`, `runners/reference/src/state.c` — in that order, and all of them |
| Change what a runner must do | `spec/RUNNING.md`, then the reference runner. If they disagree, the runner governs and the prose is the bug |
| Mark a new undefined output | `generator/undefined/entries.py` with a manual citation, and move its row in `REVIEW.md` from the work-list to the covered table |
| Improve candidate generation | `generator/generate.py` and `generator/values/`. Never add a field model — see `generator/encodings/README.md` for why |
| Rebuild the encoding catalogue | `make encodings`. Expect a reviewable diff; a mnemonic appearing or disappearing is exactly what a decoder change should show |

## Releasing a tier

The order matters, and the generator enforces it:

1. **Commit the generator first.** `provenance.generator.commit` says "this
   file was produced by the generator as it exists in commit X". If the tree
   has moved on from X that is false, and a consumer who checked out X to
   reproduce the file would find a different generator. `emit.provenance`
   refuses to stamp a commit it does not match.
2. **Then generate**, and commit the tier as its own commit. Those files name
   the commit that actually contains the generator.
3. `make lint` then passes `check-tier` and the validator; `make check-pin` and
   `make check-provenance` pass once the submodule pointer is in a commit.

`--allow-dirty` exists for local iteration. It stamps HEAD anyway and marks the
file `generator.dirty`, which `validate.py` rejects for a normative tier — so a
locally-built vector cannot be published by accident.

## Submitting a change

1. `make lint unittest` must pass without a built model.
2. `make test replay` must pass with one.
3. If you touched the generator, regenerate the smoke tier and include the
   diff. If the diff is large, say why in the pull request — a generator change
   that quietly rewrites every vector is the change most worth reviewing
   carefully.
4. If you touched the format, the spec, the schema, the validator, the
   examples and both runners move together.

## Reporting a vector you believe is wrong

See [INTEGRATING.md](INTEGRATING.md#when-your-emulator-disagrees). If you have
real 68000-family hardware, say so — a measurement outranks every argument
about the manuals, and it is the one thing this project cannot produce for
itself.
