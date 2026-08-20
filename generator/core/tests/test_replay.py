"""Negative controls for the second replayer.

A replayer that reports nothing makes every green run meaningless, and
that failure mode is invisible from a passing suite.  These tests corrupt
a real vector three ways and require each corruption to be caught.

`generator/replay.py` is the *second* opinion in this repository — the C
reference runner is the first — so it is exactly the component whose
silent failure nobody else would notice.
"""

import copy
import gzip
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
REPLAY = ROOT / "generator" / "replay.py"
HARNESS = ROOT / "harness" / "m68k-harness"

_candidates = sorted((ROOT / "vectors" / "smoke").rglob("add.json.gz"))
SAMPLE = _candidates[0] if _candidates else None

REASON = "needs a built harness and a generated tier (make harness generate)"


def _run(doc) -> int:
    with tempfile.TemporaryDirectory() as tmp:
        path = os.path.join(tmp, "vector.json")
        with open(path, "w") as fh:
            json.dump(doc, fh)
        return subprocess.run(
            [sys.executable, str(REPLAY), "--replays", "2", path],
            capture_output=True, text=True).returncode


@unittest.skipUnless(HARNESS.exists() and SAMPLE, REASON)
class TestReplayCatchesCorruption(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with gzip.open(SAMPLE, "rt") as fh:
            cls.doc = json.load(fh)

    def test_the_unmodified_vector_passes(self):
        self.assertEqual(_run(self.doc), 0)

    def test_a_wrong_register_result_is_caught(self):
        doc = copy.deepcopy(self.doc)
        regs = doc["vectors"][0]["final"].setdefault("d", {})
        key = next(iter(regs), "0")
        regs[key] = "0xDEADBEEF"
        self.assertNotEqual(_run(doc), 0)

    def test_a_wrong_pc_is_caught(self):
        doc = copy.deepcopy(self.doc)
        doc["vectors"][0]["final"]["pc"] = "0x00001234"
        self.assertNotEqual(_run(doc), 0)

    def test_a_memory_write_that_never_happened_is_caught(self):
        # The memory comparison only visits bytes that changed on one side
        # or the other; this is the case that proves it still sees a byte
        # the vector claims and the model never touched.
        doc = copy.deepcopy(self.doc)
        doc["vectors"][0]["final"].setdefault("mem", []).append(
            {"addr": "0x00002000", "bytes": "AA"})
        self.assertNotEqual(_run(doc), 0)

    def test_a_spurious_write_would_be_caught(self):
        # The other direction: drop a stated memory result so that the
        # model's real write becomes unexpected.
        doc = copy.deepcopy(self.doc)
        for vec in doc["vectors"]:
            vec["final"].pop("mem", None)
        # Only meaningful if some vector in the file writes memory at all;
        # `add` with a memory destination does.
        if any(a["kind"] == "write"
               for vec in self.doc["vectors"] for a in vec.get("accesses", [])):
            self.assertNotEqual(_run(doc), 0)


if __name__ == "__main__":
    unittest.main()
