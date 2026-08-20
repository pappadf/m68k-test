# generator/undefined/

Output category 3: locations an instruction writes whose value the
**architecture** does not define (spec/RUNNING.md §5). A runner must neither
check them nor assume them unchanged.

Getting this list wrong costs in both directions — marking too much weakens
the vector, marking too little makes a *correct* emulator fail — so the map is
short, cited, and mechanically sourced.

## Where the entries come from

Not from judgement here. m68k-sail already had to decide what to compute in
each of these places, and it recorded every such decision as a `choices.sail`
entry tagged `TODO(hw)`: *the manual says undefined and means it; here is the
placeholder; only hardware settles it.* That tag is the model's own admission
that a value is a choice rather than a requirement, which makes it the right
input to this map.

[`REVIEW.md`](REVIEW.md) is the ledger: which of the model's twenty tags the
map covers, and which it does not yet, so that "not marked" is never confused
with "checked and defined".

## One rule that differs from powerpc-test

An entry in `undefined` **need not** appear in `writes`. The m68k's most common
shape of undefinedness is a condition code the manual leaves open and whose
model placeholder is *leave the old value alone* — which produces no write at
all. A runner that then treated the element as untouched would compare it
against its own randomized value and fail a correct emulator that wrote a
different, equally legal answer. Undefinedness is a property of the
architecture, not of what this model happened to do.
