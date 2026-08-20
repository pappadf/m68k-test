#!/usr/bin/env python3
"""Keep the repository small enough to clone, and release-only tiers out of it.

Two rules, both of which exist because they are easy to break by accident
and impossible to fix afterwards — a large file committed once is in the
history forever.

1. No tracked file may exceed the size limit.
2. Only `vectors/smoke/` is tracked at all.  `full/`, `mmu/` and any
   larger tier ship as release assets and never enter git history.
"""

from __future__ import annotations

import subprocess
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]

#: Big enough for a compressed smoke-tier file and the encoding
#: catalogues; small enough that a full tier cannot slip in.
LIMIT = 1_000_000

RELEASE_ONLY = ("vectors/full/", "vectors/mmu/", "vectors/soak/")


def tracked() -> list[str]:
    out = subprocess.check_output(["git", "-C", str(ROOT), "ls-files"], text=True)
    return [line for line in out.splitlines() if line]


def main() -> int:
    problems = []
    files = tracked()
    if not files:
        print("ERROR: git ls-files returned nothing; not a checkout?")
        return 1
    for rel in files:
        path = ROOT / rel
        if any(rel.startswith(p) for p in RELEASE_ONLY):
            problems.append(f"{rel}: release-only tiers must not be committed")
            continue
        if not path.is_file():
            continue
        size = path.stat().st_size
        if size > LIMIT:
            problems.append(f"{rel}: {size} bytes exceeds the {LIMIT}-byte limit")
    for p in problems:
        print(p)
    print(f"{len(files)} tracked file(s), {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
