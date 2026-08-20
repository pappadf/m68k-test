"""The schema checker's own negative control.

`.github/scripts/validate-schema.py` carries a built-in structural walk
for environments without `jsonschema`.  That fallback shipped unable to
understand `"type": "null"`, which made every exception-taking vector
match both branches of the `exception` key's `oneOf` — and it reported
148 perfectly good files as malformed **only in CI**, because the machine
it was written on had the library installed and never ran the path.

So: the walk is exercised here whether or not `jsonschema` is present,
against violations it must reject.  A checker that accepts everything
reports zero problems, which is indistinguishable from a clean tree.
"""

import copy
import importlib.util
import json
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
_spec = importlib.util.spec_from_file_location(
    "validate_schema", ROOT / ".github" / "scripts" / "validate-schema.py")
vs = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(vs)

SCHEMA = json.loads((ROOT / "spec" / "vector.schema.json").read_text())
GOOD = json.loads((ROOT / "spec" / "examples" / "trap.json").read_text())

#: Each breaks one rule the schema *can* express.  Cross-field rules —
#: provenance.count against the vector list, window confinement — belong
#: to spec/validate.py and are tested by its own self-test.
VIOLATIONS = {
    "exception is neither null nor an object":
        lambda d: d["vectors"][0].update(exception=42),
    "exception object missing pc_after":
        lambda d: d["vectors"][0]["exception"].pop("pc_after"),
    "exception object has an extra key":
        lambda d: d["vectors"][0]["exception"].update(sr_before="0x2700"),
    "exception vector out of range":
        lambda d: d["vectors"][0]["exception"].update(vector=999),
    "unknown key in a vector":
        lambda d: d["vectors"][0].update(bogus=1),
    "scalar not padded to its width":
        lambda d: d["vectors"][0]["initial"].update(pc="0x1"),
    "opcode is not whole 16-bit words":
        lambda d: d["vectors"][0].update(opcode="ABC"),
    "data register index out of range":
        lambda d: d["vectors"][0]["initial"].setdefault("d", {}).update(
            {"9": "0x00000000"}),
    "flags is not an object":
        lambda d: d["vectors"][0].update(flags=[]),
    "cpu is not a family member":
        lambda d: d["provenance"]["machine"].update(cpu="68060"),
}


def builtin_problems(doc) -> list:
    out: list = []
    vs.walk(doc, SCHEMA, "$", SCHEMA, out)
    return out


class TestBuiltinWalk(unittest.TestCase):
    def test_a_good_file_is_accepted(self):
        self.assertEqual(builtin_problems(GOOD), [])

    def test_a_null_exception_is_accepted(self):
        # The case the missing "null" handling got wrong in the other
        # direction: `exception: null` is valid and must stay valid.
        doc = copy.deepcopy(GOOD)
        doc["vectors"][0]["exception"] = None
        self.assertEqual(builtin_problems(doc), [])

    def test_every_violation_is_rejected(self):
        for name, mutate in VIOLATIONS.items():
            with self.subTest(name):
                doc = copy.deepcopy(GOOD)
                mutate(doc)
                self.assertTrue(builtin_problems(doc),
                                f"{name} was accepted by the built-in walk")


class TestEnginesAgree(unittest.TestCase):
    """Where both are available they are a second opinion on each other."""

    @classmethod
    def setUpClass(cls):
        try:
            import jsonschema
        except ImportError:
            raise unittest.SkipTest("jsonschema not installed")
        cls.lib = jsonschema.Draft202012Validator(SCHEMA)

    def test_same_verdict_on_every_case(self):
        cases = [("unmodified", lambda d: None),
                 ("null exception",
                  lambda d: d["vectors"][0].update(exception=None))]
        cases += list(VIOLATIONS.items())
        for name, mutate in cases:
            with self.subTest(name):
                doc = copy.deepcopy(GOOD)
                mutate(doc)
                self.assertEqual(
                    bool(builtin_problems(doc)),
                    bool(list(self.lib.iter_errors(doc))),
                    f"the two engines disagree about {name}")


if __name__ == "__main__":
    unittest.main()
