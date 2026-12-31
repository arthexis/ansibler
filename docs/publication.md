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
