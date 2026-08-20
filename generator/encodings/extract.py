#!/usr/bin/env python3
"""Build the encoding catalogue by asking the model what words decode to.

powerpc-test had to parse its model's `encdec` clauses out of Sail to
learn which 32-bit words are which instruction.  m68k decode cannot be
read that way — it is contextual, extension words are fetched as they are
discovered, and several encodings change meaning by addressing mode,
which is exactly why m68k-sail's decoder is a plain function rather than
a bidirectional mapping.

So the catalogue is harvested instead of parsed.  m68k-sail exports
`dis`, which decodes and renders at an address and reports the model's
own decode status; the harness exposes it as the `DIS` command.  Sweeping
the operation-word space through it means the generator never holds a
second opinion about the decoder that could be wrong: **the oracle for
"what is this word?" is the same code that executes it.**

Two passes:

1. Every one of the 65536 operation words, against a handful of
   extension-word fills.  This finds every instruction whose identity is
   fixed by the operation word — the great majority.
2. A dense sweep of the *first extension word* for a few representative
   F-line operation words.  The coprocessor instructions put the
   operation in the extension word (fadd and fsin differ only there), so
   pass 1 sees them all as `fmove` and nothing else.

Output is a JSON catalogue per (cpu, fpu), listing sample encodings per
base mnemonic.  It is a **cache, not a source of truth**: every candidate
the generator builds from it is re-checked against `DIS` before it is
used, so a stale catalogue costs a rejected candidate, never a wrong
vector.

    python3 generator/encodings/extract.py --cpu 68020 --fpu 68881
"""

from __future__ import annotations

import argparse
import gzip
import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[2]))

from generator.core.harness import CPUS, FPUS, Harness  # noqa: E402
from generator.core.state import CODE_BASE  # noqa: E402

TABLE_DIR = Path(__file__).resolve().parent / "tables"

# Extension-word fills for pass 1.  The first three are m68k-sail's own
# sweep fills (model/harness.sail): all-clear, all-set, and a mixed
# pattern chosen so that the 020's full-format extension word comes out
# valid — which neither corner reaches.  The rest are arbitrary but
# fixed, to shake different rows out of the mode-dependent encodings.
PASS1_FILLS = (0x0000, 0xFFFF, 0x1B22, 0x4880, 0x0043, 0x7BC1)

# Representative F-line operation words for the pass-2 extension sweep.
# One per addressing-mode class the general coprocessor format allows, so
# that a mnemonic reachable only with a memory source is still found.
PASS2_OPWORDS = (0xF200, 0xF210, 0xF23C, 0xF238)

#: How many sample encodings to keep per mnemonic.  Enough that the
#: generator can pick a different register pair and addressing mode every
#: time without exhausting them; small enough that the catalogue stays a
#: few hundred kilobytes.
MAX_SEEDS = 96


def base_mnemonic(text: str) -> str:
    """The file-level instruction name: the rendered mnemonic without its
    operand-size suffix.

    Size is a *field* of the encoding, exactly as Rc and OE are fields in
    the PowerPC set, so `add.b`, `add.w` and `add.l` are one instruction
    and share a file (spec/FORMAT.md §1.1).  A condition code is not: the
    manuals write Bcc as one instruction, but the model renders `beq` and
    `bne`, and consumers expect per-mnemonic files, so those stay apart.
    """
    return text.split()[0].split(".")[0] if text else ""


def _seed_bytes(opword: int, ext: int, words: int) -> str:
    """The instruction's own bytes, as the catalogue stores them.

    Truncated to the length the model reports, so a seed is a complete
    instruction and never carries a neighbour's bytes.  Extension words
    past the first are the fill, which the generator replaces anyway.
    """
    raw = opword.to_bytes(2, "big") + ext.to_bytes(2, "big") * 10
    return raw[: 2 * max(1, words)].hex().upper()


def sweep(harness: Harness, progress=None) -> dict[str, list[str]]:
    found: dict[str, dict[str, None]] = {}

    def record(mnem: str, seed: str) -> None:
        found.setdefault(mnem, {})[seed] = None

    for fill in PASS1_FILLS:
        tail = fill.to_bytes(2, "big") * 10
        for opword in range(0x10000):
            status, words, text = harness.dis(
                CODE_BASE, opword.to_bytes(2, "big") + tail)
            if status not in ("O", "R") or not text:
                continue
            record(base_mnemonic(text), _seed_bytes(opword, fill, words))
        if progress:
            progress(f"pass 1 fill 0x{fill:04X}: {len(found)} mnemonics")

    for opword in PASS2_OPWORDS:
        for ext in range(0x10000):
            code = (opword.to_bytes(2, "big") + ext.to_bytes(2, "big")
                    + b"\x00" * 18)
            status, words, text = harness.dis(CODE_BASE, code)
            if status not in ("O", "R") or not text:
                continue
            raw = code[: 2 * max(1, words)]
            record(base_mnemonic(text), raw.hex().upper())
        if progress:
            progress(f"pass 2 opword 0x{opword:04X}: {len(found)} mnemonics")

    # Thin each mnemonic's seed list deterministically — evenly spaced
    # through the sorted encodings, so the sample spans the addressing
    # modes and register fields rather than clustering at the low end.
    out: dict[str, list[str]] = {}
    for mnem, seeds in sorted(found.items()):
        keys = sorted(seeds)
        if len(keys) > MAX_SEEDS:
            step = len(keys) / MAX_SEEDS
            keys = [keys[int(i * step)] for i in range(MAX_SEEDS)]
        out[mnem] = keys
    return out


def table_path(cpu: str, fpu: str) -> Path:
    return TABLE_DIR / f"{cpu}-{fpu}.json.gz"


def build(cpu: str, fpu: str, harness_bin=None, quiet: bool = False) -> dict:
    kwargs = {"cpu": cpu, "fpu": fpu}
    if harness_bin:
        kwargs["binary"] = harness_bin
    with Harness(**kwargs) as h:
        report = None if quiet else (lambda m: print(f"  {cpu}/{fpu}: {m}",
                                                    file=sys.stderr))
        instructions = sweep(h, report)
    return {"cpu": cpu, "fpu": fpu, "instructions": instructions}


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cpu", default="68000", choices=sorted(CPUS))
    ap.add_argument("--fpu", default="none", choices=sorted(FPUS))
    ap.add_argument("--all", action="store_true",
                    help="build every (cpu, fpu) pair the tiers use")
    ap.add_argument("--harness")
    ap.add_argument("-q", "--quiet", action="store_true")
    args = ap.parse_args(argv)

    pairs = [(c, f) for c, f in TIER_MACHINES] if args.all else [(args.cpu, args.fpu)]
    TABLE_DIR.mkdir(parents=True, exist_ok=True)
    for cpu, fpu in pairs:
        table = build(cpu, fpu, args.harness, args.quiet)
        path = table_path(cpu, fpu)
        with gzip.open(path, "wt", compresslevel=9) as fh:
            json.dump(table, fh, indent=1, sort_keys=True)
            fh.write("\n")
        n = sum(len(v) for v in table["instructions"].values())
        print(f"{path}: {len(table['instructions'])} mnemonics, {n} encodings")
    return 0


#: The family members a tier is generated for.  Every member gets its own
#: directory and its own files, because the same operation word is a
#: different instruction — or no instruction — on a different member.
TIER_MACHINES = (
    ("68000", "none"),
    ("68010", "none"),
    ("68020", "68881"),
    ("68030", "68882"),
    ("68040", "68040"),
)

if __name__ == "__main__":
    raise SystemExit(main())
