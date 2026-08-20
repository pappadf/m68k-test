"""Address operands, confined to the test memory window.

Every address a core vector uses lies inside the window
(spec/FORMAT.md §7).  These pools exist so that a candidate lands there
by construction most of the time rather than by luck: the generator still
*checks* the footprint after the step and drops anything that escaped,
but a pool that mostly misses would make the drop rate the bottleneck.

The alignment corners are the interesting part on this family.  A word or
long access at an odd address is an address error on the 68000 and 68010
and merely slow on the 68020 and later — one of the sharpest behavioural
differences in the family, and one an emulator commonly gets wrong by
implementing the later rule everywhere.
"""

from __future__ import annotations

from ..core.state import (CODE_BASE, DATA_BASE, DATA_END, STACK_TOP,
                          VECTOR_TABLE_END)

#: Where an address register points by default: spread across the data
#: area so that two registers rarely alias, and long-aligned so that an
#: instruction is exercised on its ordinary path first.
def register_pool(count: int = 7) -> list[int]:
    span = (DATA_END - DATA_BASE) // (count + 1)
    return [DATA_BASE + span * (i + 1) & ~3 for i in range(count)]


#: Alignment corners inside the data area.  A vector built on one of
#: these is where the family splits: `+1` and `+3` fault on a 68000.
def alignment_corners(base: int = DATA_BASE + 0x400) -> list[int]:
    return [base, base + 1, base + 2, base + 3, base + 4]


#: Addresses at the edges of the window, where an emulator that masks or
#: wraps an address differently shows it.
def window_corners() -> list[int]:
    return [VECTOR_TABLE_END, CODE_BASE, DATA_BASE, DATA_END - 4,
            STACK_TOP - 4]
