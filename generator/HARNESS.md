# The single-step harness

`harness/m68k-harness`: a C driver linked against the embeddable model the
pinned `m68k-sail` submodule produces, which executes **one instruction per
command** and reports, exactly, what that instruction did — the whole
architected state afterwards, which state elements changed, and which physical
addresses it read, wrote and fetched.

It implements the wire protocol of [`docs/DECISIONS.md` §4](../docs/DECISIONS.md)
over the canonical state vocabulary of §3. This file documents it **as built**,
including the two places where a caller has to know how it works rather than
what it promises.

---

## 1. Build and invoke

```sh
export PATH=/opt/sail/bin:$PATH      # Sail 0.20.2 is not on PATH by default
make harness                         # -> harness/m68k-harness
harness/m68k-harness < commands > responses
```

The build has two steps, both in the top-level Makefile: `make -C m68k-sail
model` produces `build/m68k_model.{c,h}` from the pinned submodule, and
`make -C harness` links it with the Sail C runtime and this repository's
driver. **No Sail is compiled here and nothing upstream is patched.**

| Option | Meaning |
|---|---|
| `--elements` | print the element table (name and width, in canonical order) and exit |

One process handles any number of vectors, which is the point: start-up is
milliseconds and a step is microseconds, so a process per vector would cost
two orders of magnitude, and read-set probing alone runs hundreds of steps per
emitted vector.

---

## 2. Why the harness owns memory

The harness defines the Sail C runtime's `emulator_read_mem` and
`emulator_write_mem` itself, over its own 16 MiB array, instead of using the
runtime's sparse map. Three things fall out of that one decision:

1. **The memory footprint is exact.** m68k-sail reaches memory through exactly
   two one-byte functions (`phys_read_byte`, `phys_write_byte` in
   `model/mem.sail`), and both bottom out in those runtime entry points. Every
   byte the model touches passes through code in this repository. powerpc-sail
   needed a three-call-site Sail patch for the same information.
2. **`FILL` is cheap**, because the fill writes an array rather than driving
   the model.
3. **The window diff is cheap**, because it is a `memcmp` against a snapshot
   rather than 65,536 calls through the api.

The runtime's own copies are renamed at compile time
(`-Demulator_read_mem=sail_rts_emulator_read_mem`, see `harness/Makefile`),
so both live in the binary and no upstream source changes.

Footprint recording is **off** except across `STEP`. The harness's own traffic
— `RESET` reading the reset vector, `OPCODE` placing bytes, `DIS` walking the
instruction stream — is not the instruction's footprint and must never be
reported as one.

---

## 3. Commands

### `RESET <cpu> <fpu>`

`cpu` 0–4 is 68000/68010/68020/68030/68040; `fpu` 0–3 is
none/68881/68882/040-internal — the `api_reset` codes.

Zeroes all 16 MiB **before** resetting, because `system_reset` reads the
initial ISP and PC out of memory at 0 and 4, and halts if the entry point is
odd (`model/step.sail`). Reset first, fill second.

Also clears the pending `SET`s and the pending `OPCODE`.

### `SET <elem> <hex>`

Accumulates. Applied at `STEP`, in the canonical element order of
DECISIONS.md §3.2 — **not** in arrival order.

That is load-bearing rather than tidy. Writing SR can change which of
USP/ISP/MSP the A7 encoding aliases (`model/state.sail`), so `sr.*` is ordered
ahead of the three stack pointers and a caller cannot get it wrong by sending
them in the wrong order.

`SET` is a raw write: it does not apply the existence gates and reserved-bit
masks a MOVEC would, which is the api's documented intent
(`model/api.sail`). Setting an element the machine does not have is accepted
and does nothing; reading it back reports nothing at all (§4).

`SET pstate` is refused: there is no api setter, because "make the processor
stopped" is not something a program does — STOP is. `SET rsto` accepts zero
only, which clears the pulse count.

### `MEM <addr> <hexbytes>` / `FILL <addr> <len> <seed>`

Take effect immediately, and record no footprint.

`FILL` writes the SplitMix64 stream defined identically in
`harness/src/mem.c` and `generator/core/state.py`: byte *i* of the range is
byte *i mod 8* of word *i/8* of the stream. Callers reproduce it rather than
receiving it, which is what keeps a filled 64 KiB window from costing 131,072
characters on every step.

### `OPCODE <hexbytes>`

Two to twenty-two bytes. Placed at the **post-`SET` PC** at `STEP` time, so a
caller may send `SET pc` and `OPCODE` in either order.

### `CHOICE <id> <hex>` / `CHOICES`

The run-time model choices of `model/choices.sail`, as many as the model's
`api_choice_count` says it has. `CHOICES` reports them; `CHOICE` sets one. A choice is configuration rather than architectural
state, so `RESET` does not touch it — a caller that changed one and wants it
back must say so.

### `DIS <addr>`

Emits one line: `D <status><words> <text>`, e.g. `D O1 add.b d0,d1`. `status`
is the model's own decode status — `O` a defined encoding, `R` a legal
instruction whose encoding the manuals leave reserved, `I` illegal, `F` a
fault while decoding, `T` an unmodelled stub. `words` is the instruction's
length in 16-bit words, as a single hex digit.

This is the generator's encoding oracle (DECISIONS.md D8). It reads the
instruction stream, so recording is suppressed around it.

### `STEP`

Applies the pending `SET`s and `OPCODE`, snapshots the window and the state,
turns recording on, calls `api_step` once, turns it off, and reports.

---

## 4. The response

`S` lines cover **every element the machine has**, in canonical order. An
element the member does not have — a 68000's VBR, an FPU-less machine's FP
registers — is omitted entirely rather than reported as zero.

That omission is the harness's most useful export after the footprint. It is
how the generator, the reference runner and the validator all agree about what
a 68000 has without any of them holding a separate table, and it is what
stopped the same-value write probe from concluding that every 68000
instruction wrote all eight floating-point registers: an absent element reads
back as nothing, so forcing it to all-ones and reading zero looks exactly like
a write.

`M` lines report **only bytes that changed** from the pre-step snapshot. A
store that writes the value already present therefore leaves no trace, and a
caller that builds `final.mem` from `M` alone would record an expected byte of
`00` for a store that actually wrote `A0`. Backfill every `FMW` range from the
pre-step contents; `generator/core/harness.py` does, and says so.

`FW` lines are a **change-set, not a write-set**. The api can be read but not
hooked, so the harness diffs state around the step and a register written with
the value it already held is invisible. See DECISIONS.md §D4 for why that is
not harmless and what closes the gap.

`FMR`/`FMW`/`FF` are maximal runs of consecutive bytes of one kind. A read is
classified as a fetch iff its address is the model's fetch cursor `FETCH_PC`
or the byte after it — which is exact for every fetch, because `fetch_iword`
reads two bytes at the cursor and only then advances it. The one imprecision,
stated because it is real: a *data* read that happens to target the next
unfetched instruction word is attributed to the fetch. It costs an `accesses`
entry, which is informative, and never changes a vector's `initial` or
`final`.

`EXC <n>` reports the vector number an exception took. The api does not expose
it — nothing a *program* can see says which vector it went through, so
`api.sail` is right not to invent an accessor — so the harness derives it: the
last four-byte read inside the 1 KiB vector table is the vector fetch, because
that read is the last thing exception processing does before committing the
handler's PC. It is consulted only when `api_step` reported an exception, so
an ordinary instruction loading from the vector table as data cannot be
mistaken for one. If no such read is found the harness says `EXC unknown`
rather than guessing, and the generator drops the candidate.

`ERR memory-tracking-overflow` means the step produced more than 512 memory
runs and the footprint is truncated. In practice a candidate went somewhere
wild. The step's *state* is still valid — only the footprint is incomplete —
so a caller may treat it as a rejection rather than a failure, but never as a
clean step: an unreported access is exactly the silence that produces a wrong
read-set.

---

## 5. Determinism

Same `RESET` + memory + `SET`s + `OPCODE` + `STEP` produces a byte-identical
response, always. The harness never consults wall-clock time, holds the
interrupt pins at their reset level, and advances nothing between steps.

The generator relies on this absolutely: read-set probing compares two runs
that differ in one element and attributes every difference to that element.

---

## 6. Throughput

Roughly 3,000 steps per second through the pipe on an ordinary machine, of
which the model is most of the cost.

Two things got it there, and both were larger than they look:

- **`FILL`.** A filled 64 KiB window sent as a `MEM` line is 131,072
  characters on every step, and probing runs hundreds of steps per vector.
- **`RESET` clears only what was written.** Zeroing all 16 MiB per command
  was a millisecond against a step's tens of microseconds, and it held
  throughput at about 900 steps a second — the harness was three times the
  cost of the model it was there to drive. The store now tracks the span
  anything has touched and clears that, which in practice is the test window.
