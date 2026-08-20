# generator/core/

The pipeline's correctness-critical middle.

| Module | Purpose |
|---|---|
| `state.py` | The closed state vocabulary — element names, widths, canonical order, the randomization envelope, the window constants, and the fill stream the harness and the runner share |
| `harness.py` | Client for the single-step harness wire protocol v1; one process serves many steps |
| `readset.py` | Differential probing for register reads, the exhaustive condition-code sweep, the same-value write probe, and the mandatory self-fuzz |
| `vector.py` | Assembles one verified step into a sparse vector object |
| `emit.py` | Provenance, read from the live repository, and the file layout |

**Memory reads and writes are exact** — the harness owns memory and sees every
byte the model touches, so nothing here has to derive them. That is the single
biggest structural difference from the sibling project's generator, and it is
why `readset.py` probes registers only.

`readset.py` carries the correctness burden of the whole project, and its
docstrings say why each mechanism exists rather than what it does. Two of them
record bugs that shipped in an earlier draft; those paragraphs are the reason
the code is shaped the way it is, and deleting them would invite the same bugs
back.
