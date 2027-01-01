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

## Increment 2 · lifecycle comparison

Use `ansibler.lifecycle.analyze(graph, authority, descriptors, references)`
on the original scan. Always retain the independent result of `policy.check(graph)`,
including when analysis raises InvalidEffect. Successful comparison returns that
same policy result alongside the ordered observations and pending evidence.

The controller owns Authority. Supply an independently reviewed typed Release
and an ordered tuple of Steps binding hook, Pin, operation, resource kind,
target and effect. Use the same release decoder for both sources. Never build
the expected steps or release from the candidate scan. Fetching and authenticating
this policy remains the caller's responsibility. No default policy is installed.

The descriptor mapping contains exactly the controller pins and their bytes.
One version per FQCN applies across all phases. Consumer references map every
declared hook path to the reference bytes from increment 1. Explicit hooks follow
declaration order within each phase. Each hook must satisfy
the direct task subset. This deliberately excludes ordinary mixed playbooks
and real migration modules until reviewed adapters exist.

* LIFE004 rejects implicit migrations and phase regressions. The decoder can
  append a cut migration after post-cut observations. Until a migration adapter
  establishes effective order within cut, analysis refuses these releases even
  when the controller steps reproduce the same order. Static comparison never
  establishes execution.
* LIFE001 rejects release drift, missing or extra hook selections and inconsistent pins.
* LIFE002 rejects any mismatch in the ordered task bindings.
* LIFE003 requires one pre-cut observation, one cut write and one post-cut
  observation per modified (pin, resource kind, target). Additional cut
  observations can fulfill local descriptor dependencies. Each dependency
  remains local to its hook. Read-only scopes need no write cycle.

Store obligations retain the declared owner, writers and associated timers.
The reviewed contract supplies the operation-specific conditions. Independent
readback and recovery evidence remain outstanding for every write. Source
order cannot prove successful execution, fencing, health or backup integrity.
The CLI, argument validation and phase decisions remain unchanged.

### Offline handoff

PR3 should independently bind a reviewed extension release to exact argument
and effect descriptors and a literal resource projection. Test stale versions,
ambiguous arguments, missing evidence and unchanged phase errors. PR4 can
then select those references in the lab consumer. PR5 compares the installed
offline artifacts and verifies the separation of static and runtime evidence.
Do not infer authority from a module name or a successful process exit.

## Increment 3 · offline typed projection

Use `ansibler.bindings.compare_bound` for a reviewed direct-task plan.
See `tests/unit/test_bindings.py` for a complete synthetic two-module example.
This internal API does not authorize a task or change CLI phase decisions.

The controller supplies Policy and Source records independently of the project.
Policy binds the decoded release, attempt, exact steps, argument types and values,
and each descriptor pin to SHA-256 of release bytes and module bytes. Supply the
two inert byte strings in that order per pin. Modules in a collection share a
release digest and version. Review must establish package membership and
authenticity before pinning. This API compares bytes without installing or
importing the collection. It cannot authenticate its caller.

The consumer supplies the scan and per-hook descriptor selections. Each direct
task has literal operation and resource plus exactly the bound arguments.
Token, nonnegative signed 64-bit count, boolean and lowercase SHA-256 are distinct.
A protected argument accepts only a single-key object such as `{"ref":"snapshot"}`.
The controller binds its name and SHA-256 of the UTF-8 JSON scalar. Each source
must match attempt, revision, step (including module pin and resource), argument
and reference. Missing, duplicated, unused or stale evidence blocks comparison.
The source values do not enter the projected graph or diagnostics.

Only this adapter defines a migration schedule. Pre-cut observations precede
implicit migrations in declaration order, then explicit cut hooks, then post-cut
observations. Controller steps must match this sequence exactly. Each migration
hook has one store write with explicit source and target counts matching the
declared transition. The original analyze API retains LIFE004. Both routes
retain the same pin-specific before and after observation requirements.

* BIND001 covers identity, shape, package and context mismatches.
* BIND002 covers argument names, types and literal values.
* BIND003 covers controller reference mismatches.
* BIND004 covers incomplete or incompatible migration bindings.

The static projection strips validated extra arguments only for descriptor
comparison. Policy diagnostics always use the original graph. Keep the original
scan and policy results even on exceptions. Neither order nor a typed reference
proves that writers stopped, a backup exists, a transition succeeded or the
requested generation became effective.

### Consumer work remaining

1. Review and pin the real owner modules, their package membership and argument
   bindings. Use typed direct operations in place of command invocations. No
   shell, argv interpretation, template evaluation or dynamic import is supported.
2. Bind the protected ledger identity, backup, manifest and generation inputs
   through an authenticated controller. Require independent post-cut reads for
   each operation scope. The lab must separately demonstrate that its actual
   scheduler follows the reviewed order.
3. Exercise the installed pair offline, including stale evidence, failed
   readback and uncertain outcomes. Runtime fence, recovery and CAS evidence
   remain separate. Production adoption requires its own review.

### Backup effects

A backup names a declared store with resource kind `backup`. A backup write
is a cut-phase operation requiring fencing and writer quiescence, but must
not require an existing backup (that would be circular). The same store's
writer, timer and socket obligations are retained. A store mutation still
requires fencing, quiescence and independently verified backup evidence;
the static presence of a backup operation never proves that evidence.
