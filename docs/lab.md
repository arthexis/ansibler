# A2a · disposable lifecycle rehearsal

The installed 0.7.0 CLI runs a one-shot Linux process rehearsal. It never
activates an application. Use an unprivileged trusted controller, a private
local filesystem with flock and directory fsync, and a stable project tree
without concurrent editors. All three operations refuse effective UID 0 before opening the lab. Keep the state parent under operator control.
A lab is one directory inode. Another directory is an independent experiment
with entirely separate children. No fence protects an external service.

## From an installed wheel

```sh
export ANSIBLER_BIN="$(realpath "$(command -v ansibler)")"
work="$(mktemp -d)"
mkdir -m 700 "$work/project" "$work/state"
cd "$work/project"
ansibler init --template consumer-v1 --provider lab --write
```

Replace the empty services field in ansible/release.yml with this example.
Keep the generated profile lab and all three empty task lists.

```yaml
services:
  api: {needs: [worker]}
  worker: {needs: []}
```

```sh
./deploy.sh plan --lab "$work/state"
# Review the order and copy the reported digest into DIGEST.
./deploy.sh apply --lab "$work/state" --approve "${DIGEST:?review plan first}"
./deploy.sh status --lab "$work/state"
```

The CLI requires exactly this argument order. Plan and status leave both
trees unchanged. Plan uses temporary private scanner storage. JSON lines
contain the schedule or bounded phase and attempt evidence. Exit 0 means
a valid plan, completed exercise or empty/completed status. Exit 1 means
busy, incomplete, occupied or failed validation/execution. Exit 2 covers
unsupported operations, missing lab arguments and launcher errors.

## Admission and evidence

The installed template supplies hook bytes. Only the generated six hook
files and a v2 release are admitted as YAML. Additional YAML, links,
changed hook content, migrations, entrypoints, non-lab profiles, missing
services and more than 16 combined services and timers fail before admission.
The isolated static scanner validates a bounded snapshot. Only REF002 and
DEP004 can remain unverified. Authority paths and stores are logical labels,
and timers are additional workers. No inventory, database, timer schedule,
provider hooks or host policy is evaluated. Review the declaration itself
as well as the plan. Approval binds its exact bytes, hooks, declaration
location and lab identity. It detects drift but cannot authenticate a signer.

Apply locks the directory, recomputes the plan and persists an exclusive
attempt marker before spawning any worker. The marker binds the location,
lab identity, random attempt and approved digest. Status takes a nonblocking shared
lock. While apply holds the exclusive lock, status reports busy, fenced
and exit 1 even if terminal markers are already visible. A nonempty lab rejects every later
apply, including an interrupted A → B → A sequence. Preserve interrupted
state for inspection. No retry, adoption or automatic cleanup of receipts.

1. pre_cut starts fixed isolated Python children in dependency order. Each
   must reply over a private pipe. Timer workers start last.
2. cut checks health and closes pipes in reverse order, including all
   declared writers. Each process must exit successfully within three
   seconds. Only an empty set earns the quiesced marker.
3. post_cut starts fresh children, checks the effective ordered roster and
   probes every child again. Healthy records the probe. Complete also
   requires successful teardown. No worker is intended to survive the CLI.
   On parent death the pipes close. An interrupted receipt cannot prove
   cleanup. A completed receipt describes past evidence, never live health.

### Interpreting the final receipt

Progress markers describe observed steps. A visible directory alone cannot
establish that its parent fsync returned successfully. After the final
workers exit successfully, apply creates stop_observed and syncs the lab
directory. Only after that sync returns and cleanup succeeds does it
publish complete under the same exclusive lock. A reader requires the
entire ordered prefix including stop_observed and complete. Older receipts
without the stop evidence cannot establish completion.

A failed or interrupted sync can leave stop_observed visible. Without
complete, status returns 1 and keeps the attempt fenced for inspection.
The complete acknowledgement itself is deliberately unsynced. A crash
can lose it even after a successful apply. That gives an incomplete result
on restart. When present, it attests to the prior successful sync under
the private, trusted filesystem assumption. It makes no claim about
delivery of the final CLI output, the CLI exit code after publication,
or the current state of any service.

## Remaining work against a Python consumer

| Increment | Boundary |
| --- | --- |
| A2a | Installed launcher, plan/apply/status, disposable process ordering, attempt evidence. No host changes. |
| A2b | Shared Ansible collection, authenticated package and authority exports, effective systemd policy from that same manifest, real timer inhibition, drain, reboot-safe service fence, health and bounded diagnostic transport. Test in a disposable VM. |
| A3 | SQLite writer custody, journal handling, consistent backups, migrations and verification. |
| A4 | Activation, offline recover for the exact attempt and compatible rollback. Separate remove later. Restore stays internal and repair is deferred. |
| A5–A6 | Disposable consumer acceptance followed by domain-specific modules and enrollment. |

The Python audit motivates these gaps. It does not authorize replacing an
existing deploy script or changing a production installation.

### Required A2b/A4 acceptance · effective revision

A2a complete describes disposable worker teardown only. Before host support,
A2b must establish the following evidence contract and A4 must enforce it
through activation and recovery.

* Plan distinguishes requested, installed, active and admitted targets.
  A different current release is expected during an upgrade. Block mutation
  on a requested/admitted mismatch or unresolved baseline evidence.
* Apply requires independent readback of both installation and activation
  matching the requested target plus passing declared health checks.
  Missing, conflicting or stale evidence prevents success even on exit 0.
* Status separates admission, staging, activation and verification. Report
  incomplete for unfinished transitions and unknown for unavailable evidence.
  Keep exact identifiers internal to receipts and verification. Consumer
  entrypoints remain stable under current and previous.
* Required synthetic regression in A2b, repeated with A4 activation: request
  and admit B while A is active. Have a backend rebuild A and return 0 with
  healthy A. Independent readback still identifies A. Assert nonzero apply,
  preserved mismatch evidence and no verified completion. Repeat without
  readback and require unknown. No external provider is needed.
