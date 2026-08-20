#!/usr/bin/env python3
"""Every vector file must name the model commit this repository pins.

A vector is only meaningful against a stated oracle.  If a file claims a
model commit that is not the submodule pointer, then either the file was
generated against something else or the pointer moved without
regenerating — and in both cases the file's claim is no longer checkable.

Also checks the machine: `provenance.machine.cpu` must match the
directory the file is in, because a runner selects the family member from
provenance and a file filed under the wrong member would be replayed on
the wrong machine.

And the other half of the same idea, for this repository rather than the
submodule: `provenance.generator.commit` must be a commit that actually
*contains the generator*. A file built from an uncommitted tree names
whatever HEAD happened to be, and for a first release that is a commit
with no generator in it at all — a consumer who checked it out to
reproduce the file would find nothing. See CONTRIBUTING.md, "Releasing a
tier", for the order that avoids it.
"""

from __future__ import annotations

import gzip
import json
import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SUBMODULE = "m68k-sail"


def pinned_commit() -> str | None:
    try:
        out = subprocess.check_output(
            ["git", "-C", str(ROOT), "ls-tree", "HEAD", SUBMODULE], text=True)
    except subprocess.CalledProcessError:
        return None
    parts = out.split()
    return parts[2] if len(parts) >= 3 else None


def have_commit(commit: str) -> bool:
    """Is that commit object in this clone at all?

    A shallow clone — which is what `actions/checkout` makes by default —
    contains only the tip, so an older commit is simply absent. Absent
    is not the same as "does not contain the generator", and conflating
    the two failed CI on a repository where everything was correct.
    """
    try:
        subprocess.check_output(["git", "-C", str(ROOT), "cat-file", "-e",
                                 f"{commit}^{{commit}}"],
                                stderr=subprocess.DEVNULL)
        return True
    except subprocess.CalledProcessError:
        return False


def generator_present_in(commit: str) -> bool:
    """Does that commit contain the generator that claims to have run?"""
    try:
        subprocess.check_output(
            ["git", "-C", str(ROOT), "cat-file", "-e",
             f"{commit}:generator/generate.py"],
            stderr=subprocess.DEVNULL)
        return True
    except subprocess.CalledProcessError:
        return False


def main() -> int:
    pin = pinned_commit()
    if not pin:
        print(f"ERROR: no submodule pointer recorded for {SUBMODULE}")
        return 1
    print(f"pinned {SUBMODULE} commit: {pin}")

    files = sorted((ROOT / "vectors").rglob("*.json.gz"))
    files += sorted((ROOT / "vectors").rglob("*.json"))
    if not files:
        print("ERROR: no vector files found; there is nothing to check, and "
              "a vacuous pass here would hide a real drift later")
        return 1

    problems = []
    generator_problems: set[str] = set()
    unreachable: set[str] = set()
    for path in files:
        opener = gzip.open if path.suffix == ".gz" else open
        with opener(path, "rt", encoding="utf-8") as fh:
            doc = json.load(fh)
        prov = doc.get("provenance", {})
        claimed = prov.get("model", {}).get("commit")
        if claimed != pin:
            problems.append(f"{path.relative_to(ROOT)}: claims model {claimed}, "
                            f"the pointer is {pin}")
        cpu = prov.get("machine", {}).get("cpu")
        if cpu and path.parent.name != cpu:
            problems.append(f"{path.relative_to(ROOT)}: machine.cpu is {cpu} but "
                            f"the file is in {path.parent.name}/")
        gen = prov.get("generator", {})
        claimed = gen.get("commit", "")
        if gen.get("dirty"):
            generator_problems.add(
                "built from an uncommitted tree (generator.dirty)")
        elif not have_commit(claimed):
            unreachable.add(claimed)
        elif not generator_present_in(claimed):
            generator_problems.add(
                f"names generator commit {claimed}, which does not "
                f"contain generator/generate.py")
    for p in problems[:40]:
        print(p)
    for c in sorted(unreachable):
        print(f"NOTE: generator commit {c} is not in this clone, so whether it "
              f"contains the generator could not be checked.")
        print("  A shallow clone has only the tip. Use fetch-depth: 0 to make "
              "this check meaningful.")
    for p in sorted(generator_problems):
        print(f"every vector {p}")
        print("  Commit the generator first, then regenerate, then commit the")
        print("  tier — see CONTRIBUTING.md, \"Releasing a tier\".")
    print(f"{len(files)} file(s), {len(problems) + len(generator_problems)} "
          f"problem(s)")
    return 1 if problems or generator_problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
