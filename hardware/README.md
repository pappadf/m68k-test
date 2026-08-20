# hardware/

A bare-metal runner for real 68000-family silicon. **Not started** — and
deliberately last.

## Why it is the point

Everything in this repository asserts conformance to a model that has never
been compared with hardware. The model's own README says so, and says that
measurements from real 68000-family hardware are the single most valuable
thing anyone could contribute. A hardware runner is what would upgrade the
claim from "conformance to the model" to "conformance to silicon", and its
disagreements would flow back into `m68k-sail` as the validation it asks for.

## What it would have to do

The vector format was designed with this in mind, and three of its decisions
exist for this runner rather than for the software one:

- **The memory window starts at address 0** and includes the exception vector
  table, because on a 68000 the table is there and cannot move
  (`docs/DECISIONS.md` §D7). A board with no RAM at zero cannot run the
  standard tier and must regenerate with a different window — which the format
  supports, since the window is provenance rather than a constant.
- **No vector writes inside the vector table**, so a suite cannot destroy the
  harness's own handlers halfway through.
- **Exception frames are compared as bytes**, so a runner does not have to
  know which of the family's eleven frame formats it is looking at.

The pieces still to design:

| Piece | Note |
|---|---|
| Supervisor-mode monitor | receives vector batches over serial, runs one instruction, reports state |
| Single-stepping | the trace bit is the obvious mechanism, but `sr.t` is held at 0 by every core vector precisely because tracing changes the outcome; the monitor must arrange the step without the vector seeing it |
| `flags.halted` vectors | a halted 68000 needs a reset; the monitor must either recover or report `skip` |
| `pstate` and `rsto` | a stopped processor and an RSTO pulse are pin-level facts, which is the one place a bare-metal runner can do *better* than an emulator |
| The reduced envelope | some state cannot be pinned on real silicon; RUNNING.md §3.5 already says a runner that randomizes less is still conforming, and this directory is where the subset gets documented |

## What would be needed from a contributor

Access to a machine, and patience. A 68000 with RAM at zero and a serial port
is enough to start; the family's later members are where the interesting
disagreements are, because that is where the manuals are least specific.
