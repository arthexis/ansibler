# Consumer template v1

Use an existing, trusted Linux project directory and the installed 0.5.0
CLI. The template identifier and release schema version evolve separately.

```sh
project="$(mktemp -d)/GWay Remote"
mkdir "$project"
ansibler init "$project" --template consumer-v1 --provider remote_example --plan
ansibler init "$project" --template consumer-v1 --provider remote_example --write
ansibler init "$project" --template consumer-v1 --provider remote_example --check
ansibler check "$project" --json
```

The folder name is arbitrary. The provider is a lowercase logical identifier
up to 63 characters starting with a letter, followed by letters, digits,
underscores or hyphens. It is quoted as data in the declaration and copied
into the instructions. The CLI does not infer a node or a provider from a
path. Plain `init` still selects the two-file installer template `v1`.

```text
deploy.sh                         0755, shared launcher
ansible/
  README.md
  release.yml                     schema 2
  hooks/
    pre_cut/main.yml              imports tasks/main.yml
    pre_cut/tasks/main.yml        empty task list
    cut/main.yml
    cut/tasks/main.yml
    post_cut/main.yml
    post_cut/tasks/main.yml
  migrations/README.md
```

The ten files are managed seeds. Preview and check make no changes.
A changed seed, wrong launcher mode, symlink, linked file, blocked parent
or alternate release.yaml blocks all creation. Existing unrelated files
stay untouched. Use a single writer. As with the installer, interruption
can leave a partial tree. Review conflicts and generate into a fresh
directory to compare upgrades. Customize the task lists and release.yml,
then use `ansibler check` to analyze the project. The separate
`init --check` compares exact seed bytes and reports intentional edits.

## Declaration and extension points

[Release v1](release.md) continues to work. Both versions accept literal
current/run.py and previous/run.py alongside stable bin entrypoints.
Do not encode a revision in an external path. The check tests lexical
shape, not alias ownership or the identity of its target.

Schema 2 adds exactly two required sections. See the [synthetic timer
example](../tests/fixtures/consumer/release.yml).

- `authority.profile` names a reusable profile. `authority.paths` maps
  each logical store to one authority key, using identifier syntax.
  REF001 reports missing or extra store references. REF002 always
  records missing runtime evidence for the effective profile and paths.
  Supply verified inventory separately. No local credentials or host
  settings are generated.
- `timers` maps each logical timer to a declared service. DEP003 rejects
  a missing service. The store's writers list names the service performing
  the write, never the timer. DEP004 records that scheduler state and
  quiescence still need proof. A reference does not establish that the
  declared writer list is complete.

The starter has no services, stores, executable migrations or entrypoints.
Only declare resources that actually exist. Put migration entries in
`ansible/migrations/<revision>/<store>/main.yml`. The three imports are
extension points, without orchestration or a guarantee of ordering.
Release artifact verification, admission, fencing and recovery still
require runtime implementation. Do not execute generated plays in CI.

## Launcher contract

The same shell file is shipped to every provider. Invoke it by path from
a trusted checkout. The operator must set ANSIBLER_BIN to the absolute
canonical path to a trusted installed CLI outside untrusted control.
The version check is a compatibility test. It cannot authenticate an
arbitrary executable. The launcher never searches PATH for Ansibler,
installs packages, sources project configuration or downloads code.

The launcher checks for a regular declaration relative to its location,
rejects linked launcher and declaration files, checks the CLI version,
then replaces itself with the installed executable in a minimal environment.
Its interface is `ansibler deploy --declaration <absolute-path> -- <original arguments>`.
Argument boundaries and the final exit code are preserved.

**0.5.0 has no deployment runtime.** Supported interface names still exit
2 with an explicit unsupported message. A local test double checks argument
forwarding and exit 37 without running any playbook. Future work covers
plan, apply and status in A2, then recover and rollback in A4. Separate
remove follows recovery. Restore is internal to backup handling and repair
is deferred. An existing deploy.sh requires manual compatibility review.

## Compatibility and measurement

The [compatibility fixtures](../tests/fixtures/compat) intentionally
preserve five conservative errors on the pinned baseline. MOD004 flags
scalar uri.status_code, structured debug.msg and include_tasks.apply as
a mapping. Core can coerce a numeric HTTP status to a list, debug accepts
raw values and task includes can take an apply map. Documentation metadata
alone cannot establish the runtime behavior. PATH001 rejects relative
role traversal even when the example resolves inside the root. YAML001
rejects aliases until a safe bounded expansion model exists. Keep reviewing
these as compatibility gaps, without inferring consumer defects.

Run `python tests/integration/baseline.py` after installing the wheel.
The trusted synthetic graph has 100 files importing one shared file,
1,001 tasks and 101 parser calls. The script measures elapsed time for
a separate cold CLI invocation and the Linux child high-water RSS in KiB.
RSS is a peak for a process, not the sum across the process tree.
Timing and memory are observations without gating thresholds. Full CI
still runs installation, self-generation, customization and negative tests.
