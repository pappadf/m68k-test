"""Client for the m68k single-step harness (wire protocol v1).

The harness is a C driver in `harness/`, linked against the embeddable
model the pinned `m68k-sail` submodule produces (`make model`).  The
protocol is specified in docs/DECISIONS.md §4 and, as built, in
generator/HARNESS.md.

One process serves many steps.  That is the whole point: process
start-up is milliseconds and a step is microseconds, so a process per
candidate would cost two orders of magnitude, and read-set probing alone
runs hundreds of steps per emitted vector.
"""

from __future__ import annotations

import collections
import subprocess
import threading
from dataclasses import dataclass, field
from pathlib import Path

from .state import (WINDOW_BASE, WINDOW_SIZE, State, format_value,
                    mem_element, parse_value)

DEFAULT_HARNESS = Path(__file__).resolve().parents[2] / "harness" / "m68k-harness"

#: api_reset codes (model/api.sail).
CPUS = {"68000": 0, "68010": 1, "68020": 2, "68030": 3, "68040": 4}
FPUS = {"none": 0, "68881": 1, "68882": 2, "68040": 3}
CPU_NAMES = {v: k for k, v in CPUS.items()}
FPU_NAMES = {v: k for k, v in FPUS.items()}


@dataclass
class Access:
    """One recorded run of memory traffic.

    A *run*, not a bus cycle: the harness sees the model's byte-granular
    `phys_read_byte`/`phys_write_byte` calls and coalesces consecutive
    addresses of the same kind.  For a word or long operand that is
    exactly the bus cycle; for MOVEM it is one run covering the lot.
    Ordering and cycle structure are explicitly not claimed
    (spec/FORMAT.md §4.5).
    """

    kind: str  # "read" | "write" | "fetch"
    addr: int
    width: int

    def element(self) -> str:
        return mem_element(self.addr, self.width)


@dataclass
class StepResult:
    final: State
    writes: set[str] = field(default_factory=set)
    accesses: list[Access] = field(default_factory=list)
    exception: int | None = None      # vector number, or None
    exception_unknown: bool = False
    stopped: bool = False
    halted: bool = False
    todo: str | None = None
    errors: list[str] = field(default_factory=list)

    def data_accesses(self) -> list[Access]:
        """The instruction's own data traffic — everything but the fetch.

        Decision D1 places the instruction in memory and runs the real
        fetch, so the fetch is genuine; it is simply implied by every
        vector and stating it would be noise.
        """
        return [a for a in self.accesses if a.kind != "fetch"]

    def mem_reads(self) -> list[Access]:
        return [a for a in self.accesses if a.kind == "read"]

    def mem_writes(self) -> list[Access]:
        return [a for a in self.accesses if a.kind == "write"]

    def fetches(self) -> list[Access]:
        return [a for a in self.accesses if a.kind == "fetch"]


class HarnessError(RuntimeError):
    pass


class FootprintOverflow(HarnessError):
    """The harness could not record the step's full memory footprint.

    In practice this means the candidate's addresses went somewhere wild
    — a random address register pointing outside the test window — which
    the generator would discard anyway.  It is a class of its own because
    the step's *state* is still valid and only the footprint is
    truncated, so a caller may treat it as a rejection rather than a
    crash.  It must never be treated as a clean step: an unreported
    access is exactly the silence that produces a wrong read-set.
    """


class Harness:
    """A live single-step harness process.

    Use as a context manager; the process persists across steps so that
    a generation run pays start-up once.
    """

    def __init__(self, binary: Path | str = DEFAULT_HARNESS,
                 cpu: str = "68000", fpu: str = "none",
                 window: tuple[int, int] = (WINDOW_BASE, WINDOW_SIZE)):
        self.binary = Path(binary)
        if not self.binary.exists():
            raise HarnessError(
                f"harness binary not found: {self.binary}\n"
                "Build it with:  make harness   (needs Sail on PATH, e.g. "
                "export PATH=/opt/sail/bin:$PATH)"
            )
        self.cpu = cpu
        self.fpu = fpu
        self.window = window
        self.steps = 0
        self.restarts = 0
        self._spawn()

    def _spawn(self) -> None:
        self._proc = subprocess.Popen(
            [str(self.binary)],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE,
            stderr=subprocess.PIPE, text=True, bufsize=1,
        )
        # Drain stderr continuously, into a bounded buffer.
        #
        # The harness gives the *model* stderr, so that a diagnostic the
        # model prints on its own account cannot land in the middle of a
        # protocol response.  The model prints one per unimplemented
        # instruction it is asked to execute, and a generation run asks
        # for a great many — CALLM, RTM and the 6888x transcendentals are
        # a hundred and sixty candidates each.  A `subprocess.PIPE` that
        # nobody reads holds 64 KiB and then blocks its writer, and a
        # harness blocked writing to stderr never answers the STEP the
        # generator is waiting for: both processes sleep forever, using
        # no CPU, looking exactly like slow progress.  It stalled a full
        # 68020 run for a quarter of an hour before anyone noticed the
        # CPU time had stopped moving.
        self._stderr_tail: collections.deque[str] = collections.deque(maxlen=50)
        self._stderr_thread = threading.Thread(
            target=self._drain_stderr, daemon=True)
        self._stderr_thread.start()
        self._send(f"WINDOW 0x{self.window[0]:08X} 0x{self.window[1]:08X}")
        # Reset to the requested member immediately.  The harness starts
        # as a 68000 — it has to start as *something* — and `step` resets
        # before every step, so this looks redundant.  It is not: `dis`
        # does not reset, so before the first step every decode would be
        # answered by a 68000.  That is how a run asked for a 68020's
        # CMP2 rejected all 480 candidates as "not that instruction", and
        # it is how a word that decodes differently on two members could
        # have been labelled with the wrong one.
        self.reset()

    def _drain_stderr(self) -> None:
        try:
            for line in self._proc.stderr:
                self._stderr_tail.append(line.rstrip("\n"))
        except Exception:
            pass

    def stderr_tail(self) -> str:
        return "\n".join(self._stderr_tail)

    def __enter__(self) -> "Harness":
        return self

    def __exit__(self, *exc) -> None:
        self.close()

    def alive(self) -> bool:
        return self._proc.poll() is None

    def restart(self) -> None:
        """Replace a dead harness process with a fresh one.

        The model can die under a candidate — a Sail runtime failure, or
        the bignum library aborting on a shift it cannot allocate — and
        the process takes the pipe with it.  That is one candidate's
        problem: a caller that counts the candidate and restarts loses
        one vector, where a caller that gave up would lose the rest of
        the run.  Every step resets first, so a fresh process is
        indistinguishable from the old one.
        """
        self.close()
        self.restarts += 1
        self._spawn()

    def close(self) -> None:
        if self._proc.poll() is None:
            try:
                self._send("QUIT")
                self._proc.stdin.close()
                self._proc.wait(timeout=10)
            except Exception:
                self._proc.kill()
                self._proc.wait(timeout=10)
        for pipe in (self._proc.stdin, self._proc.stdout, self._proc.stderr):
            try:
                if pipe and not pipe.closed:
                    pipe.close()
            except Exception:
                pass

    # --- protocol ----------------------------------------------------------

    def _send(self, line: str) -> None:
        if self._proc.poll() is not None:
            raise HarnessError(
                f"harness exited (status {self._proc.returncode}). "
                f"stderr tail:\n{self.stderr_tail()}")
        self._proc.stdin.write(line + "\n")
        self._proc.stdin.flush()

    def _readline(self) -> str:
        line = self._proc.stdout.readline()
        if not line:
            raise HarnessError("harness closed output unexpectedly. "
                               f"stderr tail:\n{self.stderr_tail()}")
        return line.strip()

    def _read_response(self) -> StepResult:
        result = StepResult(final=State())
        while True:
            line = self._readline()
            if not line:
                continue
            tag, _, rest = line.partition(" ")
            if tag == "DONE":
                return result
            if tag == "S":
                name, _, value = rest.partition(" ")
                result.final.regs[name] = parse_value(value)
            elif tag == "M":
                addr_s, _, data = rest.partition(" ")
                result.final.write_bytes(parse_value(addr_s), bytes.fromhex(data))
            elif tag == "FW":
                result.writes.add(rest.strip())
            elif tag in ("FMR", "FMW", "FF"):
                addr_s, _, width_s = rest.partition(" ")
                kind = {"FMR": "read", "FMW": "write", "FF": "fetch"}[tag]
                result.accesses.append(Access(kind, parse_value(addr_s), int(width_s)))
            elif tag == "EXC":
                rest = rest.strip()
                if rest == "none":
                    result.exception = None
                elif rest == "unknown":
                    result.exception_unknown = True
                else:
                    result.exception = int(rest)
            elif tag == "STOP":
                result.stopped = True
            elif tag == "HALT":
                result.halted = True
            elif tag == "TODO":
                result.todo = rest.strip()
            elif tag == "ERR":
                result.errors.append(rest)
            else:
                # Record it and keep reading to `DONE`.  Raising here
                # would leave the rest of the response in the pipe, and
                # every command after it would read the previous one's
                # tail — which is how one stray line from the model used
                # to desynchronize a whole generation run.
                result.errors.append(f"unrecognized response line {line!r}")

    # --- public API --------------------------------------------------------

    def reset(self) -> None:
        self._send(f"RESET {CPUS[self.cpu]} {FPUS[self.fpu]}")

    def set_choice(self, ident: int, value: int) -> None:
        self._send(f"CHOICE 0x{ident:04X} 0x{value:08X}")

    def dis(self, addr: int, code: bytes | None = None) -> tuple[str, int, str]:
        """Decode and render at `addr`; returns (status, words, text).

        `status` is one of the model's own decode statuses: `O` a defined
        encoding, `R` a legal instruction whose encoding the manuals
        leave reserved, `I` illegal, `F` a fault while decoding, `T` a
        deliberately unmodelled stub (model/step.sail's `dis_parts`).

        This is the generator's **encoding oracle**.  powerpc-test had to
        parse the model's `encdec` clauses out of Sail to learn what a
        word decodes to; m68k-sail exports `dis`, so the model answers
        the question itself and the generator never has a second opinion
        about the decoder to be wrong with.
        """
        if code is not None:
            self._send(f"MEM 0x{addr:08X} {code.hex().upper()}")
        self._send(f"DIS 0x{addr:08X}")
        line = self._readline()
        if not line.startswith("D "):
            raise HarnessError(f"expected a D line, got {line!r}")
        body = line[2:]
        status, words, text = body[0], int(body[1], 16), body[3:]
        return status, words, text

    def step(self, initial: State, opcode: bytes) -> StepResult:
        """Run one instruction from a fully-specified initial state.

        Always resets first, so a step depends on nothing but its
        arguments — which is what makes generation reproducible and
        read-set probing sound.
        """
        self.reset()
        if initial.fill_seed is not None:
            self._send(f"FILL 0x{initial.fill_base:08X} "
                       f"0x{initial.fill_size:08X} 0x{initial.fill_seed:016X}")
        for addr, data in _coalesce(initial.mem):
            self._send(f"MEM 0x{addr:08X} {data.hex().upper()}")
        for name in sorted(initial.regs):
            self._send(f"SET {name} {format_value(name, initial.regs[name])}")
        # Decision D1: the instruction goes into memory at PC and the
        # unmodified step() fetches it, so the fetch, the IR latch (which
        # the 68000's group-0 stack frame carries) and decode are all the
        # model's real ones.
        self._send(f"OPCODE {opcode.hex().upper()}")
        self._send("STEP")
        self.steps += 1
        result = self._read_response()

        # `M` lines report only bytes that *changed*, so a store writing
        # the value already present leaves no trace and `final` would
        # read back as zero.  Backfill every written range from the
        # initial memory, or a vector records an expected byte of 00 for
        # a store that actually wrote 0xA0 and fails every runner that
        # does not happen to start from zeros.
        for acc in result.mem_writes():
            for off in range(acc.width):
                addr = acc.addr + off
                if addr not in result.final.mem:
                    result.final.mem[addr] = initial.byte(addr)

        if result.errors:
            joined = "; ".join(result.errors)
            if any("memory-tracking-overflow" in e for e in result.errors):
                raise FootprintOverflow(joined)
            raise HarnessError("harness reported errors: " + joined)
        return result

    def choices(self) -> dict[int, int]:
        """The model choices this build is making (m68k-sail choices.sail).

        Read from the model rather than configured here, so that a file's
        provenance cannot claim a reading the vectors were not produced
        under.
        """
        self._send("CHOICES")
        out: dict[int, int] = {}
        while True:
            line = self._readline()
            if line == "DONE":
                return out
            _, ident, value = line.split()
            out[int(ident, 16)] = int(value, 16)

    def elements(self) -> list[tuple[str, int]]:
        self._send("ELEMENTS")
        out = []
        while True:
            line = self._readline()
            if line == "DONE":
                return out
            _, name, bits = line.split()
            out.append((name, int(bits)))


def _coalesce(mem: dict[int, int]) -> list[tuple[int, bytes]]:
    """Group a byte map into contiguous (address, bytes) runs."""
    if not mem:
        return []
    runs: list[tuple[int, bytes]] = []
    addrs = sorted(mem)
    start = prev = addrs[0]
    buf = bytearray([mem[start]])
    for a in addrs[1:]:
        if a == prev + 1:
            buf.append(mem[a])
        else:
            runs.append((start, bytes(buf)))
            start, buf = a, bytearray([mem[a]])
        prev = a
    runs.append((start, bytes(buf)))
    return runs
