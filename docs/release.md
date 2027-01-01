# Versioned release declaration

Run `ansibler check tests/fixtures/deployment --json` with the installed
wheel. The [synthetic example](../tests/fixtures/deployment/release.yml)
defines one provider and one candidate release. The migration file is a
placeholder. Never run the fixture as a playbook.

A single root `release.yml` or `release.yaml` enables phase checks.
Without a declaration the CLI retains ordinary structural, catalog and
cross-option checks. That result provides no deployment approval.
The checked-in bootstrap remains an ordinary project.

The [consumer template](consumer.md) uses schema 2, which extends v1
with timer and authority references. Schema 3 adds socket activation declarations; all versions accept stable
current/run.py and previous/run.py entrypoints.

## Closed schema

All example keys are mandatory. Unknown keys, unsupported versions and
wrong shapes fail with DEC001. Use literal lowercase identifiers starting
with a letter, then letters, digits, underscores or hyphens (63 characters
maximum). Resource maps allow 256 entries each. The internal revision
is a string of up to 64 letters, digits, underscores, dots or hyphens
starting with a letter or digit. Quote values with YAML implicit types.

* Services are logical systemd service names without the suffix. Each
  needs list references other declared services. DEP001 rejects missing
  dependencies and DEP002 rejects cycles.
* Stores are logical database identifiers. DB001 requires an owner and a
  nonempty writer list referencing declared services. List writers only
  on the store. The authority supplies physical paths, node configuration
  and actual permissions separately.
* Each migration key references a store. DB002 requires one increasing
  nonnegative integer version transition per affected store. DB003 checks
  the exact gate list in the example. Its sole entry file is
  `migrations/<revision>/<store>/main.yml`, implicitly in cut.
  DB004 remains unverified even when the declarations match.
* Hook lists select local YAML task files or plays below hooks/ in
  pre_cut, cut and post_cut. Use lowercase path components. SCOPE001
  rejects invalid roots or missing files. SCOPE002 rejects executable
  artifacts outside the reachable graph. Shared static imports are
  checked once per reachable phase. PHASE004 rejects migration files
  outside their declared cut scope.
* DEC002 rejects repeated list entries, duplicate hook roots, competing
  declaration sources and reserved top-level keys in variable files or
  inline vars (services, timers, sockets, stores, migrations, hooks, entrypoints,
  read_write_paths and ReadWritePaths). YAML002 covers duplicate keys.
  Inventory and arbitrary data structures are not inspected for equivalent
  policies. NODE001 flags literal host selection except all and localhost,
  and identity references in recognized conditions or delegation.
  This conservative subset can flag groups. Keep host selection in data.
* Consumer entrypoints are relative to the protected installation root.
  PATH002 also accepts current/bin or previous/bin followed by one lowercase
  executable name using letters, hyphens or underscores. Keep revision
  identity internal. This checks declared strings only.

## Socket activation (schema 3)

Schema 3 requires all schema 2 keys plus a `sockets` resource mapping. Each
entry has exactly `service` (a declared logical service) and `accept` (a
literal boolean). For `accept: false`, a socket starts the referenced
single service. For `accept: true`, the socket and service logical name
must agree: `drive.socket` activates the default `drive@<instance>.service` family
(not one singleton service). Alternate template mappings are not yet
modeled. The actual unit path, ownership, effective socket policy, active
instances and cgroups belong to the local runtime evidence, not static
names. Unknown targets, nonboolean accept values or an ambiguous family
fail DEP005. DEP006 always records missing socket/instance quiescence
evidence. Existing v1/v2 declarations are unchanged and reject `sockets`.

```yaml
version: 3
# Other schema 2 fields remain mandatory.
services:
  web: {needs: []}
  drive: {needs: [web]}
sockets:
  drive: {service: drive, accept: true}
```

A database write obligation now includes each declared socket whose
service is a writer. The runtime must inhibit those sockets and prove
that every associated process has exited before backup or migration;
static analysis is not authorization or evidence that a writer stopped.
The old synthetic process launcher explicitly rejects socket declarations.
No systemd commands or new runtime effect are enabled by this schema.

## Argument evidence and effect policy

ARG001 rejects simultaneous src and content on builtin copy. ARG002
requires a unit name or documented alias for literal systemd_service
state, while daemon_reload alone is valid. Templates and local module
defaults can defer name evidence. The checks use original builtin FQCNs.

Phase errors block the CLI even when upstream documentation permits the
arguments. PHASE001 rejects known potential mutations outside cut.
The small observation set includes literal stat, ping and debug messages.
Static imports are followed. In cut, systemd_service names must be declared
and copy is limited to inline content at a single staging filename below
`/srv/<provider>/staging/` (SCOPE003). This is lexical scope only.
PHASE002 rejects unresolved effects including dynamic includes, templates,
debug var, copy validation commands, shell, SQL wrappers, short names
and unreviewed modules. apt remains a potential mutation even with
update_cache false because automatic dependency installation can install
python3-apt. Tests only parse this fixture.

PHASE003 blocks unresolved context on tasks and edges, including inherited
conditions, handlers and mode modifiers. PHASE005 highlights explicit
check_mode false. Neither a global check request nor changed_when false
proves absence of effects. The conservative policy also rejects some
safe cases. Diagnostics point to task or modifier keys, or file start
for declaration and scope errors.

No runtime guarantees follow from passing. The scanner cannot establish
writer completeness, gate execution, implicit fact gathering, filesystem
identity, alias protection, actual service state, backup consistency,
rollback safety or absence of historical replay. It does not inspect SQL,
resolve node profiles, schedule hooks or deploy releases.

### Explicit play context and systemd scope

The graph retains explicit play context even when there are no task
nodes. In declared phases, PHASE003 also blocks vars_files, vars_prompt,
fact_path, templated inline variables and dynamic play attributes such
as gather_facts. A literal collections list alone leaves a literal builtin
FQCN unchanged. Inline vars in mapping or list form are inspected for
reserved policy keys and direct host identity assignments including
ansible_host. Every direct inline variable binding with the `ansible_`
prefix carries unresolved execution context (TASK003), even with a
literal value. In declared phases this also blocks approval (PHASE003).
NODE001 still applies to explicit host selection. Ordinary literal local
variables remain allowed. The runtime must verify authority and group
data and their effective values. No inventory evaluation, prompt, variable file loading or
general variable resolution takes place. Implicit facts remain outside
the evidence boundary.

SCOPE004 limits systemd_service to the system manager. An explicitly
selected user or global manager can have different units with the same
name. Manager re-execution (including the daemon-reexec alias) is blocked.
Literal daemon_reload alone remains valid in cut. This distinction does
not establish which units are actually installed or active.
