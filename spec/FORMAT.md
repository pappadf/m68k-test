# m68k-test vector format specification

**Format version 1.0. Status: normative.**

This document specifies the on-disk format of m68k-test vector files.
Runner-side semantics — the three output categories, the randomization
envelope, conformance requirements — live in [RUNNING.md](RUNNING.md). The
machine-readable schema is [vector.schema.json](vector.schema.json); a
dependency-free structural validator is [validate.py](validate.py), which
implements every rule in this document, including the ones JSON Schema cannot
express. Worked examples — valid files and deliberately invalid ones — are in
[examples/](examples/); `python3 spec/validate.py --selftest` checks that the
validator accepts and rejects them correctly. Where this prose is ambiguous,
the behavior of the reference runner (`/runners/reference/`) governs, and the
ambiguity must then be fixed here.

The format stays deliberately close to the SingleStepTests JSON shape —
per-instruction files, `initial`/`final` state objects — because emulator
authors already have loaders and mental models for it, and because
SingleStepTests' own 68000 sets are the closest thing this project has to a
predecessor.

The canonical vocabulary (JSON keys, flat element names, bit tables) is fixed
by [`/docs/DECISIONS.md`](../docs/DECISIONS.md) §3 and reproduced here for
convenience. Where the two ever disagree, DECISIONS.md §3 wins and this file
is the bug.

Every claim about family behavior in this document was verified against
m68k-sail commit `0b5a0b240f60f6a91e4dcceaeb9bd6a71ac51ae6`
(`model/state.sail`, `model/mem.sail`, `model/step.sail`,
`model/exceptions.sail`, `model/api.sail`, `model/choices.sail`).

---

## 1. File organization

### 1.1 One file per instruction, per family member

A vector file holds the vectors for exactly one **instruction** on exactly one
**family member**. The instruction is named by the mnemonic the model's own
renderer produces, with the *operand size* suffix removed:

| Suffix | Merged into the base file? |
|---|---|
| `.b`, `.w`, `.l` operand size | **yes** — size is a field of the encoding |
| `.s`, `.x`, `.p`, `.d` FPU and branch-displacement sizes | **yes**, same reason |
| the condition field of `Bcc`, `DBcc`, `Scc`, `TRAPcc`, `FBcc` | **no** — `beq` and `bne` are separate files |

So `add.json.gz` carries `add.b`, `add.w` and `add.l` vectors, but `beq`,
`bne`, `bhi` and the other thirteen conditions each get their own file. The
first rule follows powerpc-test's: a suffix that comes from a *field* of the
encoding is not a different operation. The second departs from it, because
the model renders each condition as its own mnemonic and because a consumer
looking for "the BEQ tests" expects a file named for BEQ.

**Family member.** The same operation word is a different instruction — or no
instruction at all — on a different member of the family, so a tier is a tree
of per-member directories and every file states its machine in provenance:

```
vectors/smoke/68000/add.json.gz
vectors/smoke/68020/add.json.gz
```

`provenance.machine.cpu` and `provenance.machine.fpu` are REQUIRED and name
the member the vectors were generated for. A runner MUST configure its
implementation as that member before replaying, and MUST report the file as
`unsupported` rather than failing it if it cannot.

### 1.2 Filename escaping

The file name is the base mnemonic, escaped, plus `.json.gz`:

- Every character outside `[a-z0-9]` MUST be escaped: `.` as `_dot`, anything
  else as `_x<two lower-case hex digits>`.
- No mnemonic in the family's *normative* set needs escaping — they are all
  `[a-z0-9]+`. The rule exists anyway so that a mnemonic set which grows a
  punctuation character produces a rejected file name rather than a
  surprising one.
- The renderer produces bracketed names such as `fgen[0x05]` for coprocessor
  opmodes the manuals leave unspecified. Those are not instructions; they are
  how the model names an undefined encoding, and they are non-normative by
  construction (§9).

Consumers MUST NOT infer the mnemonic from the file name; the authoritative
mnemonic is `provenance.instruction`.

### 1.3 Top-level structure

Each file is a **single JSON object**, not a bare array — header and vectors
travel together, so a file can never be separated from its provenance:

```json
{
  "format": "1.0",
  "provenance": { ... },
  "vectors": [ ... ]
}
```

`format`, `provenance` and `vectors` are all REQUIRED, and no other top-level
key is permitted (§10 governs how that changes across versions).

### 1.4 Encoding and packaging

- UTF-8 with **no** byte-order mark. In practice the format is pure ASCII.
- Line endings MUST be LF (`0x0A`); the file MUST end with a single LF.
- Released files MUST be gzip-compressed at level 9 and use the `.json.gz`
  extension. Uncompressed `.json` is permitted for hand-written vectors and
  tooling input; a conforming runner SHOULD accept both.
- Emitters SHOULD lay the file out as the `format` and `provenance` keys
  pretty-printed, then `"vectors": [`, then **one vector object per line**,
  compactly encoded. Not required for correctness; it is what makes CI's
  model-bump `zdiff` readable and keeps a multi-megabyte file greppable.
- No trailing whitespace on any line.

### 1.5 Tiers

```
vectors/
├── smoke/            # small, in-tree; CI replays it
├── full/             # SingleStepTests scale; GitHub Releases only
├── mmu/              # the 030 and 040 table searches; later milestone
└── model-choice/     # NON-NORMATIVE (§9); informative only
```

`provenance.tier` MUST equal the top directory name. Only `smoke/` is
committed to git.

---

## 2. Value encoding

All scalar state values are **hexadecimal strings**. JSON numbers are not used
for state: an 80-bit extended float has no JSON number that survives a
round-trip, and neither does a 32-bit register in a reader that uses doubles.

Emitted values MUST satisfy all of:

1. Prefix `0x` exactly, lower-case `x`.
2. Hex digits **upper-case** `0-9A-F`.
3. Zero-padded to the element's full width in hex digits, `ceil(bits / 4)`. A
   32-bit register is 8 digits (`"0x0000000C"`, never `"0xC"`); an 80-bit FP
   register is 20; a 1-bit condition-code flag is 1; the 3-bit interrupt mask
   is 1.
4. No underscores and no other separators.
5. Within the field's range: a 3-bit field is 1 digit but MUST NOT exceed
   `0x7`.

Readers MUST be more tolerant than writers: a conforming reader MUST accept
lower-case hex digits and MUST accept `_` as an ignorable separator anywhere
after the `0x` prefix. Readers MUST NOT accept a missing `0x`, a value wider
than the element, or a value out of the field's range.

**Byte strings** — `opcode` and `mem[].bytes` — are the exception to the `0x`
rule: a bare even-length run of upper-case hex digit pairs, one pair per byte,
in ascending address order. `"DEADBEEF"` is four bytes with `0xDE` at the
lowest address. Same reader tolerances apply.

Booleans (the `flags` members, `provenance.normative`) are JSON booleans.

---

## 3. The state-element table

`initial` and `final` are objects drawn from the closed vocabulary below.
**No other key is permitted in a state object**, and the schema enforces it —
a typo such as `"d3"` at the top level, or `"sr": {"carry": ...}`, is a
validation error rather than a silently ignored input.

| Key | Shape | Width | Model source | Semantics |
|---|---|---|---|---|
| `pc` | hex string | 32 | `PC` | Program counter. **REQUIRED in both `initial` and `final`** (§4.2). |
| `sr` | object, named fields | — | `sr_get`/`sr_set` | Status register **by field**; see §3.2. REQUIRED in `initial`. |
| `d` | object, keys `"0"`–`"7"` | 32 | `Dreg` | Data registers. |
| `a` | object, keys `"0"`–`"6"` | 32 | `areg_read` | Address registers. **A7 is not here** — see §3.3. |
| `usp`, `isp`, `msp` | hex string | 32 | `USP`, `ISP`, `MSP` | The three stack pointers. `msp` exists on the 68020 and later. |
| `vbr` | hex string | 32 | `VBR` | Vector base register, 68010+. Core family: held at 0 (§7.3). |
| `sfc`, `dfc` | hex string | 3 | `SFC`, `DFC` | Source/destination function code, 68010+; read by MOVES. |
| `cacr`, `caar` | hex string | 32 | `CACR`, `CAAR` | Cache control, 68020+. Core family: held at 0. |
| `fp` | object, keys `"0"`–`"7"` | 80 | `FPreg` | Floating-point data registers, as the **extended-format image**: sign and 15-bit exponent in the top 16 bits, then the 64-bit mantissa including its explicit integer bit [FPU Table 3-3]. Never a JSON number. |
| `fpcr`, `fpsr`, `fpiar` | hex string | 32 | `FPCR`, `FPSR`, `FPIAR` | FPU control, status and instruction address. |
| `tc030`, `crp030h`, `crp030l`, `srp030h`, `srp030l`, `tt0`, `tt1` | hex string | 32 | 68030 PMMU | Present on the 68030 only. `crp`/`srp` are 64-bit and are split into two halves because that is how the model's api names them. |
| `mmusr030` | hex string | 16 | `MMUSR_030` | |
| `tc040` | hex string | 16 | `TC_040` | Present on the 68040 only. |
| `urp`, `srp`, `itt0`, `itt1`, `dtt0`, `dtt1`, `mmusr040` | hex string | 32 | 68040 MMU | |
| `pstate` | hex string | 2 | `PROC_STATE` | 0 normal, 1 stopped, 2 halted. **`final` only** — see §3.4. |
| `rsto` | hex string | 32 | `RESET_OUT` | How many times the RESET instruction has pulsed the RSTO pin. **`final` only** — see §3.4. |
| `mem` | array of `{"addr": hex32, "bytes": hex}` | — | flat physical memory | Byte-granular, **physical** addresses. See §3.5. |

An element the machine does not have MUST NOT appear. A 68000 has no `vbr`,
no `msp`, no `sfc`/`dfc`, no `cacr`/`caar`; a machine with `fpu: "none"` has
no `fp`, `fpcr`, `fpsr` or `fpiar`; the two MMU register sets are exclusive.

### 3.1 Flat element names

`reads`, `writes` and `undefined` name state elements with a flat vocabulary:

```
pc
sr.t  sr.s  sr.m  sr.i  sr.x  sr.n  sr.z  sr.v  sr.c
d0 … d7               a0 … a6            usp  isp  msp
vbr  cacr  caar  sfc  dfc
fp0 … fp7             fpcr  fpsr  fpiar
tc030  crp030h  crp030l  srp030h  srp030l  tt0  tt1  mmusr030
tc040  urp  srp  itt0  itt1  dtt0  dtt1  mmusr040
pstate  rsto
mem:0xADDR+N          (N = width in bytes, decimal)
```

`mem:0xADDR+N` names a byte range: `0xADDR` is an 8-digit upper-case hex
address with the `0x` prefix, `N` is a decimal byte count ≥ 1 — e.g.
`mem:0x00002000+4`. This is the only flat name that carries a parameter.

The list is closed and **ordered**. A name not in it is a validation error,
and the order above is the order a runner reports the first differing element
in (RUNNING.md §10).

### 3.2 The status register, by field

Splitting SR is the same decision powerpc-test took for XER and FPSCR, and
for the same reason: sparseness is the value proposition, so the finer the
granularity the more state a runner may randomize. Here the split is not
arbitrary — it falls exactly on the architectural line between the user byte
(the condition codes, ordinary data-dependent outputs) and the system byte
(privilege, trace and interrupt mask, which change what an instruction *means*
rather than what it computes).

| Name | SR bits | Width | Meaning |
|---|---|---|---|
| `sr.t` | 15..14 | 2 | Trace. A 68000 has T1 only (bit 15); T0 arrived with the 68020 [UM020 2.2]. |
| `sr.s` | 13 | 1 | Supervisor. |
| `sr.m` | 12 | 1 | Master/interrupt state, 68020+. Absent on the 68000/010. |
| `sr.i` | 10..8 | 3 | Interrupt priority mask. |
| `sr.x` | 4 | 1 | Extend. |
| `sr.n` | 3 | 1 | Negative. |
| `sr.z` | 2 | 1 | Zero. |
| `sr.v` | 1 | 1 | Overflow. |
| `sr.c` | 0 | 1 | Carry. |

SR bits 11 and 7..5 are unimplemented on every family member and are never
listed. `initial.sr` MUST contain `t`, `s`, `m` (where the member has it) and
`i` — the system byte is never randomizable (§7.3) and never inferred.

**X and C are separate elements and MUST be compared separately.** They agree
on most instructions and differ on several — a shift by zero clears C and
leaves X alone; the arithmetic instructions set both, the logicals neither.
An emulator that aliases them passes almost everything else in the suite.

### 3.3 A7 is not an element

The A7 encoding is not storage of its own: it names whichever of USP, ISP and
MSP the `S` and `M` bits select [UM020 2.2]. The vocabulary therefore has
`usp`, `isp` and `msp` and no `a7`, exactly as the PowerPC format has `fprf`
and no `fpcc`. Naming both would give a vector two ways to state one fact and
two ways to disagree with itself.

A runner maps the vector's three stack pointers onto its own representation
and MUST get the aliasing right: with `sr.s = 1` and `sr.m = 0` a push through
A7 moves `isp`, not `usp`.

### 3.4 `pstate` and `rsto` are outputs

Both are `final`-only, and both are **REQUIRED to be absent from `initial`**.

- `pstate` is the processing state. A stopped or halted processor does not
  execute an instruction, so "normal" is the only input value there is; a
  vector that *ends* stopped (`stop`) or halted (a double bus fault) says so
  in `final`.
- `rsto` counts RSTO pin pulses since reset. It is how the RESET instruction's
  only architectural effect is observable at all. A runner whose
  implementation has no such counter MUST report a vector that lists it as
  `unsupported`, never as a pass (RUNNING.md §5).

### 3.5 Memory

`mem` is an array of `{"addr", "bytes"}` entries.

- `addr` is a **physical** address. In the core family the MMU is disabled
  (§7.3), so logical and physical addresses coincide.
- `bytes` is byte-granular with no alignment or length requirement beyond
  being a non-empty even-length hex string.
- Entries within one `mem` array MUST NOT overlap. They SHOULD be sorted by
  ascending `addr`; readers MUST NOT rely on the ordering.
- Every byte of every `initial.mem` and `final.mem` entry MUST lie inside the
  test memory window (§7).
- `initial.mem` MUST NOT cover any byte of the instruction itself — the
  half-open range `[pc, pc + len(opcode))`. Those bytes are carried in
  `opcode` and placed by the runner (§5).
- `final.mem` MAY cover that range: a store into the instruction's own bytes
  is a legitimate outcome and the format must be able to express it.

---

## 4. The per-vector object

```json
{
  "name": "add 0000",
  "opcode": "D400",
  "asm": "add.b d0,d2",
  "initial": {
    "pc": "0x00001000",
    "d": { "0": "0x00000020", "2": "0x00AA0000" },
    "sr": { "t": "0x0", "s": "0x1", "m": "0x0", "i": "0x7" }
  },
  "final": {
    "pc": "0x00001002",
    "d": { "2": "0x00AA0020" },
    "sr": { "x": "0x0", "n": "0x0", "z": "0x0", "v": "0x0", "c": "0x0" }
  },
  "reads":     ["pc", "d0", "d2"],
  "writes":    ["pc", "sr.x", "sr.n", "sr.z", "sr.v", "sr.c", "d2"],
  "undefined": [],
  "accesses":  [],
  "exception": null,
  "flags":     { "stopped": false, "halted": false }
}
```

| Field | Type | Required | Meaning |
|---|---|---|---|
| `name` | string | yes | Human-readable identifier, unique within the file. Used verbatim in runner reports. |
| `opcode` | byte string | yes | The instruction's own bytes, 2 to 22 of them, big-endian words. The runner places them at `initial.pc` (§5). |
| `asm` | string | SHOULD | Disassembly as the model renders it, Motorola syntax. Purely informative. |
| `initial` | state object (§3) | yes | Sparse input state. MUST contain `pc` and `sr`. MUST NOT contain `pstate` or `rsto`. |
| `final` | state object (§3) | yes | Sparse output state. MUST contain `pc`. |
| `reads` | array of flat names | SHOULD | The read-set observed during generation. **Informative** (§4.4). No duplicates. |
| `writes` | array of flat names | SHOULD | The write-set observed during generation. **Informative** (§4.4). No duplicates. |
| `undefined` | array of flat names | yes | Output category 3 (§4.8). MAY be empty; MUST be present. |
| `accesses` | array of access objects | no | Unordered data-memory traffic. Informative (§4.5). |
| `exception` | exception object or `null` | yes | The exception the instruction took, or `null`. Explicit `null` is required; an absent key is a validation error. |
| `flags` | object | yes | At minimum `{"stopped": bool, "halted": bool}` (§4.9). |

No other key is permitted in a vector object.

### 4.1 Sparseness

`initial` lists only the state the instruction's result depends on. Omission
is a **universally quantified claim**, stated precisely in §6.1.

### 4.2 `pc` is in both `initial` and `final`

Unlike the PowerPC format, which has a CIA/NIA asymmetry because the model has
two registers, the m68k has one program counter and the format says so:
`initial.pc` is the address of the instruction, `final.pc` the address after
the step. Both are REQUIRED.

`final.pc` is REQUIRED even when it equals `initial.pc` — `bra` to itself is a
real instruction, and a format in which "unchanged" and "unstated" were the
same thing would have no way to express it.

`initial.pc` MUST be even. An odd `pc` is an address error on every family
member *before* any instruction is fetched [PRM 1.7.2], which makes it a
property of the machine rather than of an instruction; such vectors are out
of scope for v1.

### 4.3 `opcode`

`opcode` carries the instruction's own bytes and nothing else: the operation
word first, then the extension words the decoder consumes, most significant
byte of each word first. Its length is between 2 and 22 bytes, because an
m68k instruction is one operation word plus zero to ten extension words
[PRM 2.1].

The length is **not** redundant with the encoding. It is what the model's
decoder consumed, so a runner that fetches a different number of words
disagrees with the vector about where the next instruction starts, and
`final.pc` catches it.

### 4.4 `reads` and `writes` are informative

The normative content of a vector is `initial`, `final`, `undefined` and
`exception`. `reads` and `writes` record what the generator's footprint
tracing observed; they make a vector reviewable by a human and let a runner
produce a better failure message. **A conforming runner MUST NOT derive
pass/fail from `reads` or `writes`.**

Two internal-consistency invariants hold and are checked by `validate.py`:

1. Every element named in `final` MUST also appear in `writes` (when `writes`
   is present). A value can only be stated as an output if it was written.
2. The converse does NOT hold. An element may appear in `writes` without
   appearing in `final`, when it was written with the value it already had.

`undefined` is deliberately **not** required to appear in `writes`; see §4.8.

### 4.5 `accesses`

Data-memory traffic performed by the instruction, as an **unordered
multiset**:

```json
"accesses": [
  { "kind": "read",  "addr": "0x00002000", "width": 4 },
  { "kind": "write", "addr": "0x00007FFC", "width": 4 }
]
```

- `kind` is `"read"` or `"write"`; both keys plus `width` are required.
- An entry is a maximal **run of consecutive bytes** of one kind, not a bus
  cycle. The harness observes the model's byte-granular memory calls and
  coalesces them; for a word or long operand that is exactly the bus cycle,
  and for MOVEM it is one run covering the lot.
- **Ordering, cycle structure and timing are explicitly out of scope.** The
  model has no bus model and no cycle model, so no ordering claim could be
  substantiated. A runner MUST NOT check ordering and MUST NOT infer cycle
  counts. This is the deliberate difference from SingleStepTests' ordered bus
  lists — those describe a 68000's bus; these describe an instruction's
  effect.
- **Instruction fetch is never listed.** The four-to-twenty-two bytes at `pc`
  are implied by every vector, and an implementation that prefetches, caches
  or fetches a whole line is still conforming.

`accesses` is informative. It exists so that an emulator author can check
their memory plumbing.

### 4.6 The `exception` object

```json
{
  "vector":   3,
  "name":     "address-error",
  "pc_after": "0x0000080C"
}
```

| Key | Type | Required | Meaning |
|---|---|---|---|
| `vector` | integer 0–255 | yes | The exception vector number [PRM Table 6-2]. |
| `name` | string | yes | Its conventional name, for reports and filters. |
| `pc_after` | hex32 | yes | The handler address, i.e. the longword at `VBR + 4 * vector`. |

**The exception object is redundant, not authoritative.** Everything in it is
also present in `final`, and `final` is what a runner compares.

It deliberately carries **no copy of the stacked status register**, and that
absence is a finding rather than an omission. The SR an m68k frame carries is
not the SR the instruction started with: a `clr.l` that faults on its write has
already set Z, and the frame shows the updated CCR. A field named `sr_before`
would have been wrong for exactly the vectors it existed to explain, and
deriving the right value means parsing the frame — which the last rule below
refuses to do.

The following are normative on the *emitter* and are checked by `validate.py`:

- `final.pc` MUST equal `exception.pc_after`.
- The stack frame the exception pushed appears as ordinary `final.mem`
  entries, and the stack pointer it moved as an ordinary `usp`/`isp`/`msp`
  output. **The format does not model frames.** It could not: the family
  builds eleven different frame formats across five members, and any
  frame-shaped construct in the format would be a second, weaker copy of
  `exceptions.sail`. Bytes in memory are what a frame actually is.

Exceptions are **outcomes, not failures**. A vector whose instruction traps is
an ordinary vector; nothing about the comparison changes.

### 4.7 Which exceptions a core vector can reach

Unlike the PowerPC core family, where writing the spec revealed that
alignment exceptions were unreachable, the m68k core family reaches a great
deal in one instruction and with no MMU:

| Vector | Reached by |
|---|---|
| 3 address error | a word or long access at an odd address, on a 68000 or 68010 only — the sharpest family split there is |
| 4 illegal instruction | `illegal`, and any word the decoder rejects |
| 5 zero divide | `divu`/`divs` by zero |
| 6 CHK | `chk`, `chk2` out of bounds |
| 7 TRAPV | `trapv` with V set |
| 8 privilege violation | any privileged instruction with `sr.s = 0` |
| 9 trace | `sr.t ≠ 0` — excluded from the core family (§7.3) |
| 10, 11 line A / line F | an unimplemented `A`-line or `F`-line word |
| 14 format error | `rte` with a frame format the member does not build |
| 32–47 TRAP #n | `trap #n` |
| 48–55 floating point | an FPU exception with the matching FPCR enable set |

Vector 2 (bus error) is not reachable: the harness's memory answers every
address in the window, and a model with no bus cannot invent a bus fault.

### 4.8 `undefined`

`undefined` lists output locations whose value the **architecture** does not
define. Entries are flat names at whatever granularity the vocabulary offers:
`"sr.n"`, `"d3"`, `"mem:0x00002000+4"`.

Rules:

- An element MUST NOT appear in both `undefined` and `final`. Stating a value
  and stating that no value is defined are contradictory. For memory the
  rule holds **byte by byte**: no byte named by an `undefined` range may be
  covered by a `final.mem` entry. An emitter that has written a run with an
  undefined byte inside it states the run around that byte, as two entries.
- **A flag an exception stacks is undefined in the frame too.** The frame
  carries the SR at the point the exception is taken, after the instruction
  has set its flags, so a CHK that traps with Z, V and C undefined has
  stacked its placeholder for them. The generator marks the CCR byte of the
  stacked SR — `mem:0x00007FF5+1` for a frame at `0x7FF4` — and states the
  rest of the frame around it. Only the CCR byte is marked; the system byte
  and the rest of the frame stay checkable.
- An element in `undefined` **need not** appear in `writes`. This is a
  deliberate departure from powerpc-test's rule, and the reason is the m68k's
  most common shape of undefinedness: where the manual says a condition code
  is undefined, the model's placeholder is frequently *to leave the old value
  alone*, which produces no write at all. A runner that then treated the
  element as untouched would compare it against its own randomized value and
  fail a correct emulator that wrote a different, equally legal answer.
  Undefinedness is a property of the architecture, not of what this model
  happened to do.
- `undefined` is per-vector, not per-instruction: an overflowing `divu` leaves
  N and Z undefined; a non-overflowing one does not.

The source of the list is the model's own admissions. m68k-sail tags every
place it had to invent an answer with `TODO(hw)` in `model/choices.sail`;
[`generator/undefined/REVIEW.md`](../generator/undefined/REVIEW.md) records
which of those tags the map covers and which it does not yet.

### 4.9 `flags`

```json
"flags": { "stopped": false, "halted": false }
```

- `stopped` (boolean, REQUIRED). The instruction left the processor in the
  stopped condition — `stop`, waiting for an interrupt. `final.pstate` says
  the same thing; the flag exists so a runner can filter without parsing the
  state object.
- `halted` (boolean, REQUIRED). The instruction left the processor halted (a
  double bus fault). Hardware runners MUST skip these: a halted 68000 needs a
  reset, and the harness cannot supply one mid-suite.
- `flags` is the format's designated **extension point** and is therefore the
  one object where unknown keys are tolerated: a runner MUST ignore flag keys
  it does not recognize, and adding a flag is a minor-version change (§10).
  Every other object in this format is closed.

---

## 5. Opcode placement — normative

**The instruction's bytes are not part of `initial.mem`. The runner places
them at `initial.pc` itself, before executing.**

Concretely, a conforming runner MUST, for each replay:

1. Apply `initial.mem` (and any randomized window bytes).
2. Write the bytes of `opcode` in order at `initial.pc`, overwriting whatever
   is there.
3. Set the program counter so that the next instruction fetched is the one at
   `initial.pc`.

Rationale (decision D1): placing the instruction in memory runs the model's
unmodified `step()` — real fetch, real IR latch, real decode — rather than a
special injection path, so a vector asserts what the model actually does. The
IR latch is not cosmetic on this family: the 68000's and 68010's group-0
stack frame carries the instruction register, so an implementation that never
fetched the word cannot build the right frame after an address error.

---

## 6. Output semantics and sparseness

### 6.1 The sparseness claim

For a vector V with input state `initial`, instruction bytes `opcode` and
outputs `final` / `undefined`, the claim asserted is:

> **For every** assignment of values to architected state elements not listed
> in `V.initial`, drawn from the randomization envelope for V's family
> (RUNNING.md §3), executing `V.opcode` once at `V.initial.pc` on the family
> member named in `provenance.machine`, from a machine state that agrees with
> `V.initial` on every listed element, produces: (a) exactly the values in
> `V.final` for every element listed there; (b) some value, unconstrained, for
> every element listed in `V.undefined`; and (c) the value it already held for
> **every other** element of architected state and every byte of the test
> memory window.

This is a stronger statement than a full-state vector, and it hands the runner
a free verification lever: randomizing unlisted state and re-checking clause
(c) verifies the write-set at no extra cost. An emulator with a wrong source
register decode or a spurious flag dependency fails almost surely under
randomization, where a fixed full-state vector could pass by coincidence.

The cost lands on the generator, not the runner: a missed input dependency
makes a correct emulator fail *nondeterministically*. Two mechanisms exist to
make the read-set mechanical rather than reasoned — an exact memory footprint
taken at the model's own memory calls, and generation-time self-fuzz
(`generator/core/readset.py`).

### 6.2 The three output categories

Every element of architected state falls into exactly one category after the
step:

| # | Category | How it appears | Runner obligation |
|---|---|---|---|
| 1 | **Specified** | listed in `final` with a value | MUST equal that value |
| 2 | **Untouched** | listed in neither `final` nor `undefined` | MUST equal the value it held before the step, including a runner-randomized value |
| 3 | **Clobbered-undefined** | listed in `undefined` | MUST NOT check the value; MUST NOT assume it unchanged |

Category 3 is why "unmentioned = unmodified" alone is insufficient, and why
the format has the marker from day one rather than bolted on later: the 68000
SingleStepTests hit exactly this with undefined flag bits.

Granularity follows the vocabulary. A vector that specifies `sr.z` and says
nothing about `sr.n` places `sr.z` in category 1 and `sr.n` in category 2 —
independently. The same holds for individual data registers and individual
memory bytes.

---

## 7. The test memory window

### 7.1 Constants (decision D7)

```
window base   0x00000000
window size   0x00010000     (64 KiB)

  0x00000000 – 0x000003FF   exception vector table (VBR = 0)
  0x00000400 – 0x00000FFF   handler landing area
  0x00001000                every vector's `pc`
  0x00002000 – 0x00006FFF   data operands
  0x00008000                the stack pointers' starting value
```

The window starts at zero because on a 68000 the exception vector table is at
zero and cannot move — the VBR arrived with the 68010 — so a family-wide
window that can express a taken vector has no other choice. The sub-regions
above are **generator convention, not format**: a vector's addresses are
constrained only by §7.2.

The window is **generator configuration**, not a constant of the format: it is
recorded in every file's `provenance.mem_window` (§8), and a system that
cannot supply this particular window regenerates with a different one.

### 7.2 Address confinement rules

- **Every address a vector uses is confined to the window**: `initial.pc`,
  every data effective address, every `mem` entry, and `exception.pc_after`.
- `initial.pc` MUST satisfy `base ≤ pc` and `pc + len(opcode) ≤ base + size`,
  and MUST be even (§4.2).
- A vector MUST NOT **write** inside the exception vector table
  (`0x00000000`–`0x000003FF` with `vbr = 0`). Storing there is a legitimate
  instruction and an illegitimate test: it would destroy a hardware runner's
  handlers mid-suite. Reading there is ordinary and expected — that is how a
  taken vector gets its handler address.
- Memory outside the window is not addressable by vectors and MUST NOT be
  randomized by runners.

### 7.3 Machine-state confinement for the core family

Core vectors (tiers `smoke/` and `full/`) run with:

| Element | Required value | Why |
|---|---|---|
| `sr.t` | 0 | T1 traces every instruction and T0 every change of flow. With either set, every vector is a trace-exception vector and the instruction under test is no longer what is being measured. |
| `vbr` | 0 | The 68000 has no VBR and its table is at zero. Holding VBR at zero on the later members is what makes one window serve the whole family. |
| `tc030` / `tc040` and the rest of both MMU register files | 0 | `TC[E] = 1` turns translation on, and then every address in the vector is a logical address through a table the vector never described. That is the `mmu/` family's subject. |
| `cacr`, `caar` | 0 | The model has no cache contents, so these change nothing it can compute — and a hardware runner must not have caches enabled under it either. |
| interrupt pins | level 0 | An interrupt sampled between instructions would deliver an exception the vector never described. Asynchronous interrupt delivery is out of scope for v1 (§12). |

`sr.s`, `sr.m` and `sr.i` are **not** held fixed — they are stated by every
vector and varied deliberately, because a privilege violation is one of the
most valuable single-instruction vectors there is.

---

## 8. The provenance header

```json
"provenance": {
  "generator":   { "repo": "m68k-test", "commit": "<40-hex>", "version": "0.1.0" },
  "model":       { "repo": "m68k-sail", "commit": "<40-hex>" },
  "machine":     { "cpu": "68000", "fpu": "none" },
  "choices":     { "0x0000": "0x00000001", "...": "..." },
  "seed":        "0x0000000000000000",
  "generated":   "2026-08-19T00:00:00Z",
  "mem_window":  { "base": "0x00000000", "size": "0x00010000" },
  "tier":        "smoke",
  "normative":   true,
  "instruction": "add",
  "count":       3
}
```

| Key | Type | Required | Meaning |
|---|---|---|---|
| `generator.repo` | `"m68k-test"` | yes | Fixed. |
| `generator.commit` | 40 lower-case hex | yes | The m68k-test commit that produced the file. |
| `generator.version` | string | yes | Generator release, or `"hand-0"` for hand-authored vectors. |
| `generator.dirty` | `true` | no | Present only when the file was generated from an uncommitted working tree, in which case `generator.commit` names a commit that does **not** contain the generator that produced it. A published normative tier MUST NOT carry it, and `validate.py` rejects one that does. |
| `model.repo` | `"m68k-sail"` | yes | Fixed. |
| `model.commit` | 40 lower-case hex | yes | The pinned submodule commit — the exact oracle. |
| `machine.cpu` | `68000`…`68040` | yes | The family member (§1.1). |
| `machine.fpu` | `none`, `68881`, `68882`, `68040` | yes | The coprocessor. |
| `choices` | object, hex id → hex value | yes | Every run-time-selectable model choice, as the model reported them (§9). The count is the model's, not the format's: a model commit that adds one adds a key. |
| `seed` | hex string | yes | The generator's RNG seed, so the file can be regenerated bit-identically. |
| `generated` | RFC 3339 UTC timestamp | yes | |
| `mem_window.base` / `.size` | hex32 | yes | The window (§7). |
| `tier` | `smoke`\|`full`\|`mmu`\|`model-choice` | yes | MUST equal the top directory name. |
| `normative` | boolean | yes | `false` for `model-choice/` (§9). |
| `instruction` | string | yes | The unescaped base mnemonic. |
| `count` | integer ≥ 0 | yes | MUST equal `vectors.length`. |

No other key is permitted in the provenance object.

---

## 9. `model-choice/` — non-normative vectors

Vectors whose expected output is a model *choice* rather than an
architectural requirement ship in the `model-choice/` tier, with
`provenance.normative = false`. They are shipped rather than hidden because
consumers benefit from seeing what the model does; marking beats hiding.

What goes there:

- **Vectors sensitive to one of the run-time model choices.** m68k-sail
  makes the places where two readings of the manuals are both defensible
  selectable at run time (`api_set_choice`): whether a 68000 masks addresses
  to 24 bits, whether it ignores a brief extension word's SCALE field,
  whether MOVEM predecrement writes back the decremented base, what CHK does
  to Z/V/C, which frame a 020/030 data fault builds, four version numbers,
  what LINK pushes when its register is A7, which value of An an
  `adda.l (an)+,an` starts from, whether a write to the FPCR/FPSR keeps the
  reserved bits, the integer bit of a NaN widened from single or double,
  and whether a 68040 computes denormalized operands or traps on them. The
  generator **screens every candidate** by flipping each choice and
  re-stepping; a candidate whose outcome moves is not normative. This check
  has no counterpart in powerpc-test, whose model had no such switch. The
  list is the model's (`model/api.sail`), and `provenance.choices` records
  it in full, so a file says which questions it was screened against.
- **Reserved encodings.** The model reports a word whose encoding the manuals
  leave undefined — a nonzero field an instruction's format draws as zeros,
  the 020's reserved I/IS rows — with decode status `R` rather than `O`. What
  it reads such a field as is a choice, so it can never be normative.
- **Synthetic mnemonics** (§1.2), the renderer's names for coprocessor
  opmodes the manuals leave unspecified.

A conforming runner **MUST NOT** treat a `model-choice/` result as a
conformance pass or failure (RUNNING.md §8). Disagreement there is
information, not a bug report.

---

## 10. Versioning and compatibility

The top-level `format` key carries a `MAJOR.MINOR` version. Version 1.0 is
this document.

- **MINOR bump** — backward-compatible addition: a new optional key, a new
  `flags` member, a new tier value, a new state element. A reader written for
  `1.x` MUST accept a `1.y` file with `y > x` and MUST ignore keys it does not
  recognize.
- **MAJOR bump** — incompatible change: renaming or removing a key, changing
  a value's encoding or meaning, or changing the sparseness or output-category
  semantics. A reader MUST reject a file whose MAJOR it does not implement,
  and MUST say so rather than guessing.

`vector.schema.json` is the schema for **exactly one** minor version and is
deliberately strict — `additionalProperties: false` throughout the closed
parts of the vocabulary, so that a generator typo fails validation instead of
being silently dropped. That strictness is a *publishing* gate, not a runtime
reader rule.

Vector *content* is versioned separately from the format: vectors are
correctable artifacts. A corrected vector set gets a new release and a
changelog entry, not a format version bump.

---

## 11. What the `mmu/` family will add

Nothing in this format needs to change for the `mmu/` family. The properties
that keep it open, and which a future revision MUST preserve:

1. **`mem` is byte-granular and physical.** The 030's and 040's translation
   tables are just sparse memory: descriptors are `initial.mem` entries and
   the used/modified bit updates the table search writes are ordinary
   memory-write outputs in `final.mem`.
2. **The full MMU state is already in the vocabulary** — both register files
   are in §3's table. Nothing new to name.
3. **The randomization envelope is defined per family, not globally**
   (RUNNING.md §3). In `mmu/`, translation state is listed input and is never
   randomizable.
4. **Logical addresses are free; physical addresses are not.** Logical
   addresses may range anywhere — that is the point of translation — but every
   physical address stays inside the window.
5. **`accesses` can express a table search** without ordering claims, which is
   all the model can substantiate.

The one runner-visible addition the family brings is procedural, not a format
change: the model has **no address translation cache**, and re-walks the
tables on every access. Real silicon consults its ATC. The two agree only from
a cold ATC, so a hardware runner MUST flush before every `mmu/` vector
(RUNNING.md §6.1).

---

## 12. Model / manual divergences a vector author must know

Verified against the pinned commit; the first four are m68k-sail's own
"Known divergences", the rest were found while writing this specification.

1. **CALLM and RTM are not modelled.** They decode and render, and executing
   one stops the model rather than pretending. The generator drops such a
   candidate with reason `model-stub`; no vector exists for them.
2. **The 6888x transcendentals are not computed**, and this shows up as a
   difference *between family members* in what a tier contains. On a 68040 the
   model takes the unimplemented-instruction path, which is real behaviour —
   the path Motorola's own floating-point support package is written against —
   so those vectors exist and assert *that path*, not the function. On a
   68020 or 68030 with a 68881/68882 the coprocessor would compute the value
   in hardware, and the model refuses to invent one: it stops rather than
   pretending. So a 68040 tier has more files than a 68020 tier for reasons
   that are architectural rather than a gap in the generator, and vectors for
   those mnemonics exist on the 68040 only.
3. **No address translation caches and no cache contents.** PFLUSH and CINV
   are privileged no-ops that change only the control surface. A vector cannot
   test a cache the model does not have.
4. **Undefined behavior is a placeholder, not a claim** — 38 `TODO(hw)` spots
   in the model. §4.8 and `generator/undefined/REVIEW.md` say which of them
   this format marks.
5. **The harness halt convention is not architectural.** `trap #15` followed
   in memory by the word `0x0D1E` stops the model instead of taking vector 47
   (`model/harness.sail`). A `trap` vector MUST NOT place that word after the
   instruction; the generator's window fill makes it astronomically unlikely
   and the drop reason `halted` catches it if it happens.
6. **Asynchronous interrupt delivery is out of scope.** The interrupt pins are
   sampled once per step, before the instruction, so a pending interrupt would
   replace the instruction rather than follow it. v1 holds the pins at level 0
   and the format has no way to express them; the `IPL` and per-level vector
   inputs exist in the harness and are held at their reset values.
7. **`pstate` and `rsto` have no counterpart in most emulators.** They are in
   the vocabulary because they are the only observable effect of `stop` and
   `reset` respectively, and RUNNING.md §5 requires an implementation that
   lacks them to say `unsupported` rather than pass.
8. **Bus error (vector 2) is unreachable** in the core family (§4.7), so no
   vector exercises the group-0 frame's bus-error path — only its
   address-error path, which builds the same frame.
