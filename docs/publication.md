# A4a · one fenced package switch

The controller entry point is `collection.plugins.module_utils.publication.publish`.
It runs only in the disposable integration scenario. The public launcher stays
unchanged. No production backend, writer release, first install or recovery.

The trusted adapter supplies an existing A3b3 Cut over revision A, one private
baseline, an admitted B payload (one inert file, maximum 1 MiB), a pinned
sqlite-v2 manifest and the exact migration receipt digest. Only a successful
migration call can supply confirmation. A visible migration marker alone is
insufficient. In the guest the trusted policy pairs A with schema 1 and B
with schema 3. The store owner independently rechecks the pinned chain, database
identity, ledger, backup and final hashes, integrity, foreign keys and versions.
The gate rechecks unit policy, empty cgroups and stationary counters before
staging, before switching and after readback. The adapter and private parent
must exclude concurrent changes by the same UID or privileged actors.

Publication shares the exclusive consumed reservation with the old probe.
The controller records intent, syncs two fresh directories and exchanges the
single live symlink by same-directory rename. Consumers resolve
`live/current/run.py` and `live/previous/run.py`. Pin a generation directory
descriptor for reads spanning the switch. No guarantee spans two separate
path lookups. A remains intact in baseline. No package code is run.

The effective revision and health here mean the independently readable package
and intact previous alias. They say nothing about a running process. Both fences
stay in place even after success. Only a successful return after the last fsync
acknowledges the receipt digest. On interruption, EIO, failed confirmation or
missing readback, stop and retain intent, package trees, selector, SQLite
evidence and both fences. Neither a visible marker nor a changed alias permits
retry, restart or rollback. A4b requires separate authorization.

Run the unit suite and the existing disposable-systemd CI job. Its dbpublish
case verifies A to B with real stopped writers, negative restart checks and
second-boot alias readback. The VM fixture must never run directly on a host.

## A4b offline console in the disposable guest

The collection controller now exposes `recovery.reconcile`. The only trusted
adapter is in the isolated QEMU image. The image exercises these console
commands on its second boot, once per independent store. Use the image
console as its local administrator. No network, Remote, package download,
interactive sudo or running application is needed.

```sh
python3 -B /opt/guest.py recover dbpublish aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
python3 -B /opt/guest.py rollback dbback aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb
```

The first ID selects the original cut and the second is a fresh one-use
authorization. Values and cases are fixed synthetic inputs in this image.
Do not run these commands on a host or repeat after automatic execution.
There is no general deploy.sh recovery backend yet.

After acknowledged SQL migration the controller retains an independent
owner-protected ticket before publication. Recovery requires the original
store, cut inode and admission, exact package pair, receipt bytes and selector,
real inactive writers, policy and stationary counters, SQL ledger, pristine
committed image and compatible backup. A visible final directory can survive
a failed fsync. Recheck and sync evidence before recording a fresh decision.
Never retry SQL. A reservation alone, missing ticket, conflicting evidence
or interrupted decision is unknown. Keep both fences and inspect offline.

Recover keeps B. Rollback requires an unopened cut, uses the existing SQLite
pre-activation restore under its exclusive lock and checks the restored image
before selecting the saved A baseline matching previous. The pair and custody
remain available. These are ordered steps, not a cross-resource transaction.
An interruption can require manual reconciliation. A durable decision blocks
another lease even after an uncertain start. Never apply an old backup after
writers reopen. Preserve later data and reconcile forward.

The guest permits only previously active units for a bounded window. The
synthetic service checks the selected payload digest and schema and commits
row 99 to WAL. A later rollback is refused. The row is read independently
before and after stopping the writer. The idle timer stays closed. Success
ends with the services stopped and durable fences intact. The lab exercises
controller SIGKILL followed by an orderly VM reboot, not storage power loss
or continuous production operation.

### Controller death during the write window

The SQLite fixture service has an independent systemd RuntimeMaxSec of 15s,
TimeoutStopSec of 2s and no automatic restart. The console checks these
effective properties before authorizing a lease. Loss of the controller
blocks new starts immediately. An existing process can run until its service
deadline. This is a bound from service activation, subject to OS scheduling.

A third isolated store kills the console with SIGKILL while the writer and
timer are active after the WAL commit. The harness waits for systemd timeout,
zero MainPID, process disappearance and an empty cgroup before any cleanup.
It reads the committed row, stops the remaining scheduler, clears the failed
service state and verifies denial of another decision and fresh starts.
The timeout is evidence of an interrupted lease, never successful completion.
