# ansibler.gway.provider_register

A6 extension for #20 and #1. Reviewed against arthexis/gway-remote-rust
#67, #71, #72 and R9b at 764bdce22356e205ed29c8fca319f5490d18ab01.
Linux only. No dependency from the core scanner or lifecycle collection.
The scanner still treats the extension as unverified.

Run as the unprivileged installation owner under a trusted, stationary
publication fence after switching a verified stable entrypoint. Owner policy
must pin the CLI and digest independently of provider data and control its
ancestors, loader, ledger and provider path throughout. Allow only trusted
playbooks. No initialization, discovery, upgrade, raw database access or
provider execution. Use no_log on the task. For example:

```yaml
- name: Register one installed provider
  ansibler.gway.provider_register:
    binary: /opt/gway/bin/gway-remote
    binary_sha256: "{{ owner_cli_digest }}"
    ledger: /var/lib/example/ledger.sqlite
    source_id: example
    generation: 0
    state: present
    manifest:
      schema_version: 1
      source_id: example
      transport:
        type: stdio
        executable: /opt/example/current/run.py
        executable_sha256: "{{ owner_artifact_digest }}"
        argv: [/opt/example/current/run.py]
      tools: []
  no_log: true
```

Pass an already reviewed mapping. Duplicate YAML keys must be rejected
upstream before Ansible constructs it. The pinned CLI owns canonical JSON,
schema validation, artifact custody and transactional checks. Check mode
uses validate on stdin for present and status for both states, each with
-M. It predicts changes from public evidence only. Private alias evidence,
writer lease and capacity are rechecked by the real mutation. Always send
the explicitly authorized generation. Exact retries are decided by R9b.
Update using a new declaration and current generation. To withdraw, specify
absent and omit manifest. Re-registration requires the tombstone generation.

Mutations have no dry-run flag. Require a matching receipt and status reread.
Unknown means potentially changed. Keep the route closed and reconcile
locally before retry. Never infer success from exit zero. No automatic retry.
The adapter limits stdin to 512 KiB and stdout to 8 KiB per call, drops
stderr and bounds the exchange time. Treat paths and logs as private.

The PR-only r9b job builds gway-remote from the exact source commit above
using Cargo.lock. A disposable network-disabled container installs this
collection offline. An unprivileged owner runs ansible-playbook with a fresh
ledger. Only the fixture builder owns the two identical inert artifacts and
retargets current between runs. Tests compare ledger bytes, inode and mtime,
exercise writer contention, stale generations, validation, update and withdrawal.
An installed-adapter fault injection drops the response after a real commit.
A pending adapter refuses reuse. Across process boundaries the caller must
persist uncertainty, consult status and explicitly authorize any further call.
There is no automatic replay or durable cross-process guard in this module.

Generation and manifest travel through Ansible as raw inputs to prevent
automatic int/dict conversion. Only a JSON integer and a native mapping
are accepted. Boolean generations, strings and floats are refused. The public
check prediction cannot detect a same-byte alias retarget. Apply requires
the private R9b recheck even on an apparent no-op.

Synthetic tests complement the real CLI with malformed output and unavailable
evidence. A5 still needs owner-side integration, restart and explicit rollback
registration before consumer adoption.

## Django migrations (0.2.0)

`ansibler.gway.django_migrate` provides a reusable, local Django adapter.
The application supplies its reviewed project root, settings module and
Django virtual environment (the Ansible Python interpreter); the installer
owns the private database, backup, and existing cooperative lock. This
increment supports a single existing standalone SQLite database and
forward migrations only; no implicit database creation, WAL migration,
other backends, routers or configurable management commands.

- `plan` (also Ansible check mode) uses Django's native migration loader
  against a read-only SQLite connection and returns the graph/plan digest,
  database digest and pending count. It does not run the management command.
- `migrate` compares both independently retained digests with current
  evidence under the existing lock. With a nonempty plan it verifies a
  separate byte-exact backup and its integrity, invokes the native Django
  migration command (including framework migration signals), then observes
  that no migrations remain and checks SQLite integrity. With an empty
  reviewed plan it is a no-op. It does not restore a database automatically.
- `verify` is read-only and refuses while migrations remain.

Only use a trusted, stationary installed release and interpreter. The
controller must separately establish and retain actual service/timer
quiescence, application-specific initialization safety, release provenance,
backup custody and the durable attempt/receipt. The cooperative lock
serializes adapter calls, not other applications. Trusted settings and
migration code must not perform unrelated effects on import. The module
does not certify these external facts. Do not retry a mutation with an
uncertain outcome; reconcile the database and receipt first. Use `no_log`
on the task. Raw exceptions, SQL and migration output are not returned.

The typed effect descriptor in effects/django_migrate.v1.json describes
a store observation in plan/verify and a write in cut requiring fencing,
quiescence and backup. Its existence does not grant phase admission.
An independently pinned controller, argument binding and installed
lifecycle integration remain prerequisites. Arthexis #983 will exercise
the complete application-owned lifecycle; this module does not replace
the production installer by itself.

The PR-only bootstrap job uses pinned Django 5.2.12 in the test environment.
It installs the Galaxy collection into a private fixture and verifies
native forward migration, read-only planning/check mode, retained data,
idempotence, stale/missing evidence, cooperative lock contention, and
uncertain failure with a failing migration. No real deployment is involved.

### Standalone SQLite snapshot (collection 0.3.0)

`ansibler.gway.sqlite_snapshot` retains an independently observed before-image
digest under the same cooperative store lock, after the controller has fenced
and stopped all writers. `plan` and check mode never create destination files.
`backup` creates an owner-private, exclusive, byte-for-byte copy, verifies both
images and synchronizes the file and directory. An identical existing backup
is rechecked without replacement; a conflicting or incomplete backup is
retained and refused. `verify` checks the pinned backup after the database
has changed. A partial result requires reconciliation, not automatic retry.

This contract supports standalone DELETE-mode SQLite only. The 0.3.1 archive
removes fixed database-size ceilings from both snapshot and Django migration.
Image verification streams bytes and a new backup checks available storage.
SQLite, filesystem and caller runtime limits still apply. WAL,
SHM and rollback sidecars, symlinks, non-private ownership, and wrong digests
are refused. The byte check cannot establish integrity, authoritatively detect
uncooperative writers, or certify application recovery; those remain separate
controller obligations. The native Django migration plan and verification
supply independent database checks, not an implicit authorization. The prior
Django module descriptor remains version 0.2.0; collection archive 0.3.1
changes the implementation, not its effects contract.

## Read-only systemd observations (0.3.2)

`ansibler.gway.systemd_observe` reads a fixed set of effective properties
for explicitly named local service units in one systemctl show invocation.
It rejects partial, duplicate or unexpected responses and reports
`changed: false` in both normal and check mode. No wildcard discovery,
arbitrary command execution, start, stop, reload or authorization is
provided. Use it only with product-owned unit declarations and preserve
the product's phase-specific rechecks and health checks; process identity
can change immediately after an observation.
