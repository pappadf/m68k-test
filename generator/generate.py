#!/usr/bin/env python3
"""Generation pipeline driver.

Turns the encoding catalogue and the value libraries into verified sparse
vectors:

    candidate encoding + candidate state
        -> one step in the model (harness)
        -> exact memory footprint, observed register write-set
        -> probed register read-set
        -> self-fuzz verification of the sparseness claim
        -> screening against the model's own open questions
        -> sparse vector
        -> provenance-stamped file

A candidate is dropped — loudly, with a counted reason — rather than
emitted whenever anything about it is not trustworthy: an address outside
the test memory window, a decode the model calls illegal or reserved, a
stub the model deliberately does not implement, or a self-fuzz failure.
Silence about a dropped candidate would be indistinguishable from
coverage.

Usage:
    python3 generator/generate.py --cpu 68000 --instruction add --count 8
    python3 generator/generate.py --cpu 68020 --fpu 68881 --out vectors/smoke
    python3 generator/generate.py --list --cpu 68040 --fpu 68040
"""

from __future__ import annotations

import argparse
import random
import sys
from collections import Counter
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from generator.core import emit, vector  # noqa: E402
from generator.core.harness import (CPUS, FPUS, FootprintOverflow,  # noqa: E402
                                    Harness, HarnessError)
from generator.core.readset import analyze, observable  # noqa: E402
from generator.core.state import (CODE_BASE, DATA_BASE, DATA_END,  # noqa: E402
                                  STACK_TOP, VECTOR_TABLE,
                                  VECTOR_TABLE_END, WINDOW_BASE, WINDOW_SIZE,
                                  State, random_value)
from generator.encodings import table  # noqa: E402
from generator.encodings.extract import TIER_MACHINES, base_mnemonic  # noqa: E402
from generator.values import addresses as addrvals  # noqa: E402
from generator.values import fp as fpvals  # noqa: E402
from generator.values import integers as intvals  # noqa: E402

#: Where the exception vector table points.  Real addresses inside the
#: window, one per vector, so that a vector-taking candidate produces a
#: `final.pc` a hardware runner could actually install a handler at — and
#: so that read-set probing can tell one vector's entry from another's,
#: which a table full of the same value would hide.
HANDLER_BASE = 0x0000_0800

MAX_INSTR_BYTES = 22

#: Drawn per extension word.  Weighted toward values that put an
#: effective address inside the data area, because a candidate whose
#: address escapes the window is dropped and a pool that mostly missed
#: would make the drop rate the bottleneck rather than the coverage.
def _ext_word(rng: random.Random) -> int:
    roll = rng.random()
    if roll < 0.40:
        return rng.randrange(0, 0x20) * 2          # small displacement
    if roll < 0.65:
        # An absolute-short address, or a displacement large enough to
        # reach the data area from the code area — the same values serve
        # both, which is why they are one bucket.
        return rng.randrange(DATA_BASE, DATA_END, 2)
    if roll < 0.85:
        return rng.choice(intvals.all_corners()) & 0xFFFF
    return rng.getrandbits(16)


def _tail(rng: random.Random, n_words: int = 10) -> bytes:
    return b"".join(_ext_word(rng).to_bytes(2, "big") for _ in range(n_words))


def pick_encoding(rng: random.Random, h: Harness, cpu: str, fpu: str,
                  mnemonic: str) -> tuple[bytes, str, str] | None:
    """One candidate encoding of `mnemonic`, verified against the model.

    The catalogue supplies a seed; the seed is mutated blind and the
    model is asked what the result is.  Nothing here models m68k
    instruction fields — there is no honest way to, short of
    reimplementing the decoder and then being independently wrong about
    it — so register numbers, sizes, addressing modes and condition
    fields all fall out of "flip bits, ask, keep what still renders as
    the same instruction".
    """
    seeds = table.seeds(cpu, fpu, mnemonic)
    seed = rng.choice(seeds)
    code = seed if rng.random() < 0.25 else table.mutate(rng, seed)
    status, words, text = h.dis(CODE_BASE, code + _tail(rng))
    if not text or base_mnemonic(text) != mnemonic:
        return None
    if words < 1 or words * 2 > MAX_INSTR_BYTES:
        return None
    full = (code + _tail(rng))[: words * 2]
    # Re-ask with the bytes that will actually be executed: truncation
    # cannot change the decode, but the tail draw between the two calls
    # can, and a candidate whose `asm` does not describe its own bytes
    # would be worse than useless.
    status2, words2, text2 = h.dis(CODE_BASE, full)
    if status2 != status or words2 != words or text2 != text:
        return None
    return full, text, status


def build_state(rng: random.Random, cpu: str, fpu: str, seed: int) -> State:
    """A fully-specified candidate input state."""
    s = State()
    s.fill(seed)
    s.set("pc", CODE_BASE)

    # The exception vector table, at VBR = 0.  Installed explicitly
    # rather than left to the fill so that a taken vector lands somewhere
    # a hardware runner could put a handler.
    table_bytes = b"".join(
        (HANDLER_BASE + 4 * n).to_bytes(4, "big")
        for n in range((VECTOR_TABLE_END - VECTOR_TABLE) // 4))
    s.write_bytes(VECTOR_TABLE, table_bytes)

    # Supervisor most of the time, user sometimes: a privilege violation
    # is an ordinary outcome and one of the more valuable vectors in the
    # set, since it is the whole of an emulator's privilege model in one
    # instruction.
    s.set("sr.s", 0 if rng.random() < 0.2 else 1)
    s.set("sr.m", 0)
    s.set("sr.t", 0)
    s.set("sr.i", 7)
    for f in ("x", "n", "z", "v", "c"):
        s.set(f"sr.{f}", rng.getrandbits(1))

    pool = intvals.all_corners()
    for n in range(8):
        roll = rng.random()
        if roll < 0.45:
            s.set(f"d{n}", rng.choice(pool))
        elif roll < 0.65:
            s.set(f"d{n}", rng.choice(intvals.SHIFT_COUNTS))
        elif roll < 0.80:
            # Small, in-window values keep a data register usable as an
            # index without sending the address out of the window.
            s.set(f"d{n}", rng.randrange(0, 0x400))
        else:
            s.set(f"d{n}", rng.getrandbits(32))

    areg = addrvals.register_pool()
    corners = addrvals.alignment_corners()
    for n in range(7):
        if rng.random() < 0.2:
            s.set(f"a{n}", rng.choice(corners))
        else:
            s.set(f"a{n}", areg[n])
    for name in ("usp", "isp", "msp"):
        s.set(name, STACK_TOP)

    s.set("sfc", 5)
    s.set("dfc", 5)
    if fpu != "none":
        for n in range(8):
            s.set(f"fp{n}", rng.choice(fpvals.POOL))
        s.set("fpcr", rng.choice(fpvals.fpcr_values()))
        # FPSR is read-modify-write: its exception status and accrued
        # bytes are sticky, and several paths *clear* them.  Pinning it
        # at zero means the baseline can never show such a clear, and the
        # vector then tells a runner the register was untouched.  Half
        # the candidates start from zero anyway, because an FP vector
        # whose input status is zero is the one a human can check by
        # hand.
        s.set("fpsr", 0 if rng.random() < 0.5 else random_value(rng, "fpsr"))
        s.set("fpiar", 0)
    return s


#: The BCD instructions, and the byte offset their memory form reads
#: through -(An): one byte back, or two back through A7, which the
#: architecture keeps word-aligned [PRM 2.2.5].
BCD_MNEMONICS = ("abcd", "sbcd", "nbcd")


def place_bcd_operands(rng: random.Random, s: State) -> None:
    """Give a BCD candidate operands that are mostly BCD.

    A random byte is a valid packed-BCD byte less than half the time, so
    two random operands are both valid about one time in six — and a
    vector with an invalid digit asserts nothing, since the result is
    outside the instruction's definition and marked undefined.  The
    corner library has had BCD operands from the start; this puts them
    where the register form and the -(An) form will find them, valid
    digits most of the time and the invalid patterns now and then, so
    that the undefined marking is exercised without owning the file.
    """
    valid = [b for b in intvals.BCD_OPERANDS if (b & 0xF) <= 9 and (b >> 4) <= 9]
    def draw() -> int:
        pool = valid if rng.random() < 0.85 else intvals.BCD_OPERANDS
        return rng.choice(pool)
    for n in range(8):
        s.set(f"d{n}", (s.regs[f"d{n}"] & 0xFFFFFF00) | draw())
    for n in range(7):
        addr = (s.regs[f"a{n}"] - 1) & 0xFFFFFFFF
        if VECTOR_TABLE_END <= addr < WINDOW_BASE + WINDOW_SIZE:
            s.write_bytes(addr, bytes([draw()]))
    s.write_bytes(STACK_TOP - 2, bytes([draw()]))


def _recover(h: Harness, drops: Counter, mnemonic: str, exc: Exception) -> None:
    """Count a harness failure and, if the process died, replace it.

    A model crash under one candidate must cost that candidate and
    nothing else.  Before this, a harness that died mid-analysis took the
    whole invocation with it — every mnemonic after the crashing one was
    lost, and the run reported nothing about them.
    """
    if h.alive():
        drops[f"harness-error:{exc}"] += 1
    else:
        drops[f"harness-crashed:{mnemonic}"] += 1
        print(f"  harness died under {mnemonic}; restarting: {exc}",
              file=sys.stderr)
        h.restart()


def footprint_ok(result, window: tuple[int, int]) -> str | None:
    """Why this step's memory footprint disqualifies the candidate, if it does."""
    base, size = window
    for acc in result.accesses:
        if not (base <= acc.addr and acc.addr + acc.width <= base + size):
            return "address-outside-window"
    for acc in result.mem_writes():
        if acc.addr < VECTOR_TABLE_END:
            # A vector whose *outcome* is rewriting the exception vector
            # table would destroy a hardware runner's handlers.  It is a
            # legitimate instruction and an illegitimate test.
            return "writes-vector-table"
    return None


def generate_instruction(h: Harness, rng: random.Random, cpu: str, fpu: str,
                         mnemonic: str, count: int, window, seed0: int,
                         attempts_per: int = 40,
                         drops: Counter | None = None,
                         probe_trials: int = None,
                         selffuzz_trials: int = None,
                         screen_choices: bool = True) -> tuple[list[dict], bool]:
    """Vectors for one instruction, and whether any of them was non-normative."""
    drops = drops if drops is not None else Counter()
    out: list[dict] = []
    non_normative = False
    seen: set[bytes] = set()
    kwargs = {}
    if probe_trials:
        kwargs["probe_trials"] = probe_trials
    if selffuzz_trials:
        kwargs["selffuzz_trials"] = selffuzz_trials

    for attempt in range(count * attempts_per):
        if len(out) >= count:
            break
        picked = pick_encoding(rng, h, cpu, fpu, mnemonic)
        if picked is None:
            drops["decode-mismatch"] += 1
            continue
        opcode, asm, status = picked
        if opcode in seen:
            drops["duplicate-encoding"] += 1
            continue
        if status == "R":
            # A legal instruction whose *encoding* the manuals leave
            # reserved.  What the model reads such a field as is a
            # choice, so it can never be a normative vector.
            drops["reserved-encoding"] += 1
            non_normative = True
            continue

        vseed = seed0 + attempt
        initial = build_state(rng, cpu, fpu, vseed)
        if mnemonic in BCD_MNEMONICS:
            place_bcd_operands(rng, initial)
        try:
            baseline = h.step(initial, opcode)
        except FootprintOverflow:
            drops["footprint-overflow"] += 1
            continue
        except HarnessError as exc:
            _recover(h, drops, mnemonic, exc)
            continue

        if baseline.todo:
            drops["model-stub"] += 1
            continue
        if baseline.halted:
            # A double bus fault stops the machine.  It is a real
            # outcome, but not one a runner can compare state after and
            # not one a hardware harness survives.
            drops["halted"] += 1
            continue
        if baseline.exception_unknown:
            drops["exception-vector-unknown"] += 1
            continue
        reason = footprint_ok(baseline, window)
        if reason:
            drops[reason] += 1
            continue

        # Re-state the candidate sparsely before probing: everything but
        # the bytes it was seen to read comes back from the fill stream,
        # so self-fuzz's redraw really does move every byte the vector
        # claims cannot matter — including the 1 KiB vector table, which
        # would otherwise stay pinned merely because the generator wrote
        # it.
        probe = State(regs=dict(initial.regs))
        probe.fill(vseed)
        for acc in baseline.mem_reads():
            for off in range(acc.width):
                probe.mem[acc.addr + off] = initial.byte(acc.addr + off)
        try:
            recheck = h.step(probe, opcode)
        except FootprintOverflow:
            drops["unstable-under-sparse-restate"] += 1
            continue
        except HarnessError as exc:
            _recover(h, drops, mnemonic, exc)
            continue
        watch = set(baseline.writes)
        if observable(recheck, watch) != observable(baseline, watch):
            drops["unstable-under-sparse-restate"] += 1
            continue

        try:
            analysis = analyze(h, probe, opcode, seed=vseed, baseline=recheck,
                               **kwargs)
            if not analysis.ok:
                drops[f"self-fuzz:{analysis.selffuzz.first_divergence}"] += 1
                continue
            # Screened against the completed write-set, not the baseline
            # change-set: a choice whose only effect is on an element the
            # baseline happened to leave unchanged is still a choice.
            if screen_choices and _choice_sensitive(h, probe, opcode, recheck,
                                                    analysis.writes):
                drops["choice-dependent"] += 1
                non_normative = True
                continue
        except HarnessError as exc:
            _recover(h, drops, mnemonic, exc)
            continue

        seen.add(opcode)
        out.append(vector.build(analysis, probe, opcode,
                                name=f"{mnemonic} {len(out):04d}", asm=asm,
                                mnemonic=mnemonic, index=len(out)))
    return out, non_normative


def _choice_sensitive(h: Harness, initial: State, opcode: bytes, baseline,
                      watch: set[str]) -> bool:
    """Would this vector's outcome change under the other reading?

    m68k-sail records the places where two readings of the manuals are
    both defensible, and makes the ones it implements both ways
    selectable at run time.  A vector whose result depends on one of
    those is asserting the model's reading rather than the architecture,
    so it cannot be normative — it belongs in `model-choice/`
    (spec/FORMAT.md §9).

    Screening for it costs one step per choice per candidate and is the
    one check powerpc-test could not make at all, because its model had
    no such switch.
    """
    base_obs = observable(baseline, watch)
    defaults = h.choices()
    try:
        for ident, value in sorted(defaults.items()):
            alt = 0 if value else 1
            if ident in (0x0005, 0x0006, 0x0007, 0x0008):
                alt = value ^ 1     # version numbers: any other value
            h.set_choice(ident, alt)
            try:
                other = h.step(initial, opcode)
                changed = observable(other, watch) != base_obs
            except (FootprintOverflow, HarnessError):
                changed = True
            h.set_choice(ident, value)
            if changed:
                return True
    finally:
        for ident, value in defaults.items():
            h.set_choice(ident, value)
    return False


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--cpu", default="68000", choices=sorted(CPUS))
    ap.add_argument("--fpu", default="none", choices=sorted(FPUS))
    ap.add_argument("--all-machines", action="store_true",
                    help="generate for every family member a tier covers")
    ap.add_argument("--instruction", "-i", action="append",
                    help="limit to this mnemonic (repeatable)")
    ap.add_argument("--count", type=int, default=6,
                    help="vectors per instruction")
    ap.add_argument("--out", default="vectors/smoke", type=Path)
    ap.add_argument("--tier", default="smoke")
    ap.add_argument("--seed", type=lambda s: int(s, 0), default=0)
    ap.add_argument("--harness")
    ap.add_argument("--list", action="store_true",
                    help="list the instructions in the catalogue and exit")
    ap.add_argument("--probe-trials", type=int)
    ap.add_argument("--selffuzz-trials", type=int)
    ap.add_argument("--no-screen-choices", action="store_true")
    ap.add_argument("--uncompressed", action="store_true")
    ap.add_argument("--allow-dirty", action="store_true",
                    help="generate from an uncommitted tree; the files then "
                         "record that they were built from one")
    args = ap.parse_args(argv)

    machines = (list(TIER_MACHINES) if args.all_machines
                else [(args.cpu, args.fpu)])

    if args.list:
        for cpu, fpu in machines:
            names = table.mnemonics(cpu, fpu)
            print(f"{cpu}/{fpu}: {len(names)} instructions")
            print("  " + " ".join(names))
        return 0

    window = (WINDOW_BASE, WINDOW_SIZE)
    total_files = total_vectors = 0
    drops: Counter = Counter()

    for cpu, fpu in machines:
        names = args.instruction or table.mnemonics(cpu, fpu)
        kwargs = {"cpu": cpu, "fpu": fpu, "window": window}
        if args.harness:
            kwargs["binary"] = args.harness
        with Harness(**kwargs) as h:
            choices = h.choices()
            for mnemonic in names:
                try:
                    table.seeds(cpu, fpu, mnemonic)
                except KeyError:
                    drops[f"absent-on-{cpu}"] += 1
                    continue
                rng = random.Random(_mnemonic_seed(args.seed, mnemonic, cpu))
                vectors, saw_non_normative = generate_instruction(
                    h, rng, cpu, fpu, mnemonic, args.count, window,
                    seed0=_mnemonic_seed(args.seed, mnemonic, cpu),
                    drops=drops, probe_trials=args.probe_trials,
                    selffuzz_trials=args.selffuzz_trials,
                    screen_choices=not args.no_screen_choices)
                if not vectors:
                    drops[f"no-vectors:{mnemonic}"] += 1
                    print(f"  {cpu}/{fpu} {mnemonic}: no vectors", file=sys.stderr)
                    continue
                prov = emit.provenance(
                    tier=args.tier, instruction=mnemonic, count=len(vectors),
                    seed=args.seed, cpu=cpu, fpu=fpu,
                    choices={f"0x{k:04X}": v for k, v in choices.items()},
                    window=window, normative=True,
                    allow_dirty=args.allow_dirty)
                path = args.out / cpu / f"{table.escape(mnemonic)}.json"
                written = emit.write(path, prov, vectors,
                                     compress=not args.uncompressed)
                total_files += 1
                total_vectors += len(vectors)
                print(f"  {written}: {len(vectors)} vectors")

    print(f"\n{total_files} files, {total_vectors} vectors")
    if drops:
        print("dropped candidates, by reason:")
        for reason, n in drops.most_common(25):
            print(f"  {n:6d}  {reason}")
    return 0 if total_vectors else 1


def _mnemonic_seed(seed: int, mnemonic: str, cpu: str) -> int:
    """A per-instruction seed that does not depend on Python's salted hash."""
    acc = seed & 0xFFFF_FFFF
    for ch in f"{cpu}:{mnemonic}":
        acc = (acc * 1103515245 + ord(ch)) & 0xFFFF_FFFF
    return acc


if __name__ == "__main__":
    raise SystemExit(main())
