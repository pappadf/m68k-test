"""The encoding catalogue: what to build a candidate instruction out of.

`extract.py` harvests the catalogue from the model itself; this module
loads it and hands out candidates.  The catalogue is a **cache, not a
source of truth** — every candidate is re-checked against `DIS` before it
is used, so a stale table costs a rejected candidate, never a wrong
vector.
"""

from __future__ import annotations

import gzip
import json
import random
import re
from functools import lru_cache
from pathlib import Path

TABLE_DIR = Path(__file__).resolve().parent / "tables"

#: A mnemonic the model renders with a bracketed opmode — `fgen[0x05]` —
#: is not an instruction.  It is how the renderer names a coprocessor
#: opmode the manuals leave unspecified, and what the model does with one
#: is a choice rather than a requirement, so those encodings are
#: non-normative by construction (spec/FORMAT.md §9).
SYNTHETIC_RE = re.compile(r"[\[\]]")


@lru_cache(maxsize=None)
def load(cpu: str, fpu: str) -> dict:
    plain = TABLE_DIR / f"{cpu}-{fpu}.json"
    gz = TABLE_DIR / f"{cpu}-{fpu}.json.gz"
    if plain.exists():
        return json.loads(plain.read_text())
    if gz.exists():
        with gzip.open(gz, "rt") as fh:
            return json.load(fh)
    raise FileNotFoundError(
        f"no encoding catalogue for {cpu}/{fpu} at {plain} or {gz}.\n"
        f"Build it with:  python3 generator/encodings/extract.py "
        f"--cpu {cpu} --fpu {fpu}")


def mnemonics(cpu: str, fpu: str, normative_only: bool = True) -> list[str]:
    table = load(cpu, fpu)["instructions"]
    names = sorted(table)
    if normative_only:
        names = [n for n in names if not SYNTHETIC_RE.search(n)]
    return names


def seeds(cpu: str, fpu: str, mnemonic: str) -> list[bytes]:
    table = load(cpu, fpu)["instructions"]
    if mnemonic not in table:
        raise KeyError(f"{mnemonic!r} is not in the {cpu}/{fpu} catalogue")
    return [bytes.fromhex(s) for s in table[mnemonic]]


def escape(mnemonic: str) -> str:
    """The file name for a mnemonic (spec/FORMAT.md §1.2).

    Every character outside `[a-z0-9]` is escaped.  In the family's
    rendered mnemonics the only ones that occur are `.` — which the model
    does not actually produce at the base level, since sizes are stripped
    — and the brackets of a synthetic name.  The rule is stated and
    implemented anyway rather than assumed away, because a mnemonic set
    that grows a punctuation character should produce a rejected file
    name, not a surprising one.
    """
    out = []
    for ch in mnemonic:
        if ch.isdigit() or ("a" <= ch <= "z"):
            out.append(ch)
        elif ch == ".":
            out.append("_dot")
        else:
            out.append(f"_x{ord(ch):02x}")
    return "".join(out)


def mutate(rng: random.Random, code: bytes, bits: int = 3) -> bytes:
    """Flip a few bits of a candidate encoding.

    Deliberately blind.  The generator does not model m68k instruction
    fields — there is no honest way to, short of reimplementing the
    decoder and then being wrong about it independently — so it perturbs
    the bytes and asks `DIS` whether the result is still the same
    instruction.  Register numbers, sizes, addressing modes and condition
    fields all fall out of that without anything here knowing they exist,
    and a mutation that lands on a different instruction is simply
    rejected.
    """
    raw = bytearray(code)
    for _ in range(rng.randint(1, bits)):
        i = rng.randrange(len(raw))
        raw[i] ^= 1 << rng.randrange(8)
    return bytes(raw)
