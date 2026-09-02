# generator/

Turns the pinned `m68k-sail` model into vector sets.

The generator talks **only** to the single-step harness's wire protocol
(`docs/DECISIONS.md` §4, and [`HARNESS.md`](HARNESS.md) for the protocol as
built). It contains no Sail code and never patches the model: the model is a
black-box oracle, and the submodule pointer is the record of which oracle
produced which vectors.

Python 3, standard library only.

## The pipeline

```
encodings/  ──►  candidate encoding  ─┐   (mutate a seed, ask DIS what it is)
values/     ──►  candidate state  ────┤
                                      ▼
                         core/harness.py  ── one step in the model
                                      │
                                      ├─► exact memory footprint
                                      ├─► register write-set (change-set,
                                      │   completed by a same-value probe)
                                      ▼
                         core/readset.py  ── probe for the register read-set
                                      │      + exhaustive CCR sweep
                                      ├─► self-fuzz: verify the sparseness claim
                                      ▼
                         generate.py     ── screen against the model's own
                                      │      run-time open questions
                                      ▼
                         core/vector.py  ── build the sparse vector
                                      ▼
                         core/emit.py    ── provenance-stamped file
```

| Directory | Purpose |
|---|---|
| `core/` | Harness client, read-set derivation and self-fuzz, vector construction, file emission |
| `encodings/` | The encoding catalogue, harvested from the model's own `dis` |
| `values/` | Boundary-value libraries: integer corners, in-window addresses, extended-precision floating point, functional coverage bins |
| `undefined/` | Which outputs the architecture leaves undefined, and which of the model's own `TODO(hw)` admissions are not covered yet |
| `coverage/` | The work-list of what a tier does and does not reach |

## Invariants no change may break

These are the properties that make a vector's sparseness claim trustworthy.
They are not style preferences.

- **Never sample uniform-random instruction words.** Every candidate comes from
  a catalogue seed, mutated and then re-verified against the model's own
  decoder. The generator holds no opinion about m68k encodings that could be
  wrong independently of the model.
- **Read-sets are mechanically derived, never reasoned about.** The memory
  footprint is exact; register reads come from differential probing; and the
  two places where the behaviourally distinct input space is small enough to
  enumerate — the five condition-code flags, and FPCR's four mode bits plus
  its eight exception enables — are enumerated rather than sampled, because
  sampling both has already been shown to fail silently
  (`docs/DECISIONS.md` §D10).
- **Perturbations within a group must be independent.** Driving narrow fields
  from a per-name offset made `sr.n` and `sr.v` move in lockstep, so `N xor V`
  never changed and every LT and GE vector shipped without its inputs. Anything
  that reintroduces a correlation between two flags reintroduces that bug.
- **Wide elements walk a value ladder *and* are sampled, alternately.** A
  bit-manipulation instruction takes its bit *number* from a register, so a
  perturbation only shows up when the bit it selects happens to be set;
  uniform sampling misses that at a rate that is small per vector and certain
  across a tier. A ladder that takes *every* trial is no better — it shipped a
  `cmp2` whose bounds no ladder value could fall inside. A deterministic
  schedule covers the cases you thought of; random draws cover the ones you
  did not.
- **The ladder is seeded with the bytes the instruction read.** A comparison
  against a bound held in memory is decided by a value no general-purpose list
  can contain — but the instruction loaded it, and the harness says which
  bytes. Taking the probe from the data is what makes `cmp2` and `chk2`
  tractable at all.
- **Every emitted vector passes self-fuzz**, not a sample of them. A failure
  means a probing gap; it is counted and reported, never silently skipped.
- **Over-approximating a read-set is safe; under-approximating is a bug.** A
  listed input that did not matter costs a few bytes. A missing one makes the
  vector fail nondeterministically on a *correct* emulator.
- **Every address stays inside the memory window**, and nothing writes inside
  the exception vector table.
- **A candidate the model calls reserved, or whose outcome depends on one of
  the model's run-time open questions, never enters a normative tier.**
- **Provenance is read from the live repository**, never from configuration,
  so a file cannot claim a model commit it was not generated against.
- **Nothing is dropped in silence.** Every rejected candidate increments a
  named counter that the run prints. Silence about a dropped candidate is
  indistinguishable from coverage.

## Running it

```sh
make harness                                        # the oracle
python3 generator/generate.py --list --cpu 68020 --fpu 68881
python3 generator/generate.py --cpu 68000 -i add --count 8 --out /tmp/out
python3 generator/generate.py --all-machines --count 4 --out vectors/smoke
```

Rebuilding the encoding catalogue (only needed when the model's decoder
changes):

```sh
python3 generator/encodings/extract.py --all
```

## Testing

```sh
python3 -m unittest discover -s generator/core/tests -t .
python3 -m unittest discover -s generator/values/tests -t .
python3 -m unittest discover -s generator/encodings/tests -t .
python3 -m unittest discover -s generator/undefined/tests -t .
```

The tests that need a built harness skip themselves without one and say so.
