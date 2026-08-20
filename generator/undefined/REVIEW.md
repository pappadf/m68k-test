# The undefined map, and what it does not yet cover

`entries.py` marks output category 3 — locations an instruction writes
whose value the architecture does not define (spec/RUNNING.md §5).  This
file records where the map stands against its source, so that "not
marked" is never confused with "checked and defined".

## The source

m68k-sail tags every place it had to invent an answer with `TODO(hw)` in
[`model/choices.sail`](../../m68k-sail/model/choices.sail) — twenty tags
at the pinned commit.  That tag is the model's own statement that a value
is a placeholder rather than a requirement, which makes it the right
input to this map.

## Covered

| Model tag | Instructions | Elements | Citation |
|---|---|---|---|
| BCD condition codes | `abcd`, `sbcd`, `nbcd` | `sr.n`, `sr.v` | PRM 4-3, 4-179, 4-141 |
| divide overflow flags | `divu`, `divs`, `divul`, `divsl` | `sr.n`, `sr.z` (only when V is set) | PRM 4-93, 4-97 |
| `CHOICE_chk_clears_zvc` | `chk` | `sr.z`, `sr.v`, `sr.c` on a trap; all four with no trap | PRM 4-69 |
| `CHOICE_chk2_undefined_nv` | `chk2`, `cmp2` | `sr.n`, `sr.v` | PRM 4-71, 4-83 |

## Not covered — the work-list

These are model tags whose undefinedness a vector could reach but which
the map does not mark yet.  Until each is either marked or shown to be
unreachable in a core-family vector, a vector touching it may assert a
value the architecture does not require, and a correct emulator could
fail on it.  That is the honest position, and it is why vectors are
versioned, correctable artifacts.

- **`CHOICE_cas2_overlap_sequential`** — CAS2 with operands that overlap
  in memory.  The generator does not yet build overlapping CAS2 operands,
  so the case is currently unreachable rather than mismarked; the
  generator must exclude it deliberately once it can.
- **`CHOICE_68000_ignores_scale_bits`**, **the full-format reserved
  I/IS rows**, **`CHOICE_reserved_ext_fields_ignored`** — these are
  undefined *encodings* rather than undefined outputs.  They are handled
  the other way round: the model reports such a word as decode status
  `R`, and the generator routes it to `model-choice/` rather than marking
  an element (spec/FORMAT.md §9).
- **Bit-field offsets outside 0–31 with a register offset** — the manual
  never says what happens; the model takes the offset modulo 32.  A
  vector that uses a register offset ≥ 32 is therefore non-normative and
  should be routed, not marked.
- **The FPU state-frame version byte** and **the 040 denormal-operand
  question** — reachable only through FSAVE/FRESTORE and the unimplemented
  instruction path; neither is generated yet.
- **The interrupt-frame and the group-0 frame's internal fields** on
  members whose manuals leave them undefined — needs a frame-field-level
  vocabulary the format does not have, since `mem` is byte-granular and a
  frame field is not separately nameable.  Marking whole frame *bytes*
  as undefined is possible today and is the likely answer.
