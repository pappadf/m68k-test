# generator/values/

Boundary values, and why each one exists.

Branch coverage is blind to data corners. One `add.l` covers the same branches
whatever its operands, and yet the operand that breaks an emulator is almost
always a specific one: the carry across bit 31, the value one step from a sign
boundary, a shift count of exactly zero. Every list in this directory says,
per group, which bug class it exists to catch, because a boundary-value list
whose rationale is lost becomes a list nobody dares change.

| Module | Subject |
|---|---|
| `integers.py` | Integer corners at all three operand sizes, shift counts, BCD digit patterns, divisors |
| `addresses.py` | In-window address pools and the alignment corners where the family splits |
| `fp.py` | Extended-precision operands, including the classes no IEEE format has |
| `bins.py` | Functional coverage bins: the combinations a tier is trying to reach |

## Two m68k-specific concerns

**Operand size is a field, not a different instruction.** Byte, word and long
forms share an encoding, so an emulator that computes its flags from the full
32-bit result rather than the operand's size fails *only* on the narrow forms.
Every corner group therefore carries its values at all three widths.

**The extended format is not a double.** An FPU data register holds a sign, a
15-bit exponent, an **explicit** integer bit and a 63-bit fraction. That
explicit bit makes several classes representable that no IEEE format has —
unnormalized numbers, pseudo-denormals, pseudo-infinities and pseudo-NaNs —
and each of them is a place where an implementation that stores extended
values as doubles gets a different answer, and nowhere else does it show.
`fp.py` names every one of them.
