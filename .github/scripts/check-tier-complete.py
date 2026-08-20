#!/usr/bin/env python3
"""Every file in a tier must be one this generator run would produce.

An interrupted generation leaves files behind, and a later run that
skips a mnemonic — because the model changed, or because every candidate
was dropped — does not remove them. The stale file then looks exactly
like a fresh one: same format, same schema, same provenance shape. Only
its `generated` timestamp and its model commit give it away, and nothing
else looks at either.

So this checks two things per file:

1. Its mnemonic is in the encoding catalogue for the machine it claims.
   A file for an instruction the machine does not have is a leftover.
2. Its `provenance.generated` is not older than the newest file in the
   same directory by more than a day, which is what an interrupted run
   leaves behind.

The second is a heuristic and says so; the first is exact.
"""

from __future__ import annotations

import gzip
import json
import sys
from datetime import datetime, timedelta
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

from generator.encodings import table  # noqa: E402

STALE_AFTER = timedelta(days=1)


def read(path: Path) -> dict:
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def main() -> int:
    problems: list[str] = []
    checked = 0
    for tier in sorted((ROOT / "vectors").glob("*")):
        if not tier.is_dir():
            continue
        for machine in sorted(tier.glob("*")):
            if not machine.is_dir():
                continue
            files = sorted(machine.glob("*.json*"))
            if not files:
                continue
            stamps = {}
            for path in files:
                doc = read(path)
                prov = doc["provenance"]
                checked += 1
                cpu = prov["machine"]["cpu"]
                fpu = prov["machine"]["fpu"]
                try:
                    known = set(table.mnemonics(cpu, fpu, normative_only=False))
                except FileNotFoundError:
                    known = None
                if known is not None and prov["instruction"] not in known:
                    problems.append(
                        f"{path.relative_to(ROOT)}: {prov['instruction']!r} is not "
                        f"an instruction of a {cpu}/{fpu}; leftover from an "
                        f"earlier run?")
                stamps[path] = datetime.strptime(prov["generated"],
                                                 "%Y-%m-%dT%H:%M:%SZ")
            newest = max(stamps.values())
            for path, when in stamps.items():
                if newest - when > STALE_AFTER:
                    problems.append(
                        f"{path.relative_to(ROOT)}: generated {when:%Y-%m-%d}, "
                        f"more than a day before the rest of "
                        f"{machine.name}/ — probably a leftover")
    for p in problems[:40]:
        print(p)
    print(f"{checked} file(s), {len(problems)} problem(s)")
    return 1 if problems else 0


if __name__ == "__main__":
    raise SystemExit(main())
