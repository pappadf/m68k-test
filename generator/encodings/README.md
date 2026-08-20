# generator/encodings/

Where candidate instructions come from.

## Why there is no field model here

powerpc-test derives its candidates from per-instruction field models parsed
out of the model's `encdec` clauses. That approach cannot be transplanted, and
m68k-sail says why in its own design notes: m68k decode is **contextual** —
extension words are fetched as they are discovered, their interpretation
depends on the CPU model, and several encodings change meaning by addressing
mode. That is exactly why its decoder is a plain function rather than a
bidirectional mapping, and it is why a field model written here would be a
second implementation of the decoder, able to be wrong on its own.

So the catalogue is **harvested from the model** instead:

- `extract.py` sweeps the 65,536 operation words through the model's `dis`,
  once per extension-word fill, plus a dense sweep of the first extension word
  for the coprocessor formats (where `fadd` and `fsin` differ only there).
  Output is `tables/<cpu>-<fpu>.json.gz`.
- `table.py` loads a catalogue and hands out seeds, and `mutate()` flips a few
  bits of one.
- The generator then asks `dis` whether the mutated bytes are still the same
  instruction, and keeps them only if they are.

Register numbers, sizes, addressing modes and condition fields all fall out of
that without anything here knowing they exist. **A stale catalogue costs a
rejected candidate, never a wrong vector**, because every candidate is
re-verified against the live model before it is used.

## The catalogue is a cache

It is checked in because building it takes about half a minute per family
member, and CI would otherwise pay that on every job. It is not a source of
truth. `make encodings` rebuilds it; do that when the model's decoder changes,
and expect the diff to be reviewable — a mnemonic appearing or disappearing is
exactly the kind of change a decoder edit should show.

## Base mnemonics

`base_mnemonic()` implements spec/FORMAT.md §1.1: the rendered mnemonic with
the operand-size suffix removed. Size is a field of the encoding, so `add.b`,
`add.w` and `add.l` are one instruction; a condition code is not, so `beq` and
`bne` are two.

A mnemonic the renderer produces with brackets — `fgen[0x05]` — is not an
instruction at all. It is how the model names a coprocessor opmode the manuals
leave unspecified, and `table.mnemonics()` filters those out of the normative
set by default.
