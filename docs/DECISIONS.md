# Decisions and canonical contracts

This document records the design questions the project had to answer, the
answer chosen for each, and the **canonical vocabulary** that the spec, the
harness, the reference runner and the generator all share. Everything here is
binding: if you are implementing any component, these names and formats are
the interface.

Verified against m68k-sail commit `21d46b9446426b5acf46849f8041ba7a4a19af27`
with Sail 0.20.2 (model typechecks; 117 instruction forms; the embeddable C
model builds).

The sibling project [powerpc-test](https://github.com/pappadf/powerpc-test)
answered the same questions for a single PowerPC 601 core. Where an answer
here differs from its answer, the difference is called out and justified,
because "we did it differently on purpose" and "we forgot" look identical from
the outside.

---

## 0. What the model actually offers, and what follows from it

Established by reading the pinned source, not by counting prose:

- **The model is one binary for five processors.** The CPU and FPU variant is
  runtime state chosen at reset (`api_reset`), and every behavioural
  difference goes through a named predicate in `model/config.sail`. So a
  vector is meaningless without saying which machine it is for, and
  `provenance.machine` is a required field with no counterpart in
  powerpc-test.
- **117 instruction forms carry an AST constructor**, but the *renderer*
  produces 117 mnemonics on a 68000 and 292 on a 68040-with-FPU, because a
  condition field renders as sixteen different names and the coprocessor
  opmodes are their own instructions. A tier is therefore 117–292 files **per
  family member**, and spec/FORMAT.md §1.1 fixes the rule that produces that
  count.
- **The model exports `dis`** — decode and render at an address, with the
  model's own decode status. That single function replaces powerpc-test's
  entire Sail-parsing encoding extractor (§D8).
- **The model exports its run-time model choices** (`api_set_choice`, as
  many as `api_choice_count` says — fourteen at the pinned commit), each a
  place where two readings of the manuals are both defensible. That has no
  counterpart upstream of powerpc-test at all, and it makes a new kind of
  check possible (§D9).

---

## 1. Upstream facts a spec reader must not get wrong

| Assumption | What the model actually has | Consequence |
|---|---|---|
| "A7 is a register" | Three stack pointers — `USP`, `ISP`, `MSP` — with the A7 *encoding* selecting one by `S` and `M` | The vocabulary names all three and has no `a7` (§3.3) |
| "The exception vector table is wherever VBR says" | A 68000 has **no VBR**; its table is at address 0 and cannot move | The test memory window starts at 0, and `vbr` is held at 0 for the whole family (§5) |
| "The exception's target address is computed" | It is **read from memory** at `VBR + 4*vector` | A vector-taking test needs the table entry in `initial.mem`, and that read appears in the read-set |
| "An exception's saved SR is the SR before the instruction" | It is the SR **at the point the exception is taken** — `clr.l` that faults on its write has already set Z | The exception object carries no copy of it (FORMAT.md §4.6); the frame bytes in `final.mem` are the whole truth |
| "The stack frame has a shape the format should model" | Eleven frame formats across five members, concentrated in `exceptions.sail` | The format models **bytes in memory** and nothing else (§D5) |
| "X and C are the same flag" | Two separate bits with different rules — a shift by zero clears C and leaves X alone | Separate elements, compared separately (FORMAT.md §3.2) |

---

## 2. The decisions

### D1 Instruction delivery: **place the bytes at PC; run the unmodified `step()`**

Same answer as powerpc-test, and for a sharper reason. Injecting into a decode
latch requires a modified step path, which is exactly the kind of model
divergence that makes vectors assert something other than what the model does.
Placing the bytes at `PC` runs the real fetch, the real `IR` latch and the real
decode.

The `IR` latch is not cosmetic here: the 68000's and 68010's **group-0 stack
frame carries the instruction register** [UM000 Figure 6-7], so an
implementation that never fetched the word cannot build the right frame after
an address error — and address errors are among the most valuable vectors in
the 68000 set.

Consequence: `initial.mem` must not cover `[pc, pc + len(opcode))`, and the
runner places those bytes itself. Normative in RUNNING.md §4.

### D2 Sub-register granularity: **named fields, with a normative bit table**

Chosen over value-plus-mask because sparseness sharpness is the core value
proposition: the finer the granularity, the more state a runner may randomize,
and the stronger the vector. Here the split is SR into nine fields (§3.2), and
the line it falls on is architectural rather than arbitrary — the user byte is
data-dependent output, the system byte changes what the instruction *is*.

### D3 Memory-access list: **include, explicitly unordered, as byte runs**

The model has no bus model and no cycle model, so no ordering claim could be
substantiated. `accesses` reports maximal runs of consecutive bytes of one
kind, and RUNNING.md forbids inferring cycle counts from them.

This is the deliberate difference from SingleStepTests, whose 68000 sets carry
an ordered bus-cycle list. That list describes a 68000's *bus*; these vectors
describe an instruction's *effect*. A model without a bus cannot honestly
produce the former, and pretending otherwise would be the worst kind of
precision.

### D4 Footprint mechanism: **memory exact at the runtime's own seam; register reads by probing**

powerpc-sail needed a three-call-site Sail patch to report memory footprints.
Here no patch is needed at all, and the reason is worth stating because it is
the load-bearing piece of the whole harness:

m68k-sail reaches memory through exactly two one-byte functions,
`phys_read_byte` and `phys_write_byte` (`model/mem.sail`), and both bottom out
in the Sail C runtime's `emulator_read_mem` / `emulator_write_mem`. The harness
**defines those two itself** (`harness/src/mem.c`), so memory lives in the
harness's own array and every byte the model touches is observed exactly. The
runtime's copies are renamed out of the way at compile time; not one line of
anyone else's source changes.

That gives:

- **Memory reads, writes and fetch — exact, byte-granular.** Reads are
  classified as fetch by comparing against the model's own fetch cursor
  `FETCH_PC` at the moment of the call, which is exact for every fetch (§7.2).
- **Register writes — a change-set, completed to a write-set exactly.** The api can
  only be read, not hooked, so the harness diffs state around the step. A
  register written with the value it already held would be invisible, which is
  *not* harmless: a runner randomizes unlisted elements, so an output the
  vector failed to list is compared against a random value and a **correct**
  emulator fails. The generator closes the gap exactly, with a targeted probe
  that forces each candidate element away from its post-step value and sees
  whether the instruction puts it back (`_same_value_writes`). The elements
  that probe cannot cover are exactly the ones a runner never randomizes
  either, so a same-value write to one of them is invisible *and* harmless.
- **Register reads — derived by the generator**, by differential probing with
  group bisection, seeded by nothing and verified by self-fuzz.
- **Condition-code reads — derived exhaustively**, all 32 combinations of the
  five CCR flags (§D10).

### D5 Exception frames: **bytes in memory, never a modelled structure**

The format has no frame construct, and adding one would be a mistake rather
than a convenience. The family builds eleven frame formats across five
members; any frame-shaped field in the format would be a second, weaker copy
of `exceptions.sail` that could disagree with the first. A frame *is* bytes on
a stack, `mem` is byte-granular, and a runner compares them like any other
memory.

### D6 `model-choice/` in releases: **ship it, clearly marked non-normative**

Same answer as powerpc-test, with more to put in it (§D9).

### D7 Test memory window: **base `0x0000_0000`, size `0x0001_0000` (64 KiB)**

powerpc-test put its window a megabyte up, to clear the exception vectors. The
m68k cannot: **on a 68000 the vector table is at address 0 and there is no VBR
to move it**, so a window that can express a taken exception has to include
low memory. Given that, the whole window may as well start there.

```
0x00000000 – 0x000003FF   exception vector table (VBR = 0)
0x00000400 – 0x00000FFF   handler landing area
0x00001000                every vector's pc
0x00002000 – 0x00006FFF   data operands
0x00008000                the stack pointers' starting value
```

The sub-regions are generator convention; the format constrains only that
everything stays in the window and that nothing **writes** inside the vector
table (a legitimate instruction and an illegitimate test — it would destroy a
hardware runner's handlers).

Unlike powerpc-test's window, this one costs nothing in reachability. Writing
the PowerPC spec surfaced that alignment exceptions were unreachable in the
core family; here the core family reaches address errors, illegal
instructions, privilege violations, zero divide, CHK, TRAPV, all sixteen
TRAPs, line-A and line-F, format errors and the floating-point traps — all in
one instruction with no MMU (FORMAT.md §4.7).

### D8 Encoding extraction: **ask the model, do not parse it**

powerpc-test extracts its encoding models by parsing the model's `encdec`
clauses out of Sail. That cannot work here, and m68k-sail says why in its own
design notes: m68k decode is contextual, extension words are fetched as they
are discovered, their interpretation depends on the CPU model, and several
encodings change meaning by addressing mode — which is why its decoder is a
plain function rather than a bidirectional mapping.

So the catalogue is **harvested rather than parsed**: the harness exposes the
model's `dis`, and `generator/encodings/extract.py` sweeps the operation-word
space through it. Candidates are then generated by mutating a catalogue seed
and asking `dis` whether the result is still the same instruction — register
numbers, sizes, addressing modes and condition fields all fall out of that
without the generator modelling any of them.

The property this buys is worth naming: **the generator never holds a second
opinion about the decoder.** There is no field model here to be wrong
independently of the model, and a stale catalogue costs a rejected candidate
rather than a wrong vector.

### D9 Model choices: **screen every candidate against them**

m68k-sail makes the documented open questions it implements both ways
selectable at run time — fourteen at the pinned commit, enumerated by the
model itself rather than by a table here. The generator flips each one and
re-steps; a candidate whose outcome moves is asserting the model's *reading*
rather than the architecture, and is routed away from the normative tier.

This check has no counterpart in powerpc-test, whose model had no such switch,
and it is the single most valuable thing this family's model offers a test
generator: it converts "we might be asserting a judgement call" from a worry
into a measurement.

`provenance.choices` records the reading every file was generated under, so a
consumer who disagrees can tell immediately whether the disagreement is about
an instruction or about an open question.

### D10 Condition codes: **derive their read-set exhaustively, not by sampling**

Sixteen condition tests, computed from five bits and nothing else, appear in
64 of a 68020's mnemonics (Bcc, DBcc, Scc, TRAPcc). Sampling cannot be trusted
there, and this is not hypothetical: an earlier draft perturbed narrow fields
from `trial + hash(name)`, which made `sr.n` and `sr.v` take the same value in
every trial. `N xor V` never moved, and **every LT and GE vector was emitted
without listing the two flags its condition is computed from** — 23 vectors
that failed a correct implementation nondeterministically. The same accident
put `sr.c` and `sr.z` permanently in opposition and did the same to HI and LS.

The fix is two-part and both halves matter: perturbations within a group are
now independent draws, and the CCR read-set is derived by enumerating all 32
flag combinations. Thirty-two steps is nothing beside the hundreds probing
already costs, and the answer is complete rather than probable.

The same lesson applies once more, one level up. A bit-manipulation
instruction takes its bit *number* from a register — `bclr d4,(a5)` clears bit
`d4 mod 8` — so perturbing that register only changes anything when the bit it
selects happens to be set, which for a typical byte is three times in eight.
Uniform sampling misses that at a rate that is small per vector and certain
across a tier, and it shipped a `bclr` without its input register. Wide
elements are now walked through a value ladder — 0 through 7 among the rest,
so every bit number is reachable — before sampling starts.

The fix for that one needed a second correction of its own, which is the last
part of the lesson. A first attempt let the ladder take *every* probe trial,
and `cmp2.b` — which compares a register against bounds read from memory —
then shipped without listing the register: the bounds happened to be `0x41`
and `0xB2`, and every ladder value has a low byte outside that range. So the
ladder takes every other trial, and self-fuzz uses no ladder at all.

It happened a third time, in the place the rule already pointed at. FPCR's
rounding-precision field has four encodings and only one of them — single —
makes `fneg.s` of a denormal signal underflow. A random 32-bit draw finds it a
quarter of the time, so the falsification pass missed it about once per
thousand vectors, which over a coprocessor-bearing tier is once or twice
rather than never. The mode field is four bits wide; enumerating its sixteen
combinations, and the eight exception enables one at a time, costs twenty-four
steps and ends the argument.

A fourth case would not yield to either treatment. `cmp2` compares a register
against a *bound held in memory*, and the bound was `0x190E`–`0x2275`: no
general-purpose value list contains `0x190E`, and the range is narrow enough
that random draws land inside it seven percent of the time. But the
instruction read the bound, and the harness reports exactly which bytes — so
the values the step read are tried against every candidate element in a
dedicated pass. The value that decides the comparison becomes the probe.

That pass is deliberately a *pass* rather than more rungs on the ladder, and
the distinction cost two failed attempts to learn: the ladder is **cycled**,
each element visiting a few consecutive rungs chosen by a per-name offset, so
a value being in the probe set does not mean the value is ever tried. When
the answer must not depend on a draw, the probe must not be a draw.

A fifth case arrived from outside, when an independent emulator replayed the
tier. Two shapes of conditional instruction had shipped without the flag they
depend on: a `bvs.s` that branches to *itself*, so the taken path leaves `pc`
unchanged, and a `dbne` whose two paths reach the same `pc` and differ only in
whether the count register was decremented. Both were invisible for the same
reason: probing compares only the elements in the watch set, the watch set
was the harness change-set, and neither `pc` (unchanged when taken) nor the
count register (unchanged when the condition held) was in it. The exhaustive
sweep ran, and compared two identical outcomes. So the sweep now runs
*first*, and what its other combinations wrote completes the watch set before
any read-set is derived — and `pc` is watched unconditionally, since it is
listed in `final` unconditionally. The FPU's condition codes then got the
same treatment for the same reason: `fbnlt.w` with displacement 0 reaches
the same `pc` either way and writes the FPSR only on a NaN, and sixteen
combinations of N, Z, I and NAN settle it where random 32-bit draws did not.

**The general rule all five cases teach:** where an instruction's dependence
on an input is *conditional on a value*, sampling the input is not enough.
Where the behaviourally distinct space is small — five condition-code bits,
four bits of FPCR mode — enumerate it. Where the deciding value is data the
instruction itself loaded, take the probe from the data. Where it is not,
use a deterministic ladder **and** random draws, and keep the falsification
pass looking somewhere the search pass did not. A deterministic schedule covers
the cases you thought of; random draws cover the ones you did not; neither
alone is enough, and a correlated schedule is worse than either.

### D11 Generator language: **Python 3, standard library only**

Velocity, and the model does the heavy lifting. The harness's batch mode is
what makes generation fast, not the generator's language.

---

## 3. Canonical state vocabulary

### 3.1 JSON object keys

See spec/FORMAT.md §3 for the full table with model sources. In brief:

| Key | Shape | Width |
|---|---|---|
| `pc` | hex string | 32 |
| `sr` | object, named fields | — |
| `d` | object, keys `"0"`–`"7"` | 32 |
| `a` | object, keys `"0"`–`"6"` | 32 |
| `usp`, `isp`, `msp` | hex string | 32 |
| `vbr`, `cacr`, `caar` | hex string | 32 |
| `sfc`, `dfc` | hex string | 3 |
| `fp` | object, keys `"0"`–`"7"` | 80 |
| `fpcr`, `fpsr`, `fpiar` | hex string | 32 |
| 68030 PMMU / 68040 MMU files | hex string | 16 or 32 |
| `pstate` | hex string | 2 |
| `rsto` | hex string | 32 |
| `mem` | array of `{addr, bytes}` | — |

All scalar values are hex strings with a `0x` prefix, zero-padded to the
element's full width, upper-case digits, no separators. Readers tolerate
lower case and `_`.

### 3.2 Flat element names

```
pc
sr.t  sr.s  sr.m  sr.i  sr.x  sr.n  sr.z  sr.v  sr.c
d0 … d7               a0 … a6            usp  isp  msp
vbr  cacr  caar  sfc  dfc
fp0 … fp7             fpcr  fpsr  fpiar
tc030  crp030h  crp030l  srp030h  srp030l  tt0  tt1  mmusr030
tc040  urp  srp  itt0  itt1  dtt0  dtt1  mmusr040
pstate  rsto
mem:0xADDR+N
```

**The order is normative.** It is the order the harness emits `S` lines in and
the order a runner reports the first differing element in, so two runs of one
failure name the same element. `sr.*` precedes the stack pointers because
writing SR can change which of USP/ISP/MSP the A7 encoding aliases, so a
harness that applied the stack pointers first would have them swapped out from
under it.

### 3.3 SR fields and their bit positions

| Name | SR bits | Width | Present on |
|---|---|---|---|
| `sr.t` | 15..14 | 2 | all (68000 has T1 only) |
| `sr.s` | 13 | 1 | all |
| `sr.m` | 12 | 1 | 68020+ |
| `sr.i` | 10..8 | 3 | all |
| `sr.x` | 4 | 1 | all |
| `sr.n` | 3 | 1 | all |
| `sr.z` | 2 | 1 | all |
| `sr.v` | 1 | 1 | all |
| `sr.c` | 0 | 1 | all |

Bits 11 and 7..5 are unimplemented on every member and are never listed.

---

## 4. Harness wire protocol v1

The single-step harness is a C driver in `harness/`, linked against the
embeddable model the pinned submodule produces. It reads a line-oriented
command stream on stdin and writes a line-oriented response stream on stdout
— **batch by construction**: many vectors per process, which is what makes
generation tractable.

**The harness lives in this repository, not upstream.** powerpc-test's
equivalent had to be built in powerpc-sail, because that model had no
embedding surface; m68k-sail has `model/api.sail` and `make model`, so the
harness is ordinary C against a documented interface and this repository still
contains no Sail code and no patch to the model.

Text, not JSON, deliberately: trivial to emit and parse on both sides, and
fast enough that the model dominates.

### 4.1 Commands (stdin)

```
RESET <cpu> <fpu>         reset as that member; zero all memory
WINDOW <base> <size>      the window the M lines diff against
SET <elem> <hex>          set one element, flat names from §3.2
MEM <addr> <hexbytes>     write bytes at a physical address
FILL <addr> <len> <seed>  fill a range from the shared SplitMix64 stream
OPCODE <hexbytes>         place the instruction's bytes at PC
CHOICE <id> <hex>         select one of the model's open questions
DIS <addr>                decode and render, emitting one `D` line
CHOICES                   report every choice the model has, then DONE
ELEMENTS                  report the element table, then DONE
STEP                      execute exactly one instruction, emit a response
QUIT                      exit
```

`SET`s accumulate and are applied at `STEP` **in canonical element order**,
not in arrival order — see §3.2 for why. `MEM` and `FILL` take effect
immediately. State persists across `STEP` unless `RESET` is issued.

**`FILL` is why generation is fast.** A filled 64 KiB window sent as a `MEM`
line is 131,072 characters, and probing runs hundreds of steps per vector. The
harness and the generator implement the *same* SplitMix64 stream
(`harness/src/mem.c`, `generator/core/state.py`), so naming the seed says the
same thing as shipping the bytes. The reference runner uses it too.

Filling the window is not cosmetic. A load from zero-filled memory produces
the same result wherever it reads, so read-set probing cannot see that the
instruction depends on its address register: perturbing the address changes
nothing observable and the emitted vector omits an input it genuinely reads.

### 4.2 Response (stdout, after each `STEP`)

```
S <elem> <hex>            every element the machine HAS, in §3.2 order
M <addr> <hexbytes>       every window byte range that differs from before
FW <elem>                 register element that changed during the step
FMR <addr> <len>          data read run
FMW <addr> <len>          data write run
FF <addr> <len>           instruction fetch run
EXC none | EXC <n> | EXC unknown
STOP | HALT               present only if the step left that state
TODO <msg>                the model hit a deliberately unmodelled stub
ERR <reason>              something the caller must not treat as a clean step
DONE
```

An element the machine does not have is **omitted entirely** rather than
reported as zero. That is what lets the generator, the runner and the
validator all agree about what a 68000 has without any of them holding a
separate table — and it is what stopped every 68000 vector from claiming it
wrote all eight floating-point registers.

`FW` is a change-set, not a write-set; §D4 says what closes the gap and why it
matters.

### 4.3 Determinism

Same `RESET` + `FILL`/`MEM` + `SET`s + `OPCODE` + `STEP` must produce a
byte-identical response, always. The harness therefore never consults
wall-clock time, holds the interrupt pins at their reset level, and does not
advance anything between steps.

---

## 5. Memory window — normative constants

```
window base   0x00000000
window size   0x00010000   (64 KiB)
vector table  0x00000000 – 0x000003FF   readable; never a write target
```

Recorded in every provenance header as `mem_window`, so a system that cannot
supply this window regenerates with a different one.
