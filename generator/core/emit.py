"""Provenance-stamped vector files.

Provenance is read from the live repository, never from configuration, so
that a file cannot claim a model commit it was not generated against.
CI enforces the other half — that the commit a file names is the
submodule pointer, and that the submodule is clean.
"""

from __future__ import annotations

import gzip
import json
import subprocess
from datetime import datetime, timezone
from pathlib import Path

FORMAT_VERSION = "1.0"
GENERATOR_VERSION = "0.1.0"

REPO = Path(__file__).resolve().parents[2]
SUBMODULE = REPO / "m68k-sail"


def _git(repo: Path, *args: str) -> str:
    return subprocess.check_output(["git", "-C", str(repo), *args],
                                   text=True).strip()


def commit(repo: Path) -> str:
    try:
        return _git(repo, "rev-parse", "HEAD")
    except Exception:
        return "0" * 40


def is_dirty(repo: Path) -> bool:
    """Does the working tree differ from HEAD (ignoring untracked files)?"""
    try:
        return bool(_git(repo, "status", "--porcelain", "--untracked-files=no"))
    except Exception:
        return False


class DirtyTree(RuntimeError):
    """The generator's own tree does not match the commit it would stamp."""


def provenance(*, tier: str, instruction: str, count: int, seed: int,
               cpu: str, fpu: str, choices: dict[str, int],
               window: tuple[int, int], normative: bool = True,
               generated: str | None = None,
               allow_dirty: bool = False) -> dict:
    """The header, read from the live repository rather than configured.

    Refuses to stamp a commit the generator does not actually match.
    `provenance.generator.commit` says "this file was produced by the
    generator as it exists in commit X"; if the working tree has moved on
    from X, that is false, and a consumer who checked out X to reproduce
    the file would find a different generator — or, for a first release,
    no generator at all.

    The project already applies exactly this discipline to the *model*
    commit: CI fails if the submodule is dirty or ahead of the recorded
    pointer, because a vector is only meaningful against a stated oracle.
    The generator is the other half of that statement and deserves the
    same rule. `--allow-dirty` exists for local iteration and says so in
    the file it produces.
    """
    if not allow_dirty and is_dirty(REPO):
        raise DirtyTree(
            "the m68k-test working tree has uncommitted changes, so a file "
            "generated now cannot honestly name the commit that produced "
            "it.\n"
            "  Commit the generator first, then generate — that is the "
            "release order.\n"
            "  Or pass --allow-dirty to stamp HEAD anyway; the file then "
            "records that it was built from an uncommitted tree.")
    dirty = is_dirty(REPO)
    generator = {"repo": "m68k-test", "commit": commit(REPO),
                 "version": GENERATOR_VERSION}
    if dirty:
        generator["dirty"] = True
    return {
        "generator": generator,
        "model": {"repo": "m68k-sail", "commit": commit(SUBMODULE)},
        "machine": {"cpu": cpu, "fpu": fpu},
        # The model choices the harness can select at run time (m68k-sail's
        # api_set_choice), as many as the model reports.  Recorded on every file because a
        # vector is only reproducible against the reading of the manuals
        # it was generated under — and because a consumer who disagrees
        # can see immediately whether the disagreement is about the
        # instruction or about an open question.
        "choices": {k: f"0x{v:08X}" for k, v in sorted(choices.items())},
        "seed": f"0x{seed:016X}",
        "generated": generated or datetime.now(timezone.utc)
                                          .strftime("%Y-%m-%dT%H:%M:%SZ"),
        "mem_window": {"base": f"0x{window[0]:08X}", "size": f"0x{window[1]:08X}"},
        "tier": tier,
        "normative": normative,
        "instruction": instruction,
        "count": count,
    }


def render(prov: dict, vectors: list[dict]) -> str:
    """The file, laid out for review as much as for machines.

    Header pretty-printed, then one vector object per line, compactly
    encoded.  Not required for correctness; it is what makes CI's
    model-bump `zdiff` readable and keeps a multi-megabyte file
    greppable.
    """
    head = json.dumps({"format": FORMAT_VERSION, "provenance": prov},
                      indent=2)[:-2]  # drop the closing "\n}"
    lines = [head, ',\n  "vectors": [']
    body = ",\n".join(
        "    " + json.dumps(v, separators=(",", ":"), sort_keys=False)
        for v in vectors)
    lines.append("\n" + body + "\n  ]\n}\n" if body else "\n  ]\n}\n")
    return "".join(lines)


def write(path: Path, prov: dict, vectors: list[dict],
          compress: bool = True) -> Path:
    """Write one vector file; returns the path actually written.

    `path` names the uncompressed form; released files are gzipped at
    level 9 and get the `.json.gz` extension (spec/FORMAT.md §1.4).
    """
    text = render(prov, vectors)
    path.parent.mkdir(parents=True, exist_ok=True)
    if not compress:
        path.write_text(text, encoding="utf-8")
        return path
    out = path if path.suffix == ".gz" else path.with_suffix(path.suffix + ".gz")
    with gzip.open(out, "wt", compresslevel=9, encoding="utf-8") as fh:
        fh.write(text)
    return out
