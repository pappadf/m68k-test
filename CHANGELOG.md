# Changelog

All notable changes to this project are recorded here. Vector *content* is
versioned separately from the vector *format*: vectors are correctable
artifacts, so a corrected set gets a release and an entry here, not a format
version bump (spec/FORMAT.md §10).

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/).

## [Unreleased]

Everything so far. No tier has been released yet.

### Added

- **Vector format 1.0** — [spec/FORMAT.md](spec/FORMAT.md),
  [spec/RUNNING.md](spec/RUNNING.md), a JSON Schema, and a dependency-free
  structural validator that enforces the rules JSON Schema cannot express.
  Worked examples, including nine deliberately invalid files the validator's
  self-test requires it to reject.
- **The single-step harness** ([harness/](harness/)) — one instruction per
  command over the pinned `m68k-sail` model, with byte-exact memory footprints
  obtained by defining the Sail C runtime's memory seam rather than by patching
  the model.
- **The generator** ([generator/](generator/)) — an encoding catalogue
  harvested from the model's own decoder, boundary-value libraries, read-set
  derivation with mandatory self-fuzz, exhaustive condition-code derivation,
  and screening against the model's run-time open questions.
- **The reference runner** ([runners/reference/](runners/reference/)) — a
  portable C runner needing only zlib, with a model-backed round-trip backend
  and a model-free dry-run backend plus its negative control.
- **A second, independent replayer** in Python
  ([generator/replay.py](generator/replay.py)).
- **The `smoke` tier** — every instruction of all five family members.

### Fixed after the first replay against an independent emulator

An emulator author replayed the smoke tier and a locally generated large tier
through three of their own cores and reported every disagreement they could
not attribute to themselves. Each item below was then checked against the
manuals; the ones that were the model's are fixed at the new `m68k-sail` pin,
the ones that were this project's are fixed here, and the ones the manuals
do not settle are now screened out of the normative tier as model choices.

- **A branch to itself shipped without the flag it depends on.** Read-set
  probing compares only the elements in the watch set, and the watch set was
  the harness change-set: `bvs.s` with displacement −2 branches to itself, so
  the taken path leaves `pc` where it was, `pc` never entered the watch set,
  and the exhaustive flag sweep saw the taken and not-taken outcomes as
  identical. `dbne` with displacement +2 was the same one level over — both
  paths reach the same `pc` and differ only in the count register, which only
  the path the baseline did not take writes. Reproduced at 7 of 48 seeds for
  the branch and 5 of 48 for the loop. Fixed by watching `pc` unconditionally
  and by unioning into the write-set what the flag sweep saw written on the
  other paths, before any read-set is derived. The regenerated tier then
  failed its own round-trip on the FPU's version of the same shape —
  `fbnlt.w` with displacement 0, which reaches the same `pc` either way and
  writes BSUN and IOP only on a NaN — so the FPU condition codes are now
  enumerated too, sixteen combinations, exactly as the CCR's thirty-two are.
- **BCD candidates rarely had BCD operands.** The corner library's
  `BCD_OPERANDS` was never wired in, so ABCD/SBCD/NBCD ran on random bytes,
  which are valid packed BCD less than half the time — and once an invalid
  digit marks the result undefined, such a vector asserts nothing. BCD
  candidates now draw their operands from the library, valid digits most of
  the time and the invalid patterns now and then.
- **Exception frames carried flags the vector called undefined.** CHK traps
  with Z, V and C undefined, the vector said so, and `final.mem` then asserted
  the model's placeholder for them as the CCR byte of the stacked SR. Same for
  every divide by zero. The generator now marks that byte (`mem:…+1`) and
  states the frame around it; the spec says the byte-wise rule; the validator
  enforces it.
- **The divide-by-zero undefined map depended on a random input flag.** The
  overflow rule read the final V, which on a zero divide is the untouched
  input V, so N and Z were marked only when the randomizer had set V, and V
  itself was asserted. Zero divide now has its own entry (N, Z and V).
- **ABCD/SBCD/NBCD with an operand digit above 9 asserted the model's
  extension of the rule.** The instructions are defined over BCD operands
  only. The result and X, Z, C are now marked undefined for such operands,
  from the bytes the step actually read.
- **PTEST on a 68040 with translation disabled asserted an MMUSR the manual
  disowns** ("PTEST results are undefined if the MMU is disabled"). Marked.
- **FMOVECR with a reserved ROM offset, FMOVE to FPCR/FPSR with nonzero
  reserved command-word bits, and FMOVEM with a transfer order that disagrees
  with its addressing mode** decoded as ordinary encodings and shipped as
  normative. The model now reports all three as reserved (`R`), which routes
  them to `model-choice/`. Every FMOVECR vector in the previous smoke tier
  used a reserved offset.
- **Four open questions the manuals do not settle** were asserted as
  normative: what LINK pushes when its register is A7, which value of An
  `adda.l (an)+,an` starts from, whether writes to the FPCR/FPSR reserved bits
  stick, and the integer bit of a NaN widened from single or double. The
  model now implements both readings of each, selectable at run time, and the
  generator screens them out. The 68040's denormalized-operand trap, which the
  model deliberately did not take, is a fifth such choice — and now defaults
  to what the part does.
- **A model crash lost the rest of the invocation.** The harness dying under
  one candidate (FSCALE by −2^40 aborted inside the bignum library) raised a
  fatal error for every mnemonic after it. The candidate is now counted and
  the harness restarted.
- **The randomization envelope put an open question to every FPU vector.**
  Runners randomized the FPCR/FPSR reserved bits, which an implementation
  that masks them on load could never leave "untouched". The envelope now
  holds them at zero, in the spec, the reference runner, the second replayer
  and the generator.
- **"No FPU exception pending" is now a mandated default** in RUNNING.md
  §3.2, which every integrator had to discover for themselves.

Fixed at the new model pin, with a program in `m68k-sail/test/` for each:
MOVEM `(An)+` with An in its own list left the loaded value where the PRM
says the incremented address goes; a conditional instruction that raised
BSUN swept the whole stale exception byte into the accrued byte where the
instruction pages say only IOP is added; FSCALE by a factor below −2^35
killed the model.

### Fixed during development

Recorded because each was found by one of the project's own checks, and each
would otherwise have shipped as vectors that fail a *correct* emulator:

- **Correlated perturbations hid two-flag conditions.** Narrow fields were
  perturbed from `trial + hash(name)`, which made `sr.n` and `sr.v` take the
  same value in every trial. `N xor V` never moved, and 23 LT/GE/HI/LS vectors
  were emitted without listing the flags their condition is computed from.
  Found by the round-trip check at a fresh seed. Fixed by making within-group
  draws independent and by deriving the condition-code read-set exhaustively
  over all 32 flag combinations.
- **`exception.sr_before` was wrong by construction.** It claimed to be the SR
  before the instruction, but an m68k frame carries the SR at the point the
  exception is taken — a `clr.l` that faults on its write has already set Z.
  Found by the structural validator. The field is gone; the frame bytes in
  `final.mem` are the whole truth.
- **Absent elements were reported as written.** The same-value write probe
  forced elements to all-ones and read back zero for registers the machine does
  not have, concluding that every 68000 instruction wrote all eight
  floating-point registers. Fixed by taking the presence set from what the
  harness reports, which is now the single source for it.
- **A model diagnostic desynchronized the protocol.** `todo_halt` prints on
  stdout, in the middle of a response; one such line put the reader a command
  behind for the rest of the session, which killed a whole 68020 run on CALLM.
  The harness now takes stdout for the protocol and gives the model stderr.
- **A bit-select operand was sampled for rather than found.** `bclr d4,(a5)`
  clears bit `d4 mod 8`, so perturbing `d4` only changes anything when the bit
  it selects happens to be set — three times in eight for the byte in
  question. Six random draws missed that about six percent of the time and
  eight self-fuzz trials let a quarter of those through, which over a thousand
  vectors shipped one `bclr` without listing the register its result depends
  on. Found by the round-trip check at a fresh seed. Fixed by walking wide
  elements through a value ladder — 0 through 7 among the rest, so every bit
  number is reachable — and by raising the trial counts.
- **…and then the ladder crowded out the sampling it was meant to supplement.**
  The first version of that fix let the ladder take *every* probe trial, and
  `cmp2.b` — which compares a register against bounds read from memory — then
  shipped without listing the register: the bounds happened to be `0x41` and
  `0xB2`, every ladder value has a low byte outside that range, and so every
  probe produced the same answer. Found by the round-trip check again. The
  ladder now takes every other trial, and self-fuzz uses no ladder at all —
  probing's job is to *find* a dependency, self-fuzz's is to *falsify* the
  answer, and it must therefore look where probing did not.
- **`DIS` answered as a 68000 before the first `STEP`.** The harness has to
  start as some family member and starts as a 68000; `step` resets to the
  requested one, but `dis` does not reset at all. A client that decoded before
  its first step got a 68000's answer, which rejected every 68020 `cmp2`
  candidate as "not that instruction" — and could have labelled a word that
  decodes differently on two members with the wrong one. The harness client now
  resets at construction.
- **A read-modify-write register was reported as untouched.** The write probe
  asked "does this element come back to the value the baseline left in it?",
  which answers the constant-write case and gets the derived-write case exactly
  wrong: a read-modify-write register never comes back to the baseline's
  answer. The 68040's F-line path *clears* FPSR's sticky exception status byte,
  the generator's baseline had FPSR at zero so nothing moved, and every 68040
  vector that took that path told a runner FPSR was untouched — 48 replays per
  seed failed. The probe now asks the exact question instead: force the element
  to a value, and if it no longer holds that value after the step, the
  instruction wrote it. Nothing else can have changed it, so the answer is
  exact rather than probabilistic, and it subsumes both cases.
- **A comparison against a bound went unlisted.** `cmp2.w 0x0(a5),d0` sets C
  when the register is outside a range held in memory, and that range was
  `0x190E`–`0x2275`: seven percent of sixteen-bit values are inside it, so
  twenty-nine perturbations missed the dependency about one time in eight
  hundred and the register its result depends on went unlisted. No
  general-purpose value list can contain `0x190E` — but the instruction *read*
  it, and the harness reports exactly which bytes. The probe ladder is now
  seeded with the bytes the step read. It took three attempts to land. Putting
  the values in the *ladder* was not enough — the ladder is cycled, so each
  element visits a few consecutive rungs and may never reach the one that
  matters; and sorting the values numerically before capping the list threw
  away every longword bound in favour of the byte-sized interpretations that
  happened to be smaller. The values are now ordered widest-and-aligned first,
  and tried in a **dedicated deterministic pass**: every value against every
  candidate element, one at a time. It is the most expensive pass in the
  analysis and the only one that makes bounds comparisons reliable. Found by
  the round-trip check, three times.
- **FPCR was sampled where it should have been enumerated.** Only *one* of the
  four rounding-precision encodings — single — makes `fneg.s` of a denormal
  signal underflow; double and the reserved encoding do not, and no rounding
  mode does, because a negation is exact. A random 32-bit draw lands on it a
  quarter of the time, so twenty-four random self-fuzz trials miss it about
  once in a thousand vectors — which over a tier with a coprocessor is not
  "unlikely", it is "once or twice, silently". Found by the round-trip check.
  Fixed by enumerating FPCR's sixteen mode combinations and its eight
  exception enables, exactly as the condition codes already were: **where the
  behaviourally distinct space is small, enumerate it.**
- **The reference runner dropped the window fill seed when copying state.**
  The harness backend names the seed rather than shipping 64 KiB of hex, so a
  dropped seed meant the model ran against a *different window* from the one
  the runner then compared against. It showed as a single wrong byte in one
  MOVEM vector — the one byte the instruction wrote whose value differed
  between the two windows — and as nothing at all anywhere else. Found by the
  second replayer disagreeing with the first, which is exactly what having two
  is for.
- **The harness died mid-run on an out-of-range address.** `RESET` clears
  memory, and clearing all 16 MiB per command was three times the cost of the
  model it exists to drive; tracking the span anything had touched fixed that
  and introduced a worse bug, because an 020+ can drive all 32 address lines
  and a candidate with a random address register does. The unclamped span made
  the next `RESET` memset four gigabytes from a 16 MiB buffer. Clamped, with a
  regression test that drives an access to `0xFFFFFFF0` and requires it to be
  *reported* — which is how the generator knows to drop the candidate — rather
  than survived silently.
- **The generator deadlocked against its own harness.** The harness gives the
  model stderr so a diagnostic cannot land inside a protocol response; the
  model prints one per unimplemented instruction it is asked to execute, and a
  run asks for a great many — CALLM, RTM and the 6888x transcendentals are a
  hundred and sixty candidates each. An unread pipe holds 64 KiB and then
  blocks its writer, and a harness blocked writing to stderr never answers the
  `STEP` the generator is waiting for. Both processes then slept forever using
  no CPU, which looks exactly like slow progress — a 68020 run sat that way for
  a quarter of an hour before the flat CPU time gave it away. The client now
  drains stderr on a thread into a bounded buffer, which also puts the model's
  last words into the error message when it does exit.
- **`flags.stopped` was always false.** It was read from `api_step`'s return
  value, but a STOP instruction executes normally and the stopped state is only
  reported by the *next* step. Now read from the processing state the step left
  behind.
