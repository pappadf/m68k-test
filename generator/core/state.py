"""Canonical M68000-family architected state: vocabulary and encoding.

The element names, their widths and their **order** are the closed
vocabulary of docs/DECISIONS.md §3.  The harness (harness/src/state.c),
the reference runner, the spec and this generator all speak it, and
nothing may add a name without changing that document first.

Verified against m68k-sail commit 21d46b9 (model/state.sail,
model/api.sail, model/mem.sail, model/step.sail).
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# --- Element table ----------------------------------------------------------

# The status register, by field.  Splitting SR is the same decision the
# sibling project powerpc-test took for XER and FPSCR, and for the same
# reason: sparseness is the value proposition, so the finer the
# granularity the more a runner may randomize.  The split is not
# arbitrary — it falls exactly on the architectural line between the
# CCR (the user byte, ordinary data-dependent flags) and the system byte
# (privilege, trace and interrupt mask, which change what the instruction
# *means* rather than what it computes).
SR_FIELDS = {
    "t": (14, 2),   # T1,T0 — trace.  A 68000 has T1 only [UM000 6.3.7]
    "s": (13, 1),   # supervisor
    "m": (12, 1),   # master/interrupt state, 68020+ [UM020 2.2]
    "i": (8, 3),    # interrupt priority mask
    "x": (4, 1),
    "n": (3, 1),
    "z": (2, 1),
    "v": (1, 1),
    "c": (0, 1),
}

#: The system-byte fields.  Every vector states all four in `initial`
#: (spec/FORMAT.md §4.2); none of them is ever randomized.
SR_SYSTEM_FIELDS = ("t", "s", "m", "i")
SR_CCR_FIELDS = ("x", "n", "z", "v", "c")


def _build_elements() -> dict[str, int]:
    """Flat element name -> width in bits, in canonical order.

    Insertion order is the canonical order and is normative twice: the
    harness emits `S` lines in it, and a runner reports "the first
    differing element" in it (spec/RUNNING.md §10) so that two runs of
    one failure name the same element.

    `sr.*` precedes the stack pointers because writing SR can change
    which of USP/ISP/MSP the A7 encoding aliases (model/state.sail), so
    a harness that applied the stack pointers first would have them
    swapped out from under it.
    """
    e: dict[str, int] = {"pc": 32}
    for name, (_lsb, w) in SR_FIELDS.items():
        e[f"sr.{name}"] = w
    for n in range(8):
        e[f"d{n}"] = 32
    # a7 is deliberately absent: it is not storage of its own but an
    # alias for whichever of USP/ISP/MSP the S and M bits select
    # [UM020 2.2].  Naming both would give a vector two ways to state one
    # fact and two ways to disagree with itself.
    for n in range(7):
        e[f"a{n}"] = 32
    for name in ("usp", "isp", "msp"):
        e[name] = 32
    for name in ("vbr", "cacr", "caar"):
        e[name] = 32
    e["sfc"] = 3
    e["dfc"] = 3
    for n in range(8):
        e[f"fp{n}"] = 80
    for name in ("fpcr", "fpsr", "fpiar"):
        e[name] = 32
    for name in ("tc030", "crp030h", "crp030l", "srp030h", "srp030l",
                 "tt0", "tt1"):
        e[name] = 32
    e["mmusr030"] = 16
    e["tc040"] = 16
    for name in ("urp", "srp", "itt0", "itt1", "dtt0", "dtt1", "mmusr040"):
        e[name] = 32
    e["pstate"] = 2
    e["rsto"] = 32
    return e


ELEMENTS: dict[str, int] = _build_elements()

#: Canonical order as a list, for "first differing element" reporting.
ELEMENT_ORDER: list[str] = list(ELEMENTS)

MEM_ELEMENT_RE = re.compile(r"^mem:0x([0-9A-Fa-f]+)\+(\d+)$")

# Elements the harness reports but no vector may set as input, because
# there is no architectural way to *be* in that state at the start of an
# instruction: a stopped or halted processor does not execute one, and
# the RESET pin's pulse count is a thing the instruction emits.
OUTPUT_ONLY = frozenset({"pstate", "rsto"})


def is_element(name: str) -> bool:
    return name in ELEMENTS or MEM_ELEMENT_RE.match(name) is not None


def width_of(name: str) -> int:
    if name in ELEMENTS:
        return ELEMENTS[name]
    m = MEM_ELEMENT_RE.match(name)
    if m:
        return int(m.group(2)) * 8
    raise KeyError(f"unknown state element: {name!r}")


def mem_element(addr: int, width_bytes: int) -> str:
    return f"mem:0x{addr:08X}+{width_bytes}"


def sort_key(name: str) -> tuple:
    """Canonical ordering key: registers in table order, memory last."""
    if name in ELEMENTS:
        return (0, ELEMENT_ORDER.index(name), 0)
    m = MEM_ELEMENT_RE.match(name)
    if m:
        return (1, int(m.group(1), 16), int(m.group(2)))
    return (2, 0, 0)


# --- The randomization envelope --------------------------------------------

# Excluded from randomization, with the mandated default a runner must
# use when the vector does not list them (spec/RUNNING.md §3.3).  Every
# entry is here because a random value would change what the instruction
# *is*, not merely what it computes.
MANDATED_DEFAULTS: dict[str, int] = {
    # Trace.  T1 traces every instruction and T0 every change of flow
    # (model/step.sail), so a random value turns every vector into a
    # trace-exception vector.
    "sr.t": 0,
    # The MMU control surface.  TC[E] = 1 turns translation on, and then
    # every address in the vector is a logical address through a table
    # the vector never described.  That is the mmu/ family's subject.
    "tc030": 0, "crp030h": 0, "crp030l": 0, "srp030h": 0, "srp030l": 0,
    "tt0": 0, "tt1": 0, "mmusr030": 0,
    "tc040": 0, "urp": 0, "srp": 0,
    "itt0": 0, "itt1": 0, "dtt0": 0, "dtt1": 0, "mmusr040": 0,
    # The vector base register relocates the whole exception vector
    # table.  Held at zero so that the table is at address 0 on every
    # family member — which is where a 68000 has it and cannot move it.
    "vbr": 0,
    # Cache control.  The model has no cache contents, so these change
    # nothing it can compute; a hardware runner must not have caches
    # enabled under it either, and "off" is the only reproducible value.
    "cacr": 0, "caar": 0,
    # Outputs, not inputs.
    "pstate": 0, "rsto": 0,
}

#: Always listed in `initial`, never randomized, no default.
ALWAYS_LISTED = frozenset({"pc"} | {f"sr.{f}" for f in SR_SYSTEM_FIELDS})

#: Bits a randomized value MUST leave clear (spec/RUNNING.md §3.1): the
#: reserved bits of the FPU control registers — FPCR 31-16 and 3-0, FPSR
#: 31-28 and 2-0 [PRM 1.2.2, 1.2.3].  The manuals say two things about
#: whether a write to them sticks, and the model makes that selectable
#: (m68k-sail CHOICE_fp_ctrl_reserved_bits_ignored); an envelope that set
#: them would be asking every FPU vector that open question, and an
#: implementation that masks them on load would fail the untouched rule
#: on a register the instruction never looked at.
RESERVED_BITS: dict[str, int] = {"fpcr": 0xFFFF_000F, "fpsr": 0xF000_0007}


def random_value(rng, name: str) -> int:
    """A value for an unlisted element, drawn from inside the envelope."""
    bits = ELEMENTS[name]
    return rng.getrandbits(bits) & ~RESERVED_BITS.get(name, 0) & ((1 << bits) - 1)


def is_randomizable(name: str) -> bool:
    """Whether an unlisted element may be randomized for CORE-family vectors.

    The mmu/ family overrides this: there the translation state is listed
    input and is never randomizable, which is why spec/RUNNING.md defines
    the envelope per family rather than globally.
    """
    if name in MANDATED_DEFAULTS or name in ALWAYS_LISTED:
        return False
    return name in ELEMENTS


def format_value(name: str, value: int) -> str:
    """Hex string, 0x-prefixed and zero-padded to the element's full width."""
    bits = width_of(name)
    digits = max(1, (bits + 3) // 4)
    mask = (1 << bits) - 1
    return f"0x{value & mask:0{digits}X}"


def parse_value(text: str) -> int:
    return int(text.replace("_", ""), 16)


# --- The test memory window (decision D7) -----------------------------------

WINDOW_BASE = 0x0000_0000
WINDOW_SIZE = 0x0001_0000          # 64 KiB

VECTOR_TABLE = 0x0000_0000         # 256 vectors x 4 bytes, VBR = 0
VECTOR_TABLE_END = 0x0000_0400
CODE_BASE = 0x0000_1000            # every vector's `pc`
DATA_BASE = 0x0000_2000
DATA_END = 0x0000_7000
STACK_TOP = 0x0000_8000            # SPs start here; frames grow down


def in_window(addr: int, width: int = 1) -> bool:
    return WINDOW_BASE <= addr and addr + width <= WINDOW_BASE + WINDOW_SIZE


# --- The deterministic fill stream ------------------------------------------

_M64 = (1 << 64) - 1


def fill_next(state: int) -> tuple[int, int]:
    """One SplitMix64 draw: returns (value, next state).

    Bit-for-bit identical to `fill_next` in harness/src/mem.c.  That is
    the point: the generator has to know what is in the test window
    without the harness telling it, because a filled 64 KiB window sent
    as a `MEM` line is 131,072 characters on *every* step, and probing
    takes hundreds of steps per vector.
    """
    state = (state + 0x9E3779B97F4A7C15) & _M64
    z = state
    z = ((z ^ (z >> 30)) * 0xBF58476D1CE4E5B9) & _M64
    z = ((z ^ (z >> 27)) * 0x94D049BB133111EB) & _M64
    return z ^ (z >> 31), state


def fill_bytes(length: int, seed: int) -> bytes:
    """The first `length` bytes the harness's `FILL` writes for `seed`."""
    out = bytearray()
    s = seed
    while len(out) < length:
        w, s = fill_next(s)
        out += w.to_bytes(8, "little")
    return bytes(out[:length])


@dataclass
class State:
    """A (possibly sparse) machine state: element values plus memory bytes.

    `fill_seed` records that the whole test window was filled from the
    harness's `FILL` stream, so that `read_bytes` can answer for a byte
    nothing explicitly wrote.  A load from a zero-filled window would
    produce the same result wherever it read, and read-set probing would
    then never see that the instruction depends on its address register:
    perturbing the address changes nothing observable, and the emitted
    vector omits an input it genuinely reads.
    """

    regs: dict[str, int] = field(default_factory=dict)
    mem: dict[int, int] = field(default_factory=dict)
    fill_seed: int | None = None
    fill_base: int = WINDOW_BASE
    fill_size: int = WINDOW_SIZE
    _fill_cache: bytes | None = field(default=None, repr=False, compare=False)

    def copy(self) -> "State":
        s = State(dict(self.regs), dict(self.mem), self.fill_seed,
                  self.fill_base, self.fill_size)
        s._fill_cache = self._fill_cache
        return s

    def set(self, name: str, value: int) -> None:
        if not is_element(name):
            raise KeyError(f"unknown state element: {name!r}")
        self.regs[name] = value & ((1 << width_of(name)) - 1)

    def fill(self, seed: int, base: int = WINDOW_BASE,
             size: int = WINDOW_SIZE) -> None:
        self.fill_seed = seed
        self.fill_base = base
        self.fill_size = size
        self._fill_cache = fill_bytes(size, seed)

    def write_bytes(self, addr: int, data: bytes) -> None:
        for i, b in enumerate(data):
            self.mem[addr + i] = b

    def byte(self, addr: int) -> int:
        if addr in self.mem:
            return self.mem[addr]
        if (self._fill_cache is not None
                and self.fill_base <= addr < self.fill_base + self.fill_size):
            return self._fill_cache[addr - self.fill_base]
        return 0

    def read_bytes(self, addr: int, n: int) -> bytes:
        return bytes(self.byte(addr + i) for i in range(n))

    def diff(self, other: "State") -> list[str]:
        changed = [
            name
            for name in set(self.regs) | set(other.regs)
            if self.regs.get(name, 0) != other.regs.get(name, 0)
        ]
        for addr in set(self.mem) | set(other.mem):
            if self.byte(addr) != other.byte(addr):
                changed.append(mem_element(addr, 1))
        return sorted(changed, key=sort_key)


def sr_word(regs: dict[str, int]) -> int:
    """Pack the nine `sr.*` fields into the 16-bit status register."""
    w = 0
    for name, (lsb, width) in SR_FIELDS.items():
        w |= (regs.get(f"sr.{name}", 0) & ((1 << width) - 1)) << lsb
    return w


def sr_unpack(word: int) -> dict[str, int]:
    return {
        f"sr.{name}": (word >> lsb) & ((1 << width) - 1)
        for name, (lsb, width) in SR_FIELDS.items()
    }
