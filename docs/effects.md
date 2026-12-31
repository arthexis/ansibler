# Static operation effects · increment 1

The internal Python API describes literal operations on an existing scan.
It does not participate in CLI approval. The argument catalog still describes
documented arguments. Effect records describe a reviewed operation's expected
resource, phase, dependencies and outstanding runtime conditions. A return
value grants no permission and proves no runtime state.

## Two inputs from different authorities

The controller supplies a Pin with exact FQCN, numeric major.minor.patch
collection version and lowercase SHA-256 of descriptor bytes. The independent
review must bind that descriptor to its collection release. Never build this
pin from the project. No shipped production pins, plugin imports, file search,
shell commands, collection installation or signature verification are involved.

The consumer can select exact references from this reviewed catalog only.
The references document cannot contain definitions or override conditions.
It is separate from both existing release schemas. Neither v1 nor v2 gains
a new field. v2 timers resolve in their own namespace.

See tests/fixtures/effects for the synthetic descriptor, references and hook.
The pinned bytes are a test fixture, not a real collection.

```python
from ansibler.effects import describe, reviewed

catalog = reviewed(controller_pin, descriptor_bytes)
observations = describe(scan_graph, "hooks/direct.yml", reference_bytes, catalog)
```

Use the immutable graph from graph.scan and retain its diagnostics. Call
policy.check independently. Neither API removes PHASE002 or PHASE003.
The test suite runs the example with both declaration versions.

## Closed subset

Schema 1 JSON objects have exact fields and unique keys. Each document
is bounded to 64 KiB and up to 64 operations or references. The descriptor
defines a single module and exact operation names. Each invocation uses
only literal operation and resource arguments. One direct task hook is
described at a time. Imported, dynamic, nested and conditional execution
is outside this subset. Unknown or conflicting evidence aborts the whole
description. There is no partial success.

Observations may declare pre_cut, cut or post_cut. Writes require cut
and fencing. Store writes additionally require quiescence and backup.
These conditions remain obligations. The after list refers to operations
of this version of the same module on the same resource. The catalog must
form a DAG. Each dependency must precede its consumer in the selected
hook. Order in source does not establish successful execution.

| Failure | Meaning |
| --- | --- |
| EFFECT001 | Invalid schema, literal, effect or condition |
| EFFECT002 | Descriptor identity mismatch |
| EFFECT003 | Missing, unused, repeated or ambiguous selection or operation |
| EFFECT004 | Unsupported graph, hook, phase or execution context |
| EFFECT005 | Resource missing from its typed namespace |
| EFFECT006 | Invalid dependency graph or missing earlier operation |

Run `python -m unittest discover -s tests/unit -p test_effects.py -v`
after installing the wheel. This is static verification only.

## Next reviews

1. PR2 binds lifecycle operations to the controller trust source and preserves
   independent readback and recovery requirements.
2. PR3 adds a separately reviewed GWay extension with exact argument and effect
   contracts. No authority flows from a descriptor to the process.
3. PR4 lets A5 select those reviewed references and checks its phase diagnostics.
4. PR5 exercises offline integration and negative cases before considering
   any activation. Production rollout requires separate authorization.
