"""Assembling a verified step into a sparse vector object."""

import unittest

from generator.core import vector
from generator.core.harness import StepResult
from generator.core.readset import Analysis, SelfFuzzResult
from generator.core.state import CODE_BASE, State


def _analysis(final_regs, writes, reads, mem_reads=(), accesses=(),
              exception=None, final_mem=None):
    final = State()
    final.regs.update(final_regs)
    if final_mem:
        for addr, data in final_mem:
            final.write_bytes(addr, data)
    result = StepResult(final=final, writes=set(writes),
                        accesses=list(accesses), exception=exception)
    return Analysis(baseline=result, writes=set(writes), reads=set(reads),
                    mem_reads=list(mem_reads),
                    selffuzz=SelfFuzzResult(ok=True, trials=8),
                    probe_steps=0, inconclusive=[])


def _initial(**regs):
    s = State()
    s.fill(1)
    s.set("pc", CODE_BASE)
    for k, v in regs.items():
        s.set(k.replace("__", "."), v)
    return s


#: A 68000's element set, as the harness would report it.
PRESENT_68000 = {"pc", "sr.t", "sr.s", "sr.i", "sr.x", "sr.n", "sr.z",
                 "sr.v", "sr.c", "usp", "isp", "pstate", "rsto"} \
    | {f"d{i}" for i in range(8)} | {f"a{i}" for i in range(7)}


class TestBuild(unittest.TestCase):
    def _add_vector(self):
        initial = _initial(d0=5, d1=7, sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final.update({"pc": CODE_BASE + 2, "d1": 12})
        a = _analysis(final, writes={"pc", "d1", "sr.z"}, reads={"d0", "d1"})
        return vector.build(a, initial, b"\xd2\x00", "add 0000",
                            "add.b d0,d1", "add", 0)

    def test_initial_is_the_read_set_plus_what_every_vector_states(self):
        v = self._add_vector()
        self.assertEqual(v["initial"]["d"], {"0": "0x00000005", "1": "0x00000007"})
        self.assertEqual(v["initial"]["pc"], "0x00001000")
        self.assertEqual(set(v["initial"]["sr"]), {"t", "s", "i"})

    def test_sr_m_is_omitted_on_a_machine_without_it(self):
        # A 68000 has no master stack pointer and no M bit; naming one
        # would produce a vector that cannot be replayed.
        v = self._add_vector()
        self.assertNotIn("m", v["initial"]["sr"])

    def test_final_carries_the_write_set(self):
        v = self._add_vector()
        self.assertEqual(v["final"]["d"], {"1": "0x0000000C"})
        self.assertEqual(v["final"]["pc"], "0x00001002")
        self.assertIn("z", v["final"]["sr"])

    def test_pc_is_always_in_final(self):
        # A branch to itself leaves PC unchanged, so it never appears in
        # the change-set; the format still requires it.
        initial = _initial(sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final["pc"] = CODE_BASE
        a = _analysis(final, writes=set(), reads=set())
        v = vector.build(a, initial, b"\x60\xfe", "bra 0000", "bra.s -2",
                         "bra", 0)
        self.assertEqual(v["final"]["pc"], "0x00001000")

    def test_exception_is_explicit_null(self):
        v = self._add_vector()
        self.assertIn("exception", v)
        self.assertIsNone(v["exception"])

    def test_undefined_is_present_even_when_empty(self):
        self.assertEqual(self._add_vector()["undefined"], [])


class TestUndefinedInteraction(unittest.TestCase):
    def test_undefined_elements_are_removed_from_final(self):
        initial = _initial(d0=0x99, d1=0x01, sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final.update({"pc": CODE_BASE + 2, "d1": 0x00, "sr.n": 1, "sr.z": 0})
        a = _analysis(final, writes={"pc", "d1", "sr.n", "sr.z", "sr.c"},
                      reads={"d0", "d1", "sr.x"})
        v = vector.build(a, initial, b"\xc3\x00", "abcd 0000",
                         "abcd d0,d1", "abcd", 0)
        self.assertEqual(v["undefined"], ["sr.n", "sr.v"])
        self.assertNotIn("n", v["final"].get("sr", {}))

    def test_a_frame_is_stated_around_its_undefined_ccr_byte(self):
        # CHK traps on a 68000: the frame at 0x7FFA carries SR then PC,
        # and the CCR byte at 0x7FFB holds flags the manual leaves
        # undefined.  It must be neither asserted nor covered.
        initial = _initial(d0=0x00, d1=0xFFFF_FFFF, sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final.update({"pc": 0x0818, "isp": 0x7FFA, "sr.s": 1, "sr.i": 7,
                      "sr.n": 1, "sr.z": 0, "sr.v": 0, "sr.c": 0})
        frame = bytes.fromhex("2708" "00001002")
        a = _analysis(final, writes={"pc", "isp", "sr.n", "sr.z", "sr.v", "sr.c"},
                      reads={"d0", "d1"}, exception=6,
                      accesses=[__import__("generator.core.harness",
                                           fromlist=["Access"]).Access("write", 0x7FFA, 6)],
                      final_mem=[(0x7FFA, frame)])
        v = vector.build(a, initial, b"\x41\x81", "chk 0000",
                         "chk.w d1,d0", "chk", 0)
        self.assertIn("mem:0x00007FFB+1", v["undefined"])
        self.assertEqual(v["final"]["mem"],
                         [{"addr": "0x00007FFA", "bytes": "27"},
                          {"addr": "0x00007FFC", "bytes": "00001002"}])
        # The write-set names the stated pieces and the undefined byte:
        # every element in `final` is a listed write, and the byte was
        # written too.
        for elem in ("mem:0x00007FFA+1", "mem:0x00007FFB+1", "mem:0x00007FFC+4"):
            self.assertIn(elem, v["writes"])
        self.assertNotIn("mem:0x00007FFA+6", v["writes"])

    def test_undefined_need_not_be_written(self):
        # The model's placeholder for several undefined flags is "leave
        # the old value alone", which produces no write at all — and the
        # vector must still tell a runner not to check it.
        initial = _initial(sr__s=1, sr__i=7, sr__v=1)
        final = {name: 0 for name in PRESENT_68000}
        final.update({"pc": CODE_BASE + 2, "sr.v": 1})
        a = _analysis(final, writes={"pc", "sr.v"}, reads={"d0", "d1"})
        v = vector.build(a, initial, b"\x80\xc1", "divu 0000",
                         "divu.w d1,d0", "divu", 0)
        self.assertEqual(v["undefined"], ["sr.n", "sr.z"])


class TestMemory(unittest.TestCase):
    def test_initial_mem_excludes_the_instruction_bytes(self):
        # The instruction is carried in `opcode` and placed by the
        # runner; repeating it in initial.mem would state it twice.
        initial = _initial(sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final["pc"] = CODE_BASE + 4
        a = _analysis(final, writes={"pc"}, reads=set(),
                      mem_reads=[(CODE_BASE, 4), (0x2000, 2)])
        v = vector.build(a, initial, b"\x4e\x71\x4e\x71", "n 0", "nop",
                         "nop", 0)
        addrs = [e["addr"] for e in v["initial"].get("mem", [])]
        self.assertNotIn("0x00001000", addrs)
        self.assertIn("0x00002000", addrs)

    def test_partial_overlap_keeps_the_uncovered_half(self):
        initial = _initial(sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final["pc"] = CODE_BASE + 2
        a = _analysis(final, writes={"pc"}, reads=set(),
                      mem_reads=[(CODE_BASE, 4)])
        v = vector.build(a, initial, b"\x4e\x71", "n 0", "nop", "nop", 0)
        entries = v["initial"].get("mem", [])
        self.assertEqual([e["addr"] for e in entries], ["0x00001002"])


class TestExceptionObject(unittest.TestCase):
    def test_names_the_vector(self):
        initial = _initial(sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final["pc"] = 0x0000080C
        a = _analysis(final, writes={"pc", "isp"}, reads=set(), exception=3)
        v = vector.build(a, initial, b"\x4a\xfc", "x 0", "illegal",
                         "illegal", 0)
        self.assertEqual(v["exception"],
                         {"vector": 3, "name": "address-error",
                          "pc_after": "0x0000080C"})

    def test_trap_vectors_are_named_by_number(self):
        self.assertEqual(vector._vector_name(35), "trap-3")
        self.assertEqual(vector.VECTOR_NAMES[8], "privilege-violation")

    def test_no_stacked_sr_field(self):
        # An m68k frame carries the SR at the point the exception is
        # taken, not the SR the instruction started with, so any such
        # field would be wrong for exactly the vectors it explained.
        initial = _initial(sr__s=1, sr__i=7)
        final = {name: 0 for name in PRESENT_68000}
        final["pc"] = 0x800
        a = _analysis(final, writes={"pc"}, reads=set(), exception=32)
        v = vector.build(a, initial, b"\x4e\x40", "t 0", "trap #0", "trap", 0)
        self.assertEqual(set(v["exception"]), {"vector", "name", "pc_after"})


if __name__ == "__main__":
    unittest.main()
