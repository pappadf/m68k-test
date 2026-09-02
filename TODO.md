# What is not done

Ordered by what would most improve the vectors, not by effort. Every item here
is a thing the project currently *cannot* claim, stated so that the claims it
does make stay honest.

## The one that matters most

**Nothing here has been compared with real silicon.** The model has not been
validated against hardware, and neither have these vectors. Everything below is
secondary to that. See [hardware/](hardware/).

## Generator

- **Coverage closure.** The tier is "a few vectors per instruction", chosen by
  a sampler, not a minimized set that provably reaches every branch of the
  model. Sail has coverage instrumentation and `sailcov` reads it; the
  machinery to build a coverage-guided closure loop over it is not written.
  Until it is, the honest description of the tier is *broad but not measured*,
  and [generator/coverage/](generator/coverage/) says so.
- **The undefined map is incomplete.** Seven of the model's twenty-two
  `TODO(hw)` admissions in `choices.sail` are marked here, and five more are
  run-time choices the generator screens for instead.
  [generator/undefined/REVIEW.md](generator/undefined/REVIEW.md) lists the rest
  and says, for each, whether it is unreachable today or genuinely unmarked. An
  unmarked one is a vector that may assert a value the architecture does not
  require.
- **Register write-sets are a change-set plus a targeted probe, not a hook.**
  The probe closes the gap for every element a runner randomizes
  (`docs/DECISIONS.md` §D4), which is what makes it sound — but a write hook in
  the model would make it exact rather than argued. That is an upstream change
  to `m68k-sail`, not a change here.
- **Operand selection is a sampler.** Address registers land in the data area
  and data registers come from a corner library, but nothing plans an
  addressing mode deliberately. The drop counters show the cost: a fifth of
  candidates are rejected for landing outside the window or repeating an
  encoding. Directed generation for the modes an emulator is most likely to get
  wrong — memory-indirect, scaled index, predecrement A7 — would be worth more
  than more samples.
- **CAS2 with overlapping operands is never generated**, so the model's
  sequential resolution of an explicitly undefined case is untested rather than
  mismarked. It should be excluded deliberately once the generator can build
  it.

## Format and spec

- **`mmu/` family.** The format supports it and `spec/FORMAT.md` §11 says what
  it would add; nothing is generated. The 68030 and 68040 table searches are
  the largest untested surface in the model.
- **`model-choice/` tier.** Candidates are *detected* — the generator screens
  every one against the model's run-time open questions and against reserved
  encodings — but they are counted and dropped rather than written out to a
  non-normative tier. Everything needed to emit them exists.
- **Asynchronous interrupts are out of scope in v1.** The interrupt pins are
  sampled before the instruction, so a pending level replaces the instruction
  rather than following it, and the format has no way to describe that. It is a
  real limit, not an oversight: a single-instruction vector is the wrong shape
  for it.
- **Bus error (vector 2) is unreachable.** The harness's memory answers every
  address, and a model with no bus cannot invent a bus fault. So the group-0
  frame is exercised only through its address-error path.

## Upstream (m68k-sail)

Nothing here is a defect in the model, and this repository **cannot find one
by construction**: the vectors assert conformance *to* the model, so the model
is the oracle and cannot contradict itself. What follows is friction met while
embedding it, plus the checks that could have surfaced a defect and did not.

Two things would make the model easier to drive from outside, both in
`model/api.sail`'s territory:

- **`todo_halt` prints to stdout from inside `api_step`**
  (`model/step.sail`). `api.sail` is the documented embedding surface, so an
  embedder owns stdout — and the model's text lands in the middle of whatever
  the embedder was writing. Here that was a deadlock: the harness gives the
  model stderr to keep the protocol clean, an unread pipe blocks its writer at
  64 KiB, and a 68020 run sat still for a quarter of an hour. `test/cosim.c`
  upstream would meet the same thing the first time a corpus reached CALLM.
  Printing to stderr, or behind a verbosity bit, would settle it.
- **`api_step` says an exception was taken, not which one.** The comment in
  `api.sail` reasons that nothing a *program* can see says which vector, which
  is true of a program and not of a lockstep harness — the vector number is
  the first thing a differential run wants to compare. This harness derives it
  from the memory footprint (the last four-byte read inside the vector table)
  and can say `EXC unknown`; an `api_get_last_vector` would make it exact.

Worth recording the other direction too: **no upstream patch was needed for
exact memory footprints.** powerpc-sail required a three-call-site Sail change
for the same information; m68k-sail routes every access through two one-byte
functions that bottom out in the Sail runtime's platform seam, so the harness
defines that seam itself and sees every byte (`docs/DECISIONS.md` §D4).

### What was checked, and came back clean

| Check | Result |
|---|---|
| Determinism — 360 candidate steps repeated three times each, on three members | no divergence |
| Decoder against executor — ~39,000 executed words across three members, looking for a word `dis` calls defined that traps as illegal, or the reverse | 3 apparent hits, **all correct architecture**: `bkpt` traps as illegal when nothing acknowledges the breakpoint cycle [PRM 4-56], `movec` with an undefined control-register code likewise [PRM Table 6-3], and `facos` on a 68040 takes the documented unimplemented-instruction path |
| Self-fuzz over a full 68000 generation — 825 candidates | 0 rejections |
| Round-trip of the whole tier, five seeds | 0 failures in ~230,000 executions |

The model's own list of open questions is the `TODO(hw)` entries in
`model/choices.sail` — 38 mentions across `model/` at the pinned commit. Those
are not defects either — they are the places the manuals say "undefined" and
mean it, and they are what hardware has to answer. This project marks seven of
them and screens for five (`generator/undefined/REVIEW.md`).

### What an independent emulator found

The paragraph above was true until someone replayed the tier through a core
that was not this model. Three defects in the model surfaced that way (MOVEM
`(An)+` with An in its own list, a conditional's BSUN accruing the stale
exception byte, FSCALE by a huge negative factor aborting the process), plus
five open questions the model had answered silently rather than as a
`CHOICE_`. All are fixed at the current pin; the CHANGELOG has the list. The
lesson is the one the first sentence of this section already implied: **this
repository cannot find a model defect by construction, so replaying the tier
through an unrelated implementation is not optional** — it is the only check
that can. A lockstep run against MAME/Musashi, which the model's own
CONTRIBUTING asks for, is the standing item.

Still open after that round, because the manuals are silent and no hardware
has been asked:

- **LINK A7, `adda (an)+,an`, the FPCR/FPSR reserved bits, the integer bit of
  a widened NaN** — run-time choices now; a measurement would let one reading
  be normative again.
- **PTEST on a 68040 with translation off** — the MMUSR is marked undefined;
  whether the part searches at all is unmeasured.
- **Divide by zero and the CCR** — whether C is cleared before the trap is
  not something the PRM says; the model leaves the CCR alone and the map marks
  N, Z and V.
- **The 68040 and the FPCP's "invalid" FMOVEM order** — the 6888x manual
  documents what its coprocessor does with a predecrement-order list and a
  control-mode operand; the 040 manual does not mention the case. Both are
  reported as reserved encodings now.

## Generation cost

- **The transcendentals dominate a run.** FSIN, FETOX and the rest are not
  computed by the model, so every candidate is dropped — but each drop still
  costs a decode, a step and a model diagnostic, and there are sixty of them
  per coprocessor-bearing member at a hundred and sixty candidates each. An
  early exit once a mnemonic's drops are entirely `model-stub` would cut a
  full five-member run substantially, at the cost of a rule that has to be
  right about when to give up.

## Harness

- **`accesses` fetch attribution has one documented imprecision.** A data read
  that happens to target the next unfetched instruction word is attributed to
  the fetch (`generator/HARNESS.md` §4). It costs an informative entry and
  never changes a vector's `initial` or `final`, but it is a place where the
  answer is "nearly exact" rather than "exact".
- **No coverage build.** `make harness-cov`, or the equivalent, does not exist,
  which is the reason the coverage closure loop does not either.

## Runner

- **No machine-parsable output mode.** `spec/RUNNING.md` §10 says a runner
  SHOULD offer one; the reference runner does not.
- **No `skip` verdict is ever produced.** The category exists in the report and
  in the exit-status rule, but only a hardware runner has a reason to use it.

## Release engineering

- **The in-tree tier was built from an uncommitted tree** and every file names
  `cbff45a`, the repository's initial commit — which contains a LICENSE and
  nothing else. The claim is false in exactly the way the project forbids for
  the model commit, and the fix is the release order in
  [CONTRIBUTING.md](CONTRIBUTING.md#releasing-a-tier): commit the generator,
  then regenerate, then commit the tier. `emit.provenance` now refuses to
  produce such a file without `--allow-dirty`, so it cannot recur silently.


- **No release packaging.** A `full` tier at SingleStepTests scale would be
  hundreds of megabytes and must ship as release assets, never in git history.
  `.github/scripts/check-large-files.py` enforces the second half of that
  today; the first half is not written.
- **No model-bump job.** CI checks that vectors name the pinned model commit,
  but nothing regenerates a tier against a *new* pointer and shows the diff.
  That job is what would make a model update reviewable rather than a leap.
