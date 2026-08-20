# harness/

The single-step harness: a C driver that executes one m68k instruction at a
time through the pinned `m68k-sail` model and reports exactly what it did.

**Protocol:** [`docs/DECISIONS.md` §4](../docs/DECISIONS.md) specifies it;
[`generator/HARNESS.md`](../generator/HARNESS.md) documents it as built and is
what you want if you are writing a caller.

```sh
export PATH=/opt/sail/bin:$PATH
make harness            # from the repository root
```

## Why it is here and not upstream

The sibling project powerpc-test had to build its harness *inside* the model's
repository, because that model had no embedding surface — nothing could link
it without a `main()`. m68k-sail has one: `model/api.sail` is a documented
flat C interface, and `make model` compiles the specification to plain C with
no `main`.

So this harness is ordinary C against a published interface, and this
repository keeps the property powerpc-test states as a rule: **no Sail code
here, and no patch to the model.** The submodule pointer is the record of
which oracle produced which vectors, and it is a pointer at unmodified
upstream.

## Layout

| File | Purpose |
|---|---|
| `include/harness.h` | the internal interfaces, and the reasoning behind the memory design |
| `src/mem.c` | the harness's own memory, and therefore the exact footprint |
| `src/state.c` | the canonical element table, and get/set through `api.sail` |
| `src/main.c` | the command loop |

`src/mem.c` is the one to read first. It defines the Sail C runtime's
`emulator_read_mem` and `emulator_write_mem` over a local array, which is what
makes the memory footprint exact without touching the model — see
`generator/HARNESS.md` §2.
