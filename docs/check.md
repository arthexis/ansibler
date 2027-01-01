# Static check v1

Use `ansibler check [directory] --json` from a trusted installation. The
default directory is the current one. When it contains an `ansible/`
subdirectory the scan starts there. Otherwise pass a dedicated Ansible
tree. All UTF-8 .yml and .yaml files below the scan root are in scope.
Use a stationary checkout with no concurrent writers. Directories reached
through links, linked files, special YAML files and references outside
the tree are unsupported. Imports only link to discovered artifacts.

## Supported evidence

* The pinned adapter uses Ansible Lint 26.11.1 FormattedYAML in YAML 1.1
  mode with ruamel.yaml 0.19.1 and Ansible Lint Task.normalized_task
  with ansible-core 2.21.7. Action validation must stay disabled to
  avoid loading plugins. Upgrade the pins, hashes and boundary tests
  together. These pins provide the maintained controller baseline for Python 3.12.
  Both the adapter fixtures, syntax checks and installed self-check
  must pass for each future pin change. No managed node upgrade is required.
  These Python APIs can change between upstream releases.
* One parse per file yields immutable artifacts, tasks and reference
  edges. Task arguments are stored as canonical JSON internally.
  Preserve the original spelling and the upstream normalized action.
  Short names have no proven collection identity at this stage.
* Static playbook and task imports resolve relative to the containing
  file. Local roles live under roles/ at the scan root. Resolve task
  entries, handlers and metadata dependencies, including tasks_from and
  handlers_from. Nested block, rescue and always tasks retain their
  section. Handler execution and notification timing remain unknown.
  Collection search paths, implicit fallbacks, arbitrary layouts and
  extensionless files are outside this subset.
* A linked edge proves only a source reference. Carry the incoming edge
  context along each traversal path. Shared target artifacts stay independent
  of callers. Tasks and edges retain modifier names and locations from plays,
  blocks, roles and tasks. Handler, rescue and always paths carry markers.
  An empty context never proves execution. TASK003 reports each recognized
  execution modifier once at its declaration, including literal settings
  and bare conditions. No control flow or privilege inference is performed.
* Variables, inventory YAML and declarations are classified by path
  and parsed for structure only. No variable precedence, expression
  evaluation or runtime checks.
  Use ansible-lint and syntax-check separately in a trusted environment.
* A private temporary working directory, fixed config, isolated Python
  and a minimal environment separate the parser from project config.
  No inventory loading, secret retrieval, Jinja rendering or command
  execution from the input. A Python audit hook blocks process creation,
  connections and DNS resolution during parsing. Ansible probes a numeric
  loopback address during import. This guard is defense in depth.
  Use OS isolation for hostile code and trusted interpreter dependencies.
* Limits per scan are 4096 entries, 32 directory levels, 512 YAML files,
  256 KiB each, 4 MiB total, parser depth 48 and 60 seconds. Reject
  aliases, explicit tags (including inline vault), duplicate keys and
  multiple documents. Encrypted whole files stay opaque.

## Builtin module contracts

Before opening the project, the isolated worker makes one fixed batch
request to the installed ansible-doc entry point via
`python -I -B -m ansible.cli.doc --json`. A fresh private directory,
empty plugin and collection search paths, disabled sys.path collection
scanning and a minimal environment exclude project configuration. No
project string reaches this command. The worker then installs the parser
audit hook for the rest of its lifetime. No subprocess exception is
granted to a task or parser. Use a trusted, locked controller environment.

The [allowlist](../src/ansibler/catalog.py) covers 28 explicit
`ansible.builtin` FQCNs. Incomplete output, unexpected collection, module
or source path, version mismatch or a 20 second documentation timeout
fails the check with exit 2. The in-memory cache key includes the
ansible-core version (also the builtin collection version), collection
and module tuple. A new CLI process starts cold. No disk cache is used.

Match the original action spelling exactly. Short names, redirects,
open-ended actions such as set_fact and other modules outside the list
stay unverified. For known contracts, compare normalized literal options
with documented names, aliases, required flags, types, list elements,
choices and nested options. Check literal siblings of templated values.
Preserve free-form input as a separate form. For command, require one
nonempty free-form string, cmd or argv. Require argv to be a list when
literal. Never interpret its contents as shell or CLI syntax.

These checks measure documentation conformance. Runtime coercion, action
plugin behavior, conditional requirements and full argument specs can
differ. Raw values, missing type metadata and uncertain conversions may
remain unverified. A possible module_defaults context on any static import
path defers missing-option errors for that target. The scanner does not
evaluate defaults or decide whether a conditional task runs. Diagnostics
point to action keys and may name trusted documentation fields. They omit
input option spellings and values.

A separate controller CI job probes syntax, upstream lint, command
documentation and task normalization with ansible-core 2.21.7 and
Ansible Lint 26.11.1. The isolated interface probe has now been
promoted to the locked controller pair. Full installed CLI acceptance
uses the same pins and exact wheel hashes; retain the independent probe
for future upgrade comparisons.

See [release v1](release.md) for cross-option diagnostics and opt-in phase checks.

## Results

JSON version 1 reports summary counts and sorted diagnostics with
rule, level, message and span. Paths are relative to the scan root.
Lines and columns are one-based, with exclusive end columns for action
keys. Structural failures without a parser location point to file start.
No task arguments or parser exception text are printed.

| Rules | Evidence |
| --- | --- |
| YAML001/002, TASK001 | Unsupported syntax or structure, duplicate key, invalid or ambiguous action |
| GRAPH000/001/003 | No YAML, invalid reference or missing static target |
| GRAPH004/005/006 | Cycle, ambiguous role entry or incompatible target kind |
| PATH001, LIMIT001 | Unsafe path or oversized file |
| MOD002/003/004 | Undocumented option, missing required option, incompatible literal type |
| MOD005/006/008 | Invalid choice, duplicate alias, invalid command forms |
| MOD001/007 | Unverified action identity or contract, type, defaults or argument expansion |
| GRAPH002, TASK002, TASK003, YAML003 | Dynamic include or reference, templated action or arguments, execution modifier, encrypted file |

The last two rows are `unverified` even for includes with literal filenames.
Exit 0 means no structural or contract errors. Inspect the unverified count before
relying on a result. Exit 1 means errors. Exit 2 means usage or scan
failure, including global limits and unsupported dependencies. In that
case stderr reports failure and no complete JSON report is guaranteed.

CI scans the committed tree with the installed wheel. The CLI installed
by the generated playbook repeats that check twice, compares output bytes
and snapshots, then verifies a missing import and an invalid boolean in a disposable copy.

## Optional lifecycle contract in A3a

Use a dedicated, clean offline Galaxy installation outside the scanned
tree. Pass the absolute directory that contains ansible_collections.

```sh
ansibler check ansible/ --lifecycle-root /opt/controller/collections --json
```

Only ansibler.lifecycle.sqlite_migrate from the reviewed 0.8.2 package
is added. Without the option the builtin catalog stays unchanged and
this action yields MOD001. An explicitly requested missing, altered,
unsafe or incompatible installation blocks the scan with exit 2.
Neither project configuration nor ANSIBLE_COLLECTIONS_PATH opts in.
Use a stable controller-owned directory and trusted parents, without
symlinks, extra files, writable group/other permissions or concurrent
changes. A private temporary installation may sit under sticky root-owned
/tmp. Keep runtime plugin discovery isolated separately.

The installed scanner pins the canonical Galaxy metadata and inventory.
Verify the FILES.json digest first, then omit that order-dependent digest
from MANIFEST.json, sort the file entries by name and hash the two parsed
documents together using Python json.dumps with sort_keys=True. A release
requires review of that pin and all package changes. Every installed
payload must match its listed digest. Only the verified module's literal
DOCUMENTATION is read through AST and safe YAML. The scanner never adds
the directory to Python or Ansible plugin paths. The collection test
compares documented options against the actual AnsibleModule argument_spec.

This checks literal argument contracts through MOD002–MOD007. Dynamic
arguments retain TASK002. The result does not certify execution identity,
phase safety, database state, writer fencing or a valid migration chain.
