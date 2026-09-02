#!/usr/bin/env python3
"""A second, independent replayer — in Python, and deliberately not the C one.

The reference runner (`runners/reference/`) and this program do the same
job: establish a vector's input state, execute one instruction through
the model, and check the three output categories.  Having both is not
redundancy for its own sake.  A misunderstanding of the format has to
occur **twice, in two languages, written from the spec rather than from
each other**, to escape — and in the sibling project this exact
arrangement caught a real defect the C runner did not.

Where the two differ deliberately:

  - this one reads the vector's `reads`, `writes` and `accesses` and
    checks them for internal consistency, which a *conforming* runner
    must not do (spec/RUNNING.md §4.4 makes them informative);
  - it reports every difference rather than the first;
  - it is slower and does not care.

    python3 generator/replay.py vectors/smoke
    python3 generator/replay.py --replays 8 --seed 12345 vectors/smoke/68000
"""

from __future__ import annotations

import argparse
import gzip
import json
import random
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generator.core.harness import Harness  # noqa: E402
from generator.core.state import (ELEMENT_ORDER, ELEMENTS,  # noqa: E402
                                  MANDATED_DEFAULTS, OUTPUT_ONLY, State,
                                  is_randomizable, random_value)

INDEXED = {"d": ("d", 8), "a": ("a", 7), "fp": ("fp", 8)}


def flatten(state_obj: dict) -> tuple[dict[str, int], dict[int, int]]:
    """A JSON state object as (flat element -> value, address -> byte)."""
    regs: dict[str, int] = {}
    mem: dict[int, int] = {}
    for key, value in state_obj.items():
        if key == "sr":
            for f, v in value.items():
                regs[f"sr.{f}"] = int(v, 16)
        elif key in INDEXED:
            prefix, _ = INDEXED[key]
            for idx, v in value.items():
                regs[f"{prefix}{idx}"] = int(v, 16)
        elif key == "mem":
            for entry in value:
                addr = int(entry["addr"], 16)
                for i, b in enumerate(bytes.fromhex(entry["bytes"])):
                    mem[addr + i] = b
        else:
            regs[key] = int(value, 16)
    return regs, mem


def establish(vec: dict, present: set[str], rng: random.Random,
              window: tuple[int, int]) -> State:
    initial, initial_mem = flatten(vec["initial"])
    s = State()
    s.fill(rng.getrandbits(64), window[0], window[1])
    for name in ELEMENT_ORDER:
        # `pstate` and `rsto` are outputs: a reset establishes the only
        # input value they have, and the harness has no setter for them.
        if name not in present or name in OUTPUT_ONLY:
            continue
        if name in initial:
            s.regs[name] = initial[name]
        elif is_randomizable(name):
            s.regs[name] = random_value(rng, name)
        elif name in MANDATED_DEFAULTS:
            s.regs[name] = MANDATED_DEFAULTS[name]
    s.mem.update(initial_mem)
    return s


def check(vec: dict, before: State, after, present: set[str]) -> list[str]:
    """Every difference, in canonical order.  Not just the first."""
    final, final_mem = flatten(vec["final"])
    undefined = set(vec["undefined"])
    problems: list[str] = []

    for name in ELEMENT_ORDER:
        if name not in present or name in undefined:
            continue
        want = final.get(name, before.regs.get(name, 0))
        got = after.final.regs.get(name, 0)
        if want != got:
            problems.append(f"{name}: expected 0x{want:X}, observed 0x{got:X}")

    undefined_bytes = set()
    for name in undefined:
        if name.startswith("mem:"):
            addr = int(name[4:].split("+")[0], 16)
            width = int(name.split("+")[1])
            undefined_bytes |= set(range(addr, addr + width))

    # Only two sets of addresses can possibly differ: the bytes the model
    # actually changed, and the bytes the vector says should have changed.
    # Every other byte in the window is unchanged on both sides by
    # construction — the harness reports a complete change-set — so
    # scanning all 65,536 of them per replay is 65,000 comparisons of a
    # value against itself, and it made this replayer twenty times slower
    # than the C one for no additional check.
    for addr in sorted(set(after.final.mem) | set(final_mem)):
        if addr in undefined_bytes:
            continue
        want = final_mem.get(addr, before.byte(addr))
        got = after.final.mem.get(addr, before.byte(addr))
        if want != got:
            problems.append(f"mem:0x{addr:08X}+1: expected 0x{want:02X}, "
                            f"observed 0x{got:02X}")
    return problems


def consistency(vec: dict) -> list[str]:
    """Checks a conforming runner must NOT make, which is why they live here.

    `reads`, `writes` and `accesses` are informative (spec/FORMAT.md
    §4.4), so a runner may not derive a verdict from them — but the
    *generator* can be wrong about them, and nothing else looks.
    """
    problems = []
    writes = set(vec.get("writes", []))
    final, _ = flatten(vec["final"])
    if writes:
        for name in final:
            if name != "pc" and name not in writes and name not in vec["undefined"]:
                problems.append(f"final states {name} but writes omits it")
    for name in vec["undefined"]:
        if name in final:
            problems.append(f"{name} is in both final and undefined")
    reads, _ = flatten(vec["initial"])
    listed = set(vec.get("reads", []))
    for name in reads:
        if name in ("pc", "sr.t", "sr.s", "sr.m", "sr.i"):
            continue          # stated by every vector, read or not
        if listed and name not in listed:
            problems.append(f"initial states {name} but reads omits it")
    return problems


def replay_file(path: Path, seed: int, replays: int,
                harness_bin: str | None) -> tuple[int, int, list[str]]:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        doc = json.load(fh)
    prov = doc["provenance"]
    if int(doc["format"].split(".")[0]) != 1:
        return 0, 1, [f"{path}: unsupported format {doc['format']}"]
    cpu, fpu = prov["machine"]["cpu"], prov["machine"]["fpu"]
    window = (int(prov["mem_window"]["base"], 16),
              int(prov["mem_window"]["size"], 16))

    kwargs = {"cpu": cpu, "fpu": fpu, "window": window}
    if harness_bin:
        kwargs["binary"] = harness_bin
    failures: list[str] = []
    passed = 0
    with Harness(**kwargs) as h:
        # The harness reports exactly the elements this member has, so
        # one throwaway step establishes the presence set without this
        # program holding a second opinion about which registers a 68000
        # has.
        probe = State()
        probe.set("pc", window[0])
        present = set(h.step(probe, b"\x4e\x71").final.regs)
        for i, vec in enumerate(doc["vectors"]):
            for name, problem in ((vec["name"], p) for p in consistency(vec)):
                failures.append(f"{path} [{name}]: {problem}")
            for r in range(replays):
                # A function of (seed, file position, replay) only, so a
                # single failing replay reproduces without re-running the
                # vectors before it (spec/RUNNING.md §9).
                rng = random.Random(seed * 1000003 + i * 1009 + r)
                before = establish(vec, present, rng, window)
                opcode = bytes.fromhex(vec["opcode"])
                result = h.step(before, opcode)
                problems = check(vec, before, result, present)
                if problems:
                    failures.append(
                        f"{path} [{vec['name']}] {vec.get('asm', '')} "
                        f"seed={seed} replay={r}:")
                    failures += [f"    {p}" for p in problems[:8]]
                else:
                    passed += 1
    return passed, len(failures), failures


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="+", type=Path)
    ap.add_argument("--seed", type=lambda s: int(s, 0), default=0)
    ap.add_argument("--replays", type=int, default=2)
    ap.add_argument("--harness")
    args = ap.parse_args(argv)

    files: list[Path] = []
    for p in args.paths:
        if p.is_dir():
            files += sorted(p.rglob("*.json")) + sorted(p.rglob("*.json.gz"))
        else:
            files.append(p)
    if not files:
        print("no vector files found", file=sys.stderr)
        return 1

    total_pass = 0
    all_failures: list[str] = []
    for f in files:
        passed, _, failures = replay_file(f, args.seed, args.replays, args.harness)
        total_pass += passed
        all_failures += failures
    for line in all_failures[:200]:
        print(line)
    print(f"\n{len(files)} file(s): {total_pass} replay(s) passed, "
          f"{len(all_failures)} problem(s)")
    return 1 if all_failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
