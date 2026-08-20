## What this changes

<!-- One or two sentences. -->

## Checks

- [ ] `make lint unittest` passes (needs neither Sail nor a built model)
- [ ] `make test replay` passes (needs both)

## If you touched the generator

- [ ] The smoke tier is regenerated and the diff is included
- [ ] If the diff is large, the description says why — a generator change that
      quietly rewrites every vector is the change most worth reviewing
      carefully

## If you touched the format

- [ ] `docs/DECISIONS.md` §3 first, then `spec/FORMAT.md`, the schema,
      `spec/validate.py`, the examples, the harness, the generator and both
      runners — all of them, in that order
