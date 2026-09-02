"""Turn one analysed step into a sparse vector object.

Everything the vector asserts comes from the analysis: `initial` is the
derived read-set, `final` the observed write-set, `undefined` the map's
answer for this outcome.  Nothing here decides what an instruction does.
"""

from __future__ import annotations

from ..undefined.entries import Context, undefined_for
from .harness import StepResult
from .readset import Analysis
from .state import (ELEMENT_ORDER, MEM_ELEMENT_RE, SR_SYSTEM_FIELDS, State,
                    format_value, mem_element, sort_key)


def _coalesce_ranges(ranges: list[tuple[int, int]]) -> list[tuple[int, int]]:
    """Merge overlapping or touching (addr, width) pairs."""
    if not ranges:
        return []
    out: list[list[int]] = []
    for addr, width in sorted(ranges):
        if out and addr <= out[-1][0] + out[-1][1]:
            end = max(out[-1][0] + out[-1][1], addr + width)
            out[-1][1] = end - out[-1][0]
        else:
            out.append([addr, width])
    return [(a, w) for a, w in out]


def _state_object(regs: dict[str, int], mem: list[tuple[int, bytes]]) -> dict:
    """Render a flat element map as the nested JSON state object."""
    obj: dict = {}
    sr: dict[str, str] = {}
    for name in ELEMENT_ORDER:
        if name not in regs:
            continue
        value = regs[name]
        if name.startswith("sr."):
            sr[name[3:]] = format_value(name, value)
        elif name[0] == "d" and name[1:].isdigit():
            obj.setdefault("d", {})[name[1:]] = format_value(name, value)
        elif name[0] == "a" and name[1:].isdigit():
            obj.setdefault("a", {})[name[1:]] = format_value(name, value)
        elif name.startswith("fp") and name[2:].isdigit():
            obj.setdefault("fp", {})[name[2:]] = format_value(name, value)
        else:
            obj[name] = format_value(name, value)
    if sr:
        obj["sr"] = sr
    if mem:
        obj["mem"] = [{"addr": f"0x{a:08X}", "bytes": b.hex().upper()}
                      for a, b in mem]
    return obj


def build(analysis: Analysis, initial: State, opcode: bytes, name: str,
          asm: str, mnemonic: str, index: int) -> dict:
    """Assemble the vector object for one verified step."""
    result: StepResult = analysis.baseline
    pc = initial.regs["pc"]
    # What this family member actually has.  The harness omits an absent
    # element from its state report entirely rather than reporting it as
    # zero, so the keys of the reported state *are* the presence set — a
    # 68000 has no master stack pointer and no `sr.m`, and a vector that
    # named one could not be replayed.
    present = set(result.final.regs)

    # --- initial: the read-set, plus what every vector always states ---
    init_regs: dict[str, int] = {"pc": pc}
    for field in SR_SYSTEM_FIELDS:
        if f"sr.{field}" in present:
            init_regs[f"sr.{field}"] = initial.regs.get(f"sr.{field}", 0)
    for elem in analysis.reads:
        if MEM_ELEMENT_RE.match(elem):
            continue
        init_regs[elem] = initial.regs.get(elem, 0)

    # Memory the instruction read, minus its own bytes: the instruction
    # is carried in `opcode` and the runner places it (decision D1), so
    # repeating it in `initial.mem` would state the same fact twice.
    read_ranges = _coalesce_ranges(list(analysis.mem_reads))
    init_mem: list[tuple[int, bytes]] = []
    for addr, width in read_ranges:
        for start, length in _subtract(addr, width, pc, len(opcode)):
            init_mem.append((start, initial.read_bytes(start, length)))

    # --- final: everything the step wrote -------------------------------
    fin_regs = {elem: result.final.regs.get(elem, 0) for elem in analysis.writes}
    fin_regs["pc"] = result.final.regs.get("pc", 0)
    write_ranges = _coalesce_ranges(
        [(a.addr, a.width) for a in result.mem_writes()])
    fin_mem = [(a, result.final.read_bytes(a, w)) for a, w in write_ranges]

    # --- undefined ------------------------------------------------------
    # Not intersected with the write-set, deliberately.  Where the
    # architecture leaves an output undefined the model still has to
    # compute something, and its placeholder for several of these is
    # "leave the old value alone" — which produces no write at all.  A
    # runner that then treated the element as untouched would compare it
    # against its own randomized value and fail a correct emulator that
    # wrote a different, equally legal answer.  Undefinedness is a
    # property of the architecture, not of what this model happened to
    # do, so it is listed either way (spec/FORMAT.md §4.8).
    ctx = Context(mnemonic=mnemonic, exception=result.exception,
                  final=result.final.regs, initial=initial.regs,
                  reads=frozenset(analysis.reads),
                  writes=frozenset(analysis.writes),
                  mem_reads={addr + off: initial.byte(addr + off)
                             for addr, width in read_ranges
                             for off in range(width)},
                  mem_writes=tuple(write_ranges),
                  present=frozenset(present))
    undefined = sorted(undefined_for(ctx), key=sort_key)
    for elem in undefined:
        fin_regs.pop(elem, None)
    # A byte that is undefined is not stated either: the rule that an
    # element is never in both `final` and `undefined` holds byte by
    # byte for memory (spec/FORMAT.md §4.8), so a written run with an
    # undefined byte inside it is stated around that byte — and `writes`
    # names the pieces, since every stated element must be a listed
    # write, plus the undefined bytes themselves, which were written too.
    holes = _undefined_bytes(undefined)
    fin_mem = _without(fin_mem, holes)
    written_mem = [(a, len(b)) for a, b in fin_mem]
    written_mem += [(a, w) for a, w in _coalesce_ranges(
        [(addr, 1) for addr, width in write_ranges
         for addr in range(addr, addr + width) if addr in holes])]

    vector = {
        "name": name,
        "opcode": opcode.hex().upper(),
        "asm": asm,
        "initial": _state_object(init_regs, init_mem),
        "final": _state_object(fin_regs, fin_mem),
        "reads": sorted(
            {e for e in analysis.reads if not MEM_ELEMENT_RE.match(e)}
            | {mem_element(a, w) for a, w in read_ranges}, key=sort_key),
        "writes": sorted(
            set(analysis.writes)
            | {mem_element(a, w) for a, w in written_mem}, key=sort_key),
        "undefined": undefined,
        "accesses": [
            {"kind": a.kind, "addr": f"0x{a.addr:08X}", "width": a.width}
            for a in result.data_accesses()
        ],
        "exception": _exception_object(result, initial),
        # Read from the processing state the step left behind, not from
        # what api_step returned.  A STOP instruction *executes* normally
        # and returns STEP_OK; the machine is only reported as stopped by
        # the step that finds it there, which is the step after the one
        # the vector describes.
        "flags": {
            "stopped": result.final.regs.get("pstate", 0) == 1,
            "halted": result.final.regs.get("pstate", 0) == 2 or result.halted,
        },
    }
    return vector


def _undefined_bytes(undefined: list[str]) -> set[int]:
    out: set[int] = set()
    for elem in undefined:
        m = MEM_ELEMENT_RE.match(elem)
        if m:
            addr, width = int(m.group(1), 16), int(m.group(2))
            out |= set(range(addr, addr + width))
    return out


def _without(mem: list[tuple[int, bytes]], holes: set[int]) -> list[tuple[int, bytes]]:
    """The memory runs with every byte in `holes` cut out."""
    if not holes:
        return mem
    out: list[tuple[int, bytes]] = []
    for addr, data in mem:
        start = None
        for i in range(len(data) + 1):
            inside = i < len(data) and (addr + i) not in holes
            if inside and start is None:
                start = i
            elif not inside and start is not None:
                out.append((addr + start, data[start:i]))
                start = None
    return out


def _subtract(addr: int, width: int, hole: int, hole_len: int):
    """(addr, width) minus the half-open range [hole, hole+hole_len)."""
    start, end = addr, addr + width
    hstart, hend = hole, hole + hole_len
    if hend <= start or hstart >= end:
        yield (start, width)
        return
    if start < hstart:
        yield (start, hstart - start)
    if hend < end:
        yield (hend, end - hend)


def _exception_object(result: StepResult, initial: State) -> dict | None:
    """The redundant, human-facing summary of an exception outcome.

    Redundant on purpose: everything in it is also in `final`, and
    `final` is what a runner compares.  It exists so a human or a filter
    can see which vector a test expects without decoding `final.pc`.

    It carries no copy of the stacked status register, and the reason is
    worth recording because an earlier draft did.  The SR an m68k frame
    carries is not the SR the instruction started with: `clr.l` that
    faults on its write has already set Z, and the frame shows the
    *updated* CCR.  A field called `sr_before` would therefore have been
    wrong for exactly the vectors it was meant to explain — and
    unverifiable, since deriving the right value means parsing the frame,
    which §4.6 deliberately refuses to do.  The frame is bytes in
    `final.mem`; that is the whole of it.
    """
    if result.exception is None:
        return None
    return {
        "vector": result.exception,
        "name": VECTOR_NAMES.get(result.exception, _vector_name(result.exception)),
        "pc_after": format_value("pc", result.final.regs.get("pc", 0)),
    }


#: The vector assignments of [UM000 Table 6-2] / [PRM 6-2].  Named so
#: that a report says "privilege violation" rather than "vector 8".
VECTOR_NAMES = {
    0: "reset-ssp", 1: "reset-pc", 2: "bus-error", 3: "address-error",
    4: "illegal-instruction", 5: "zero-divide", 6: "chk", 7: "trapv",
    8: "privilege-violation", 9: "trace", 10: "line-1010", 11: "line-1111",
    13: "coprocessor-protocol-violation", 14: "format-error",
    15: "uninitialized-interrupt",
    24: "spurious-interrupt",
    25: "autovector-1", 26: "autovector-2", 27: "autovector-3",
    28: "autovector-4", 29: "autovector-5", 30: "autovector-6",
    31: "autovector-7",
    48: "fp-branch-unordered", 49: "fp-inexact", 50: "fp-divide-by-zero",
    51: "fp-underflow", 52: "fp-operand-error", 53: "fp-overflow",
    54: "fp-signalling-nan", 55: "fp-unimplemented-data-type",
    56: "mmu-configuration-error", 57: "mmu-illegal-operation",
    58: "mmu-access-level-violation",
}


def _vector_name(vec: int) -> str:
    if 32 <= vec <= 47:
        return f"trap-{vec - 32}"
    if 64 <= vec <= 255:
        return f"user-{vec}"
    return f"vector-{vec}"
