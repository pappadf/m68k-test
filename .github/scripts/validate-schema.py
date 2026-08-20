#!/usr/bin/env python3
"""Check the JSON Schema itself, and every vector file against it.

Two things, because they fail differently:

1. `spec/vector.schema.json` must be a *valid* schema.  A schema with a
   typo in a keyword name does not error — it silently constrains
   nothing, and every malformed file then passes.  That failure mode is
   invisible without this check.
2. Every vector file must satisfy it.

`jsonschema` is optional.  Where it is absent the second check degrades
to a structural walk that still enforces `additionalProperties: false`,
`required`, `enum`, `const` and `pattern` — enough that a generator typo
is caught in CI without adding a dependency to a repository whose whole
Python pipeline is standard library only.  It says which mode it ran in;
a silent degradation would be worse than no check.
"""

from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
SCHEMA = ROOT / "spec" / "vector.schema.json"


def load_files() -> list[Path]:
    import gzip  # noqa: F401  (used via the loader below)
    out: list[Path] = []
    for pattern in ("*.json", "*.json.gz"):
        out += sorted((ROOT / "vectors").rglob(pattern))
    out += sorted((ROOT / "spec" / "examples").glob("*.json"))
    return out


def read(path: Path):
    import gzip
    opener = gzip.open if path.suffix == ".gz" else open
    with opener(path, "rt", encoding="utf-8") as fh:
        return json.load(fh)


def walk(doc, schema, where: str, root: dict, problems: list[str]) -> None:
    """A small structural validator, for when `jsonschema` is unavailable."""
    if "$ref" in schema:
        return
    t = schema.get("type")
    if isinstance(t, list):
        # A union of types: accept if any branch would accept.
        for one in t:
            trial: list[str] = []
            walk(doc, {**schema, "type": one}, where, root, trial)
            if not trial:
                return
        problems.append(f"{where}: no type in {t} matched")
        return
    if t == "null":
        # Load-bearing, and its absence was a real bug: the `exception`
        # key is `oneOf` null-or-object, and a walker that silently
        # accepts anything for "null" matches *both* branches for every
        # exception-taking vector.  It reported 148 perfectly good files
        # as malformed, and only in CI — because the machine that wrote
        # it had `jsonschema` installed and never ran this path.
        if doc is not None:
            problems.append(f"{where}: expected null")
        return
    if "const" in schema and doc != schema["const"]:
        problems.append(f"{where}: expected {schema['const']!r}")
        return
    if "enum" in schema and doc not in schema["enum"]:
        problems.append(f"{where}: {doc!r} is not one of {schema['enum']}")
        return
    if t == "object" or "properties" in schema:
        if not isinstance(doc, dict):
            problems.append(f"{where}: expected an object")
            return
        for req in schema.get("required", []):
            if req not in doc:
                problems.append(f"{where}: missing required key {req!r}")
        props = schema.get("properties", {})
        extra_ok = schema.get("additionalProperties", True)
        names = schema.get("propertyNames")
        for key, value in doc.items():
            if names and "pattern" in names and not re.match(names["pattern"], key):
                problems.append(f"{where}.{key}: key does not match "
                                f"{names['pattern']}")
            if key in props:
                walk(value, props[key], f"{where}.{key}", root, problems)
            elif extra_ok is False:
                problems.append(f"{where}: unexpected key {key!r}")
            elif isinstance(extra_ok, dict):
                walk(value, extra_ok, f"{where}.{key}", root, problems)
    elif t == "array":
        if not isinstance(doc, list):
            problems.append(f"{where}: expected an array")
            return
        if schema.get("uniqueItems") and len(doc) != len({json.dumps(d) for d in doc}):
            problems.append(f"{where}: items are not unique")
        for i, item in enumerate(doc):
            if "items" in schema:
                walk(item, schema["items"], f"{where}[{i}]", root, problems)
    elif t == "string":
        if not isinstance(doc, str):
            problems.append(f"{where}: expected a string")
            return
        if "pattern" in schema and not re.match(schema["pattern"], doc):
            problems.append(f"{where}: {doc!r} does not match {schema['pattern']}")
        if "minLength" in schema and len(doc) < schema["minLength"]:
            problems.append(f"{where}: too short")
    elif t == "integer":
        if not isinstance(doc, int) or isinstance(doc, bool):
            problems.append(f"{where}: expected an integer")
            return
        if "minimum" in schema and doc < schema["minimum"]:
            problems.append(f"{where}: below minimum")
        if "maximum" in schema and doc > schema["maximum"]:
            problems.append(f"{where}: above maximum")
    elif t == "boolean" and not isinstance(doc, bool):
        problems.append(f"{where}: expected a boolean")
    if "oneOf" in schema:
        matches = 0
        for sub in schema["oneOf"]:
            trial: list[str] = []
            walk(doc, sub, where, root, trial)
            if not trial:
                matches += 1
        if matches != 1:
            problems.append(f"{where}: matched {matches} of the oneOf branches")


def main() -> int:
    if not SCHEMA.exists():
        print(f"ERROR: {SCHEMA} is missing")
        return 1
    schema = json.loads(SCHEMA.read_text())

    try:
        import jsonschema
        jsonschema.Draft202012Validator.check_schema(schema)
        validator = jsonschema.Draft202012Validator(schema)
    except ImportError:
        validator = None

    # The built-in walk runs *always*, even when `jsonschema` is present.
    # It is the engine CI actually used, and letting it run only where
    # the library was missing meant it was never exercised by the person
    # writing it: it shipped unable to understand `"type": "null"`, and
    # said so for the first time on a machine nobody was watching.
    # Running both everywhere also makes them a second opinion on each
    # other, which is the same reason this repository has two replayers.
    print("schema OK; validating with the built-in structural walk"
          + (" and with jsonschema" if validator else ""
             " (jsonschema not installed)"))

    files = load_files()
    if not files:
        print("ERROR: no vector or example files found to validate")
        return 1

    bad = 0
    disagreements: list[str] = []
    for path in files:
        # The deliberately-invalid examples are the *validator's* fixtures
        # (spec/validate.py --selftest), not the schema's; several of them
        # break rules JSON Schema cannot express and are perfectly valid
        # against it.  Skipping them here keeps each check's fixtures its
        # own.
        if path.name.startswith("invalid-"):
            continue
        try:
            doc = read(path)
        except Exception as exc:                    # noqa: BLE001
            print(f"{path}: unreadable: {exc}")
            bad += 1
            continue
        problems: list[str] = []
        walk(doc, schema, "$", schema, problems)
        builtin_only = list(problems)
        if validator:
            lib = [f"{'.'.join(str(p) for p in e.absolute_path)}: {e.message}"
                   for e in validator.iter_errors(doc)]
            if bool(lib) != bool(builtin_only):
                disagreements.append(
                    f"{path}: the two engines disagree — built-in "
                    f"{'rejects' if builtin_only else 'accepts'}, jsonschema "
                    f"{'rejects' if lib else 'accepts'}")
            problems += lib
        for p in problems[:10]:
            print(f"{path}: {p}")
        if problems:
            bad += 1
    for d in disagreements[:10]:
        print(d)
    print(f"{len(files)} file(s) checked, {bad} with problems"
          + (f", {len(disagreements)} engine disagreement(s)" if disagreements else ""))
    return 1 if bad or disagreements else 0


if __name__ == "__main__":
    raise SystemExit(main())
