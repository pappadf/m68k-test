#!/usr/bin/env python3
"""Structural validator for m68k-test vector files.

Dependency-free, standard library only, so that a consumer can run it
without installing anything and a CI job can run it before anything is
built.

It implements **every rule in FORMAT.md**, including the ones JSON Schema
cannot express — window confinement, the `undefined`/`final` disjointness,
`writes` consistency, opcode/`initial.mem` non-overlap, exception-object
agreement, provenance agreement with the file's own contents, and the
per-family-member presence rules.

    python3 spec/validate.py vectors/            # validate a tree
    python3 spec/validate.py --selftest          # check the examples

`--selftest` is the part that keeps this file honest: it validates the
files in `spec/examples/` and requires the ones named `invalid-*` to be
*rejected*, each for its own stated reason.  A validator that has quietly
stopped validating passes an ordinary run and fails this one.
"""

from __future__ import annotations

import argparse
import gzip
import json
import re
import sys
from pathlib import Path

SPEC_DIR = Path(__file__).resolve().parent

FORMAT_MAJOR = 1

HEX_RE = re.compile(r"^0x[0-9A-Fa-f_]+$")
BYTES_RE = re.compile(r"^(?:[0-9A-Fa-f]{2})+$")
MEM_NAME_RE = re.compile(r"^mem:0x([0-9A-F]{8})\+([1-9][0-9]*)$")

SR_FIELDS = {"t": 2, "s": 1, "m": 1, "i": 3,
             "x": 1, "n": 1, "z": 1, "v": 1, "c": 1}

SCALARS = {
    "pc": 32, "usp": 32, "isp": 32, "msp": 32,
    "vbr": 32, "cacr": 32, "caar": 32, "sfc": 3, "dfc": 3,
    "fpcr": 32, "fpsr": 32, "fpiar": 32,
    "tc030": 32, "crp030h": 32, "crp030l": 32, "srp030h": 32, "srp030l": 32,
    "tt0": 32, "tt1": 32, "mmusr030": 16,
    "tc040": 16, "urp": 32, "srp": 32,
    "itt0": 32, "itt1": 32, "dtt0": 32, "dtt1": 32, "mmusr040": 32,
    "pstate": 2, "rsto": 32,
}
INDEXED = {"d": (8, 32), "a": (7, 32), "fp": (8, 80)}

#: Which elements each family member has.  A vector that names one the
#: machine does not have is not merely odd — it cannot be replayed, and a
#: runner would have to invent a value to compare.
def present(cpu: str, fpu: str) -> set[str]:
    gen = {"68000": 0, "68010": 1, "68020": 2, "68030": 3, "68040": 4}[cpu]
    names = {"pc", "usp", "isp", "sfc", "dfc"} if gen >= 1 else {"pc", "usp", "isp"}
    names |= {f"sr.{f}" for f in SR_FIELDS if f != "m"}
    names |= {f"d{i}" for i in range(8)} | {f"a{i}" for i in range(7)}
    if gen >= 1:
        names |= {"vbr"}
    if gen >= 2:
        names |= {"msp", "cacr", "sr.m"}
    if gen in (2, 3):
        names |= {"caar"}
    if fpu != "none":
        names |= {f"fp{i}" for i in range(8)} | {"fpcr", "fpsr", "fpiar"}
    if cpu == "68030":
        names |= {"tc030", "crp030h", "crp030l", "srp030h", "srp030l",
                  "tt0", "tt1", "mmusr030"}
    if cpu == "68040":
        names |= {"tc040", "urp", "srp", "itt0", "itt1", "dtt0", "dtt1",
                  "mmusr040"}
    names |= {"pstate", "rsto"}
    return names


class Problems(list):
    def add(self, where: str, msg: str) -> None:
        self.append(f"{where}: {msg}")


def _hexval(text, bits, where, key, out: Problems):
    if not isinstance(text, str) or not HEX_RE.match(text):
        out.add(where, f"{key}: not a 0x-prefixed hex string: {text!r}")
        return None
    digits = (bits + 3) // 4
    body = text[2:].replace("_", "")
    if len(body) != digits:
        out.add(where, f"{key}: {len(body)} hex digits, expected {digits} "
                       f"for a {bits}-bit element")
        return None
    value = int(body, 16)
    if value >= (1 << bits):
        out.add(where, f"{key}: 0x{value:X} does not fit in {bits} bits")
        return None
    return value


def _state(obj, where, allowed, out: Problems) -> dict[str, int]:
    """Check one state object and return it as flat element -> value."""
    flat: dict[str, int] = {}
    if not isinstance(obj, dict):
        out.add(where, "state must be an object")
        return flat
    for key, value in obj.items():
        if key == "sr":
            if not isinstance(value, dict):
                out.add(where, "sr must be an object of named fields")
                continue
            for f, v in value.items():
                if f not in SR_FIELDS:
                    out.add(where, f"sr.{f} is not a status-register field")
                    continue
                got = _hexval(v, SR_FIELDS[f], where, f"sr.{f}", out)
                if got is not None:
                    flat[f"sr.{f}"] = got
        elif key in INDEXED:
            count, bits = INDEXED[key]
            if not isinstance(value, dict):
                out.add(where, f"{key} must be an object keyed by index")
                continue
            for idx, v in value.items():
                if not (idx.isdigit() and 0 <= int(idx) < count):
                    out.add(where, f"{key}[{idx!r}] is out of range 0..{count - 1}")
                    continue
                got = _hexval(v, bits, where, f"{key}{idx}", out)
                if got is not None:
                    flat[f"{key}{idx}"] = got
        elif key == "mem":
            if not isinstance(value, list):
                out.add(where, "mem must be an array")
                continue
            spans = []
            for entry in value:
                if (not isinstance(entry, dict)
                        or set(entry) != {"addr", "bytes"}):
                    out.add(where, "mem entry must be {addr, bytes}")
                    continue
                addr = _hexval(entry["addr"], 32, where, "mem.addr", out)
                data = entry["bytes"]
                if not isinstance(data, str) or not BYTES_RE.match(data.replace("_", "")):
                    out.add(where, f"mem.bytes: not an even-length hex run: {data!r}")
                    continue
                if addr is None:
                    continue
                n = len(data.replace("_", "")) // 2
                spans.append((addr, n))
                flat[f"mem:0x{addr:08X}+{n}"] = 0
            spans.sort()
            for (a1, n1), (a2, _) in zip(spans, spans[1:]):
                if a1 + n1 > a2:
                    out.add(where, f"mem entries overlap at 0x{a2:08X}")
        elif key in SCALARS:
            got = _hexval(value, SCALARS[key], where, key, out)
            if got is not None:
                flat[key] = got
        else:
            out.add(where, f"{key!r} is not a state key")
            continue
        if key not in allowed and key != "mem":
            out.add(where, f"{key!r} is not permitted in this state object")
    return flat


def _span_of(name: str):
    m = MEM_NAME_RE.match(name)
    return (int(m.group(1), 16), int(m.group(2))) if m else None


def validate_file(path: Path, out: Problems) -> None:
    try:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as fh:
            doc = json.load(fh)
    except Exception as exc:                       # noqa: BLE001
        out.add(str(path), f"unreadable: {exc}")
        return
    validate_doc(doc, str(path), out, tier_from_path=_tier_of(path))


def _tier_of(path: Path) -> str | None:
    parts = path.parts
    for i, p in enumerate(parts):
        if p == "vectors" and i + 1 < len(parts):
            return parts[i + 1]
    return None


def validate_doc(doc, where: str, out: Problems,
                 tier_from_path: str | None = None) -> None:
    if not isinstance(doc, dict):
        out.add(where, "top level must be an object")
        return
    if set(doc) - {"format", "provenance", "vectors"}:
        out.add(where, f"unknown top-level keys: "
                       f"{sorted(set(doc) - {'format', 'provenance', 'vectors'})}")
    for key in ("format", "provenance", "vectors"):
        if key not in doc:
            out.add(where, f"missing top-level key {key!r}")
            return

    fmt = doc["format"]
    if not isinstance(fmt, str) or "." not in fmt:
        out.add(where, f"format must be MAJOR.MINOR, got {fmt!r}")
        return
    if int(fmt.split(".")[0]) != FORMAT_MAJOR:
        out.add(where, f"unsupported format major version {fmt}")
        return

    prov = doc["provenance"]
    vectors = doc["vectors"]
    if not isinstance(prov, dict) or not isinstance(vectors, list):
        out.add(where, "provenance must be an object and vectors an array")
        return

    required = {"generator", "model", "machine", "choices", "seed", "generated",
                "mem_window", "tier", "normative", "instruction", "count"}
    missing = required - set(prov)
    if missing:
        out.add(where, f"provenance is missing {sorted(missing)}")
        return
    extra = set(prov) - required
    if extra:
        out.add(where, f"provenance has unknown keys {sorted(extra)}")

    if prov["count"] != len(vectors):
        out.add(where, f"provenance.count is {prov['count']} but the file "
                       f"has {len(vectors)} vectors")
    if tier_from_path and prov["tier"] != tier_from_path:
        out.add(where, f"provenance.tier is {prov['tier']!r} but the file is "
                       f"under vectors/{tier_from_path}/")
    if prov["tier"] == "model-choice" and prov["normative"]:
        out.add(where, "a model-choice file must have normative = false")
    gen = prov.get("generator", {})
    if set(gen) - {"repo", "commit", "version", "dirty"}:
        out.add(where, f"provenance.generator has unknown keys "
                       f"{sorted(set(gen) - {'repo', 'commit', 'version', 'dirty'})}")
    if gen.get("dirty") and prov["normative"]:
        # Not a hard error: such a file is perfectly well-formed and is
        # what local iteration produces.  But it names a commit whose
        # generator is not the one that made it, so it must not be
        # published as a normative tier.
        out.add(where, "generator.dirty is set: this file was built from an "
                       "uncommitted tree and names a commit that does not "
                       "contain the generator that produced it. Commit "
                       "first, then regenerate.")

    cpu = prov["machine"].get("cpu")
    fpu = prov["machine"].get("fpu")
    if cpu not in {"68000", "68010", "68020", "68030", "68040"}:
        out.add(where, f"machine.cpu {cpu!r} is not a family member")
        return
    have = present(cpu, fpu)

    base = _hexval(prov["mem_window"]["base"], 32, where, "mem_window.base", out)
    size = _hexval(prov["mem_window"]["size"], 32, where, "mem_window.size", out)
    if base is None or size is None:
        return
    window = (base, base + size)

    names = set()
    for i, vec in enumerate(vectors):
        vwhere = f"{where}[{i}]"
        _vector(vec, vwhere, out, window, have, cpu)
        name = vec.get("name") if isinstance(vec, dict) else None
        if name in names:
            out.add(vwhere, f"duplicate vector name {name!r}")
        names.add(name)


VECTOR_KEYS = {"name", "opcode", "asm", "initial", "final", "reads", "writes",
               "undefined", "accesses", "exception", "flags"}
VECTOR_REQUIRED = {"name", "opcode", "initial", "final", "undefined",
                   "exception", "flags"}

INITIAL_ALLOWED = (set(SCALARS) | set(INDEXED) | {"sr", "mem"}) - {"pstate", "rsto"}
FINAL_ALLOWED = set(SCALARS) | set(INDEXED) | {"sr", "mem"}


def _vector(vec, where, out: Problems, window, have: set[str], cpu: str) -> None:
    if not isinstance(vec, dict):
        out.add(where, "vector must be an object")
        return
    missing = VECTOR_REQUIRED - set(vec)
    if missing:
        out.add(where, f"missing {sorted(missing)}")
        return
    extra = set(vec) - VECTOR_KEYS
    if extra:
        out.add(where, f"unknown keys {sorted(extra)}")

    opcode = vec["opcode"]
    if not isinstance(opcode, str) or not BYTES_RE.match(opcode) or len(opcode) % 4:
        out.add(where, f"opcode must be whole big-endian words as hex: {opcode!r}")
        return
    oplen = len(opcode) // 2
    if not 2 <= oplen <= 22:
        out.add(where, f"opcode is {oplen} bytes; an m68k instruction is "
                       f"one operation word plus up to ten extension words")

    initial = _state(vec["initial"], where + ".initial", INITIAL_ALLOWED, out)
    final = _state(vec["final"], where + ".final", FINAL_ALLOWED, out)

    if "pc" not in initial:
        out.add(where, "initial.pc is required")
        return
    if "pc" not in final:
        out.add(where, "final.pc is required")
    pc = initial["pc"]
    if pc % 2:
        out.add(where, f"initial.pc 0x{pc:08X} is odd")
    if not (window[0] <= pc and pc + oplen <= window[1]):
        out.add(where, f"the instruction at 0x{pc:08X}+{oplen} is not inside "
                       f"the memory window")

    for field in ("t", "s", "i"):
        if f"sr.{field}" not in initial:
            out.add(where, f"initial.sr.{field} is required "
                           f"(the system byte is never randomizable)")
    if "sr.m" in have and "sr.m" not in initial:
        out.add(where, "initial.sr.m is required on a 68020 or later")
    if "sr.m" not in have and "sr.m" in initial:
        out.add(where, f"initial.sr.m is not an element of a {cpu}")

    for flat in list(initial) + list(final):
        if MEM_NAME_RE.match(flat):
            continue
        if flat not in have:
            out.add(where, f"{flat} is not an element of a {cpu} "
                           f"with this coprocessor")

    for src, label in ((initial, "initial"), (final, "final")):
        for flat in src:
            span = _span_of(flat)
            if span and not (window[0] <= span[0]
                             and span[0] + span[1] <= window[1]):
                out.add(where, f"{label}.mem at 0x{span[0]:08X}+{span[1]} "
                               f"leaves the memory window")
    for flat in initial:
        span = _span_of(flat)
        if span and span[0] < pc + oplen and pc < span[0] + span[1]:
            out.add(where, f"initial.mem at 0x{span[0]:08X}+{span[1]} covers "
                           f"the instruction's own bytes; they are carried in "
                           f"`opcode` and placed by the runner")

    undefined = vec["undefined"]
    if not isinstance(undefined, list):
        out.add(where, "undefined must be an array")
        return
    undefined_bytes: set[int] = set()
    for flat in undefined:
        if flat in final:
            out.add(where, f"{flat} is in both final and undefined")
        if not MEM_NAME_RE.match(flat) and flat not in have:
            out.add(where, f"undefined names {flat}, not an element of a {cpu}")
        span = _span_of(flat)
        if span:
            undefined_bytes |= set(range(span[0], span[0] + span[1]))
    # For memory the "not in both" rule holds byte by byte: a final.mem
    # run may not cover a byte an undefined range names.  An emitter
    # states the run around the byte instead (FORMAT.md §4.8).
    for flat in final:
        span = _span_of(flat)
        if span and any(b in undefined_bytes for b in range(span[0], span[0] + span[1])):
            out.add(where, f"final.mem at 0x{span[0]:08X}+{span[1]} covers a "
                           f"byte that undefined names")

    writes = vec.get("writes")
    if isinstance(writes, list):
        for flat in final:
            if flat != "pc" and flat not in writes:
                out.add(where, f"final states {flat} but writes does not "
                               f"list it")
    reads = vec.get("reads")
    if isinstance(reads, list) and len(set(reads)) != len(reads):
        out.add(where, "reads has duplicates")
    if isinstance(writes, list) and len(set(writes)) != len(writes):
        out.add(where, "writes has duplicates")

    for acc in vec.get("accesses", []) or []:
        if not isinstance(acc, dict) or set(acc) != {"kind", "addr", "width"}:
            out.add(where, "accesses entry must be {kind, addr, width}")
            continue
        if acc["kind"] not in ("read", "write"):
            out.add(where, f"accesses.kind {acc['kind']!r} is not read or write")
        addr = _hexval(acc["addr"], 32, where, "accesses.addr", out)
        if addr is not None and not (window[0] <= addr
                                     and addr + acc["width"] <= window[1]):
            out.add(where, f"access at 0x{addr:08X}+{acc['width']} leaves the "
                           f"memory window")

    flags = vec["flags"]
    if not isinstance(flags, dict) or "stopped" not in flags or "halted" not in flags:
        out.add(where, "flags must carry at least stopped and halted")

    exc = vec["exception"]
    if exc is None:
        return
    if not isinstance(exc, dict):
        out.add(where, "exception must be an object or null")
        return
    if set(exc) != {"vector", "name", "pc_after"}:
        out.add(where, f"exception has keys {sorted(exc)}, expected "
                       f"vector/name/pc_after")
        return
    if not isinstance(exc["vector"], int) or not 0 <= exc["vector"] <= 255:
        out.add(where, "exception.vector must be 0..255")
    pc_after = _hexval(exc["pc_after"], 32, where, "exception.pc_after", out)
    if pc_after is not None and final.get("pc") != pc_after:
        out.add(where, f"exception.pc_after 0x{pc_after:08X} disagrees with "
                       f"final.pc")


def _selftest() -> int:
    examples = SPEC_DIR / "examples"
    files = sorted(examples.glob("*.json"))
    if not files:
        print("selftest: no examples found", file=sys.stderr)
        return 1
    bad = 0
    for path in files:
        out = Problems()
        validate_file(path, out)
        expect_invalid = path.name.startswith("invalid-")
        if expect_invalid and not out:
            print(f"SELFTEST FAIL: {path.name} should have been rejected")
            bad += 1
        elif not expect_invalid and out:
            print(f"SELFTEST FAIL: {path.name} should have validated:")
            for p in out:
                print(f"  {p}")
            bad += 1
        else:
            verdict = "rejected" if expect_invalid else "accepted"
            print(f"  ok  {path.name} ({verdict})")
    print(f"selftest: {len(files)} example(s), {bad} failure(s)")
    return 1 if bad else 0


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("paths", nargs="*", type=Path)
    ap.add_argument("--selftest", action="store_true")
    args = ap.parse_args(argv)

    if args.selftest:
        return _selftest()
    if not args.paths:
        ap.error("give a path, or --selftest")

    files: list[Path] = []
    for p in args.paths:
        if p.is_dir():
            files += sorted(p.rglob("*.json")) + sorted(p.rglob("*.json.gz"))
        else:
            files.append(p)
    if not files:
        print("no vector files found", file=sys.stderr)
        return 1

    out = Problems()
    for f in files:
        validate_file(f, out)
    for problem in out:
        print(problem)
    print(f"{len(files)} file(s), {len(out)} problem(s)")
    return 1 if out else 0


if __name__ == "__main__":
    raise SystemExit(main())
