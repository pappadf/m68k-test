# Runner conformance requirements

**Format version 1.0. Status: normative.**

This document defines what a conforming m68k-test vector runner MUST, SHOULD
and MAY do. The file format itself is specified in [FORMAT.md](FORMAT.md).
The reference runner (`/runners/reference/`) is the executable definition of
this document: where the two disagree, the reference runner's behavior governs
and the prose is fixed.

The key words **MUST**, **MUST NOT**, **REQUIRED**, **SHALL**, **SHALL NOT**,
**SHOULD**, **SHOULD NOT**, **RECOMMENDED**, **MAY** and **OPTIONAL** are to
be interpreted as described in **RFC 2119**.

A "runner" is any program that replays vectors against an implementation under
test (IUT) — a software emulator, the m68k-sail model itself, or a bare-metal
harness on real 68000-family silicon.

---

## 1. What the vectors assert

Vectors assert **conformance to the m68k-sail model**, not to silicon. That
model has not been validated against real 68000-family hardware. A runner MUST
NOT present a vector failure as proof of an emulator bug without
qualification; it is a disagreement with the model at the recorded
`provenance.model.commit`, under the readings recorded in
`provenance.choices`.

---

## 2. The replay procedure

For each vector, a conforming runner MUST perform the following, in order.

1. **Reject unsupported versions.** If the file's top-level `format` has a
   MAJOR version the runner does not implement, refuse the file with a
   diagnostic naming the version. Accept a higher MINOR of a MAJOR it
   implements, ignoring unrecognized keys.
2. **Select the family member.** Configure the IUT as
   `provenance.machine.cpu` with `provenance.machine.fpu`. A runner that
   cannot MUST report the file as `unsupported`, never as passed. This step
   has no counterpart in a single-core suite and it comes first because
   everything after it depends on which machine is being tested.
3. **Establish a base state.** Set every architected element either to its
   value in `initial`, or — if unlisted — to a randomized value drawn from the
   envelope (§3), or to the mandated default for an envelope-excluded element
   (§3.2). `sr`'s system byte MUST be taken from `initial.sr`, which is always
   present.
4. **Place memory.** Apply every `initial.mem` entry, then randomized window
   bytes where permitted (§3.3).
5. **Place the instruction.** Write the bytes of `opcode`, in order, at
   `initial.pc`. REQUIRED; see §4.
6. **Point the machine at `pc`.** Arrange for the next instruction executed to
   be the one at `initial.pc`.
7. **Execute exactly one instruction**, including exception delivery if it
   traps. The runner MUST NOT execute a second instruction, and MUST NOT
   execute the handler at the exception vector.
8. **Compare** every element of architected state and every byte of the test
   memory window against the three output categories (§5).
9. **Report** the result (§9).

A runner MUST NOT allow state to leak between vectors. Either reset all state
between vectors, or set every element explicitly on every replay.

A runner MUST hold the interrupt inputs inactive for the duration of a replay.
The m68k samples the interrupt pins between instructions, so a level asserted
during a replay does not merely add an exception — it *replaces* the
instruction under test.

---

## 3. The randomization envelope

A conforming runner **MAY** set any architected element not listed in
`initial` to any value **within the envelope for the vector's family**,
freshly on every replay, and **MAY** replay a vector as many times as it
likes. Randomizing is **RECOMMENDED**: it is what turns the sparseness claim
(FORMAT.md §6.1) from a promise into a test, and the randomized values double
as a free write-set check, since after execution every unlisted element MUST
still hold its randomized value.

A runner that randomizes **MUST** log the seed it used and **MUST** be able to
reproduce an identical run from that seed (§8).

The envelope is defined **per vector family**, not globally. The family is the
tier: `smoke/` and `full/` are the **core** family; `mmu/` is the **mmu**
family; `model-choice/` uses the envelope of whichever family the vector would
otherwise belong to.

### 3.1 Core family — freely randomizable

| Element | Notes |
|---|---|
| `d0` – `d7` | Any 32-bit value. |
| `a0` – `a6` | Any 32-bit value. An unlisted address register is one the instruction does not use; if it used it, it would be listed. |
| `usp`, `isp`, `msp` | Same. A vector that pushes anything lists the stack pointer it pushed through. |
| `sr.x`, `sr.n`, `sr.z`, `sr.v`, `sr.c` | Per flag, independently; unlisted flags only. |
| `fp0` – `fp7` | Any 80-bit pattern, **including the ones no IEEE format has**: unnormalized values, pseudo-denormals, pseudo-infinities and pseudo-NaNs. An FP register is not interpreted until an instruction reads it, and an implementation that stores extended values as doubles fails here and nowhere else. |
| `fpcr`, `fpsr`, `fpiar` | Per register, **with the reserved bits held at zero**: FPCR bits 31–16 and 3–0, FPSR bits 31–28 and 2–0 MUST NOT be set by a randomizer [PRM 1.2.2, 1.2.3]. The manuals say two things about whether a write to those bits sticks, and the model makes that selectable (`CHOICE_fp_ctrl_reserved_bits_ignored`); an envelope that set them would put that open question to every FPU vector, and an implementation that masks them on load would fail the untouched rule on a register the instruction never looked at. Note that FPCR's rounding and precision fields change the *result*, not merely a status bit, so a correct generator lists FPCR on every instruction that consults it; randomizing it is the most likely place for a read-set bug to be caught. |
| `sfc`, `dfc` | Read only by MOVES and MOVEC. With no MMU the function-code spaces alias, so a random value changes nothing an instruction can compute — but it is architectural input and is randomizable rather than pinned. |
| Window memory | Per §3.3. |

### 3.2 Core family — excluded, with mandated defaults

The following MUST NOT be randomized. If the vector does not list them, the
runner MUST set them to the default below. Defaults are mandated rather than
left to the runner because "hold at a harmless value" is not reproducible, and
because every one of these silently changes what the instruction does.

| Element | Default when unlisted | Why excluded |
|---|---|---|
| `pc` | — (always listed) | The address of the instruction. |
| `sr.t`, `sr.s`, `sr.m`, `sr.i` | — (always listed) | Trace turns every vector into a trace-exception vector; supervisor decides whether a privileged instruction executes or traps; the master bit decides *which* stack pointer A7 is; the interrupt mask decides whether a pending level is taken. None of these changes an instruction's inputs — they change what the instruction is. |
| `vbr` | `0x00000000` | Relocates the entire exception vector table. A 68000 has no VBR at all, so zero is the only value the whole family shares. |
| `cacr`, `caar` | `0x00000000` | Cache control. The model has no cache contents; a hardware runner must not have caches enabled under it either, and "off" is the only reproducible setting. |
| `tc030`, `crp030h/l`, `srp030h/l`, `tt0`, `tt1`, `mmusr030` | `0x00000000` | `TC[E] = 1` turns translation on. Every address in a core vector is then a logical address through a table the vector never described. |
| `tc040`, `urp`, `srp`, `itt0`, `itt1`, `dtt0`, `dtt1`, `mmusr040` | `0x00000000` | Same, for the 040. |
| `pstate` | normal | An input of "stopped" or "halted" is not a machine that executes an instruction (FORMAT.md §3.4). |
| `rsto` | `0x00000000` | An output, not an input. |
| interrupt request level | 0 (no request) | See §2. |
| FPU exception pending | none | A 6888x or 68040 FPU remembers an exception the *previous* instruction raised and reports it as a pre-instruction exception when the next FPU instruction starts [FPU 6.1.1, UM040 9.7]. The vocabulary has no element for that state, so no vector ever describes one: an implementation MUST start every replay with nothing pending. In particular, an FPSR exception-status bit that is set in `initial` with its FPCR enable also set does **not** constitute a pending exception — "a user write operation to the FPSR, which sets a bit in the EXC byte, does not cause an exception to be taken" [UM040 9.7] — and the instruction under test traps only on exceptions it raises itself. |
| Memory outside the window | untouched | A hardware runner's own code and stack live there. |

### 3.3 Core family — memory randomization

Within the window declared by `provenance.mem_window`, a runner MAY set any
byte to a random value **except**:

- bytes covered by an `initial.mem` entry, and
- the bytes `[pc, pc + len(opcode))` holding the instruction.

Byte-granular randomization is permitted in the core family because
translation is off: there is no descriptor or table-search machinery to
disturb. Randomized bytes are then subject to the untouched rule (§5): any
byte not covered by `final.mem` and not named in `undefined` MUST still hold
its randomized value after the step.

Randomizing the exception vector table (`0x00000000`–`0x000003FF`) is
permitted and is **RECOMMENDED**: a vector that takes an exception lists the
four bytes of its own vector as an `initial.mem` entry, so randomizing the
other 255 entries proves the implementation read the right one.

A runner MUST NOT randomize memory outside the window, and MUST NOT require
memory outside the window to be readable.

### 3.4 The `mmu/` family

For `mmu/`-family vectors the envelope is narrower, because the translation
state *is* the input under test:

- Both MMU register files are **listed input** and MUST NOT be randomized.
- Memory randomization is **page-granular, not byte-granular**: a runner MUST
  NOT randomize any byte inside a physical page the vector touches. A page is
  touched if it contains any `initial.mem` or `final.mem` byte, any address
  named in `accesses`, the instruction at `pc`, or any part of a translation
  table the vector's root pointers locate.
- Everything in §3.1 that is not translation state remains freely
  randomizable.

### 3.5 On real hardware

On real silicon the envelope shrinks further: some state has privileged side
effects and some cannot be pinned at all. A hardware runner documents its own
subset in `/hardware/`. This is a documentation concern, **not** a format
change: a runner that randomizes less is still conforming, because
randomization is MAY, not MUST.

---

## 4. Placing the instruction is the runner's job

The instruction's bytes are **not** carried in `initial.mem`. A conforming
runner **MUST** write them at `initial.pc` before executing (FORMAT.md §5).

A runner **MUST NOT** inject the instruction into a decode latch while leaving
memory unchanged. The 68000's and 68010's group-0 stack frame carries the
instruction register, so an IUT that never fetched the word cannot build the
right frame after an address error.

A runner **MUST NOT** treat the instruction fetch as a checkable memory
access. `accesses` never lists it, and an IUT with a prefetch queue — which
every real 68000 has — is still conforming.

---

## 5. The three output categories

For each element of architected state and each byte of the window, after
executing the instruction, exactly one of the following applies. A conforming
runner **MUST** implement all three.

1. **Specified** — listed in `final` with a value. The runner **MUST** verify
   that it equals that value.
2. **Untouched** — listed in neither `final` nor `undefined`. The runner
   **MUST** verify that it equals whatever value it held immediately before
   execution, including a runner-randomized value.
3. **Clobbered-undefined** — listed in `undefined`. The runner **MUST NOT**
   check its value and **MUST NOT** assume it is unchanged. It **MUST NOT**
   report a difference there as a failure, and **SHOULD NOT** report it at all
   except under an explicit diagnostic mode.

Category 2 is not optional. A runner that checks only the elements named in
`final` is **not conforming**: verifying that nothing else moved is half the
value of the suite, and it is the half that catches spurious writes.

Comparison granularity **MUST** follow the vocabulary. `sr` is compared field
by field, `d`/`a`/`fp` element by element, and memory byte by byte. A runner
**MUST NOT** compare the whole SR word against a vector that specifies only
some of its fields — the unlisted flags are category 2 and, under
randomization, are not zero.

**X and C are separate.** A runner that maps both onto one host flag, or that
compares them together, will pass most of the suite and miss the one class of
bug these vectors are best at finding (FORMAT.md §3.2).

A runner **MUST** treat state it cannot observe in its IUT as a hard error,
not as a pass. If an emulator has no RSTO pulse counter, a vector that
specifies `rsto` cannot be run and **MUST** be reported as `unsupported`.

---

## 6. Exception outcomes

A vector whose `exception` field is non-null describes a trap as a normal
outcome.

- The runner **MUST** treat it as an ordinary state comparison. `final.pc`,
  the stack pointer, `final.sr` and the frame bytes in `final.mem` are
  compared exactly like any other output.
- The runner **MUST NOT** implement a separate "exception expected" code path,
  and **MUST NOT** require the IUT to signal the exception out of band.
- The runner **MUST NOT** execute the handler at the exception vector, and
  **MUST NOT** require memory at that address to be initialized.
- The runner **SHOULD** use the `exception` object only for reporting and
  filtering. It is redundant with `final` (FORMAT.md §4.6).
- A vector with `"exception": null` asserts that **no** exception was taken. A
  runner **MUST** fail the vector if its IUT took one, even if the final state
  otherwise matches.

**The stack frame is bytes in memory, and that is the whole of it.** The
family builds eleven frame formats across five members; the vector states the
bytes the model wrote and where. A runner compares them like any other memory.
It **MUST NOT** try to parse the frame and compare it field by field: a runner
that did would be reimplementing `exceptions.sail`, and would then be able to
disagree with the vector about a frame both of them got right.

### 6.1 The cold-ATC rule for `mmu/` vectors

The model has no address translation cache: it walks the tables afresh on
every access and rewrites the used and modified bits every time. Real 68030
and 68040 silicon consults its ATC. For a single instruction the two agree
**only from a cold ATC**.

A runner executing `mmu/`-family vectors on real silicon **MUST** flush the
entire ATC (`pflusha`, or `cinv`/`cpusha` as the member requires) immediately
before every such vector. Software runners whose IUT has no ATC, or whose ATC
is coherent by construction, need do nothing.

A runner **MUST NOT** apply this rule by skipping `mmu/` vectors silently; an
inability to flush **MUST** be reported as `unsupported`.

---

## 7. `flags.stopped` and `flags.halted`

- `flags.stopped` means the vector ends with the processor waiting for an
  interrupt. Software runners **SHOULD** run these normally. A runner **MUST
  NOT** deliver an interrupt to wake it: the vector's claim ends with the
  stopped state.
- `flags.halted` means the vector ends with the processor halted by a double
  bus fault. A hardware runner **MUST** either reset the machine and re-enter
  its supervisor before the next vector, or report these as `skip` — never as
  `pass`.
- A runner **MUST** ignore `flags` members it does not recognize. `flags` is
  the format's extension point; an unknown flag is not an error.

---

## 8. `model-choice/` is not conformance

A conforming runner **MUST NOT** treat the result of a vector from a file with
`provenance.normative == false` as a conformance pass or failure.

- Such results **MUST** be reported in a separate, clearly labelled category —
  the reference runner calls it `informative`.
- They **MUST NOT** contribute to the process exit status.
- A runner **SHOULD** still run them and report agreement or disagreement,
  because the disagreements are exactly the interesting data: they are places
  where the model made a choice the manuals did not require, and where a real
  68000 is the only authority.

A runner **MUST** determine normativity from `provenance.normative`, not from
the directory name. The directory name is a convention; the header is the
contract.

`provenance.choices` records which reading the file was generated under. A
runner **SHOULD** report it alongside `model.commit` on a failure, because a
disagreement about a choice is a different conversation from a disagreement
about an instruction.

---

## 9. Seeds, replays and reproducibility

- A runner that randomizes **MUST** accept a seed and **MUST** log the seed it
  used, whether supplied or self-chosen.
- Given the same seed, file, replay count and IUT, a runner **MUST** produce
  identical results. There is no permitted source of nondeterminism.
- A runner **SHOULD** accept a replay count *N* and **SHOULD** default to
  *N* > 1. Each replay **MUST** draw fresh envelope values.
- The seed **MUST** appear in the failure output for every failing vector,
  with the replay index, so a single failing replay can be reproduced in
  isolation.
- A runner **SHOULD** derive per-vector randomization from a stream that is a
  function of (seed, vector index, replay index) only, so a failing replay can
  be reproduced without re-running the vectors before it.

---

## 10. Report format

A conforming runner **MUST** report, per vector, a verdict and, for a failure,
**the first differing state element**: its name, the expected value and the
observed value.

- Element names in reports **MUST** use the flat vocabulary of FORMAT.md §3.1
  (`d5`, `sr.c`, `usp`, `mem:0x00002000+4`). Runner-invented names defeat the
  purpose.
- "First" **MUST** be deterministic: the order of the flat-name table in
  FORMAT.md §3.1, with memory last and ascending by address. Two runs of the
  same failure must name the same element.
- Values **MUST** be printed in the format's own hex encoding, zero-padded to
  the element's width.
- A runner **SHOULD** additionally report the total number of differing
  elements, so a user can tell a single wrong flag from wholesale divergence.
- A runner **SHOULD** report `name`, `opcode` and `asm` from the vector, and
  the file's `provenance.model.commit` and `provenance.machine`, so a bug
  report identifies which model revision and which family member is being
  disagreed with.
- A runner **MUST** distinguish these verdicts: `pass`, `fail`, `skip` (a
  vector the runner chose not to run), `unsupported` (a vector the runner
  cannot run — a family member it does not implement, or state it does not
  have), and `informative` (a `model-choice/` vector, §8).
- The process exit status **MUST** be non-zero if any verdict is `fail` or
  `unsupported`, and zero if every verdict is `pass`, `skip` or `informative`.
- A runner **SHOULD** offer a machine-parsable output mode.

---

## 11. Conformance checklist

**Loading**

- [ ] Accept `.json.gz` and, SHOULD, plain `.json`.
- [ ] Reject an unimplemented `format` MAJOR, with a diagnostic.
- [ ] Accept a higher MINOR and ignore unrecognized keys.
- [ ] Accept lower-case hex and ignore `_` separators inside hex strings.
- [ ] Read `provenance.mem_window` and use it — do not hard-code it.
- [ ] Read `provenance.machine` and configure the IUT, or report `unsupported`.
- [ ] Read `provenance.normative` and route non-normative files to
      `informative`.

**Setup, per replay**

- [ ] Set every element listed in `initial`.
- [ ] Set every envelope-excluded element to its mandated default when
      unlisted (§3.2).
- [ ] Randomize unlisted, freely-randomizable state (SHOULD) from a seeded,
      reproducible stream.
- [ ] Apply `initial.mem`.
- [ ] Write the `opcode` bytes at `initial.pc`.
- [ ] Point the machine at `initial.pc`.
- [ ] Map `usp`/`isp`/`msp` onto the IUT's A7 correctly for the vector's
      `sr.s` and `sr.m`.
- [ ] Hold the interrupt inputs inactive.

**Execution**

- [ ] Execute exactly one instruction, including exception delivery.
- [ ] Do not execute the exception handler.

**Comparison**

- [ ] Category 1: every element in `final` equals its stated value.
- [ ] Category 2: every other element, and every window byte, unchanged.
- [ ] Category 3: every element in `undefined` neither checked nor assumed.
- [ ] Compare `sr` field by field, never as a whole word.
- [ ] Compare `sr.x` and `sr.c` separately.
- [ ] Compare `final.pc` against the IUT's post-step program counter.
- [ ] Treat a non-null `exception` as ordinary state comparison, and a null
      one as an assertion that no exception occurred.
- [ ] Compare exception stack frames as memory bytes, not as parsed fields.
- [ ] Report state the IUT cannot represent as `unsupported`, never `pass`.

**`mmu/` only**

- [ ] Do not randomize translation state.
- [ ] Randomize memory page-granularly, never inside a touched page.
- [ ] On real silicon, flush the ATC before every vector.

**Reporting**

- [ ] Per-vector verdict from {`pass`, `fail`, `skip`, `unsupported`,
      `informative`}.
- [ ] On failure: first differing element by the canonical ordering, with its
      flat name, expected value and observed value.
- [ ] Log the seed and the replay index.
- [ ] Exit non-zero iff any `fail` or `unsupported`.
- [ ] Never let a `model-choice/` result affect the exit status.
