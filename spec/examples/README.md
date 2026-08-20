# Worked examples

`python3 spec/validate.py --selftest` validates every file here and requires
each `invalid-*` one to be **rejected**. That is what keeps the validator
honest: a validator that has quietly stopped validating passes an ordinary run
and fails this one.

Each invalid file breaks exactly one rule, so a failure names one thing.

## Valid

| File | What it shows |
|---|---|
| `add.json` | The ordinary shape: a sparse `initial`, a sparse `final`, no memory, no exception |
| `address-error.json` | An exception as an ordinary outcome — the group-0 stack frame as bytes in `final.mem`, the handler address read from the vector table in `initial.mem`, and the stack pointer as a plain output |
| `trap.json` | `trap #n`, the simplest exception the family has |
| `abcd-undefined.json` | Output category 3: `sr.n` and `sr.v` are listed as undefined and therefore absent from `final` |

`address-error.json` is worth reading closely. It is a `clr.l` that faults on
its write, and the SR the frame carries already has Z set — the instruction had
updated the condition codes before the fault. That is why the format carries no
`sr_before` field (FORMAT.md §4.6): the obvious value would have been wrong for
exactly the vectors it existed to explain.

## Deliberately invalid

| File | Rule broken |
|---|---|
| `invalid-opcode-in-mem.json` | `initial.mem` covers the instruction's own bytes; they are carried in `opcode` and placed by the runner (§5) |
| `invalid-hex-width.json` | A 32-bit register written with two hex digits instead of eight (§2) |
| `invalid-undefined-and-final.json` | An element in both `final` and `undefined` — stating a value and stating that no value is defined (§4.8) |
| `invalid-element-absent-on-machine.json` | `sr.m` on a 68000, which has no master stack pointer and no M bit (§3) |
| `invalid-mem-outside-window.json` | A `mem` entry outside `provenance.mem_window` (§7.2) |
| `invalid-exception-mismatch.json` | `exception.pc_after` disagreeing with `final.pc` (§4.6) |
| `invalid-writes-omits-final.json` | `final` states an element that `writes` does not list (§4.4) |
| `invalid-provenance-count.json` | `provenance.count` disagreeing with the number of vectors (§8) |
| `invalid-odd-pc.json` | An odd `initial.pc`, which is an address error before any instruction is fetched (§4.2) |

They are the *validator's* fixtures, not the schema's: several break rules JSON
Schema cannot express and are perfectly valid against it, which is why
`.github/scripts/validate-schema.py` skips them.
