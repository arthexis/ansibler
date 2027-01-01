# Local production activation (P2, issue #46)

The reusable stdlib helpers are source-bundle components, not a network
service or a dependency on an installed Ansibler CLI. Vendor
`bootstrap/activation.py`, `bootstrap/writer_observation.py` and
`bootstrap/sqlite_reservation.py` from the same reviewed pin, in a
`bootstrap/` package on the local application helper's import path.
Ansible invokes the reviewed product entrypoint locally under its existing
installation authority. The application controls its actual services,
units, database paths, identity, migration and health readback. No remote
admission, generic command executor or new deployment authorization is
introduced.

## Contract

* Keep a canonical owner-controlled installation root, immutable staged
  release, private 0700 evidence directory, and full revision. Verify the
  release contents and existing provider before calling the helper.
* `Activation.begin()` creates the exclusive durable activation-pending
  marker and writer fence. Every real writer (including socket instances,
  timers and maintenance units) must obey the fence. There is no automatic
  recovery of a pending marker.
* `WriterObservation` checks actual systemd activity, cgroups, service UID
  and SQLite sidecars. Declare complete product-specific unit and cgroup
  inventory. The bounded wait only observes normal teardown. The product
  must stop services and independently validate effective gate configuration.
* Prepare the isolated candidate and independently verified custody while
  no new writes are possible. `record_backup` records the exact private
  custody path before promotion. Existing stores require a backup.
  Preparation must not alter the live resource.
* For standalone SQLite use the continuous `SQLiteReservation` across
  snapshot, private candidate preparation and promotion; do not reopen the
  live inode in that process while reserved. The candidate must pass its
  native integrity and product checks. Release the reservation immediately
  after promotion (and on every exceptional path), not after service start.
  The product owns cleanup of temp files and any restored before-image.
* The synchronous `activate` orchestrator observes quiescence before and
  after promotion, verifies the candidate, moves the pointer and only then
  reopens writers. Before reopening, restore only a resource actually
  changed by promotion, while still fenced. After reopening, any failed
  health check re-fences and stops the service; it never restores over
  possible new writes.
* Success and pre-writer rollback publish unique durable evidence before
  removing pending state. Any uncertain interruption requires explicit
  reconciliation; a later invocation never blindly retries.

## Next consumer

Arthexis 4.x will adopt these primitives in a normal upgrade (not repeat
the legacy 2.x transition). P3 wires real stop/start, timer and provider
state, native Django migration/seed and database verification, then tests
the whole composition in its normal deployment CI. Arthexis retains its
legacy cutover custody logic and its actual health/listener and publication
registration checks until reconciled. The current P2 tests exercise the
transaction, SQLite reservation and mocked OS observations, not a real
Arthexis deployment. No claim of production accreditation is made before P3.

## Native candidate migration and controller evidence

Bundle the exact `extensions/gway/plugins/modules/django_migrate.py` and
`sqlite_snapshot.py` beside `bootstrap/candidate_migration.py`. Their core
classes are reused verbatim, independent of the Ansible CLI. The
unprivileged application interpreter runs `plan`, `apply` and `verify` as
three separate processes against a canonical owner-private candidate.
The first independently obtains the native graph and before-image digest.
When a schema migration is pending, it takes a private exact candidate
backup using the native snapshot core; no extra copy is made for a no-op
graph. Apply refuses plan/database drift. After the product's seed hook,
verify checks graph continuity, no remaining migrations, integrity, foreign
keys, and the preserved candidate backup. Source custody remains in the
original root-owned snapshot under the single continuous
`SQLiteReservation`; these module invocations never open the live data
file. Retain the three local typed receipts in deployment custody before
promoting the candidate. The consumer must check the final candidate
digest against the verified receipt and independently verify its generation
and readiness.

`prepare_ansible_controller` now exposes `controller_source` and
`controller_version` from the actual selected interpreter. The consumer
passes that tuple to `Activation`, which records it in the existing
activation receipt instead of introducing another journal or warning on
success. The fallback warning remains unchanged.
