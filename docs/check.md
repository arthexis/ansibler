# Static check v1

Use `ansibler check [directory] --json` from a trusted installation. The
default directory is the current one. When it contains an `ansible/`
subdirectory the scan starts there. Otherwise pass a dedicated Ansible
tree. All UTF-8 .yml and .yaml files below the scan root are in scope.
Use a stationary checkout with no concurrent writers. Directories reached
through links, linked files, special YAML files and references outside
the tree are unsupported. Imports only link to discovered artifacts.

## Supported evidence

* The pinned adapter uses Ansible Lint 25.12.0 FormattedYAML in YAML 1.1
  mode with ruamel.yaml 0.19.1 and Ansible Lint Task.normalized_task
  with ansible-core 2.19.5. Action validation must stay disabled to
  avoid loading plugins. Upgrade the pins, hashes and boundary tests
  together. These Python APIs can change between upstream releases.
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
* Variables, inventory YAML and declarations are classified by path
  and parsed for structure only. No variable precedence, expression
  evaluation, argument contracts, phase rules or runtime checks.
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
| GRAPH002, TASK002, YAML003 | Dynamic include or reference, templated action or arguments, encrypted file |

The last row is `unverified` even for includes with literal filenames.
Exit 0 means no structural errors. Inspect the unverified count before
relying on a result. Exit 1 means errors. Exit 2 means usage or scan
failure, including global limits and unsupported dependencies. In that
case stderr reports failure and no complete JSON report is guaranteed.

CI scans the committed tree with the installed wheel. The CLI installed
by the generated playbook repeats that check twice, compares output bytes
and snapshots, then verifies a seeded missing import in a disposable copy.
