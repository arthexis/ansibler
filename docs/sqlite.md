# SQLite preparation in the disposable laboratory

Collection 0.5.0 introduces `ansibler.lifecycle.sqlite_migrate`. A3a ends
with a verified backup of the **source** version. Collection 0.6.0 adds
one fenced additive upgrade for existing disposable databases. The module
never opens admission. See [recovery](recovery.md) for 0.7.0. The sqlite-v1 example below is
still limited to plan and backup.

## Admission

Use a trusted play and controller. Supply an admitted attempt and the
SHA-256 of the exact UTF-8 migration.json bytes from the trusted package
authority. Never derive the expected hash from the file under examination.
Protect inventory, extra variables, controller, package and environment.
The module accepts no shell, hooks, templating or SQL arguments. Ansible
still templates play arguments. Never run an untrusted play.

Use a non-root owner on a local Linux filesystem with working SQLite
locking, flock and directory fsync. Reserve a stable canonical private
directory per store. Its parents must be protected against replacement.
The owner controls its contents exclusively. No hostile same-UID writers,
bind aliases or network mounts are supported. The directory and its
pre-existing backups child must be exactly mode 0700, including no special bits. Regular files must be owned,
single-link and protected from group and other writes. These fixed names
are the only accepted relative paths in v1.

Example migration.json with an illustrative digest to replace at packaging

```json
{
  "schema": "sqlite-v1",
  "attempt": "aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa",
  "database": "store.sqlite",
  "destination": "backups",
  "protocol": "directory-flock-v1",
  "writers": ["example.service", "example.timer"],
  "source": 1,
  "target": 2,
  "migrations": [{
    "id": "next",
    "source": 1,
    "target": 2,
    "sha256": "bbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbbb"
  }]
}
```

Each ID names a sibling UTF-8 file such as next.sql. Supply at most 64
unique ordered forward steps, each at most 1 MiB, with exact consecutive
version boundaries and increasing targets. No down scripts are required.
Only content digests and declared compatibility with PRAGMA user_version
are checked. SQL semantics and application compatibility remain unverified.

```yaml
- name: Prepare an offline backup during cut
  ansibler.lifecycle.sqlite_migrate:
    store: /private/lab
    manifest_sha256: "{{ admitted_manifest_digest }}"
    attempt: "{{ admitted_attempt }}"
    operation: backup
```

## Writer contract and failure handling

All listed writers, including timer jobs, must acquire a shared flock on
the directory **before** checking for cut and before opening the database.
They must refuse any cut entry or observation error and hold the lock
until the last handle closes. The controller must establish complete
coverage of this protocol. If any writer is unknown or cannot cooperate,
this adapter is inapplicable. A unit name conveys no permission. This
module does not discover processes or certify stopped systemd units.

* Plan (default) and check mode take a transient exclusive nonblocking
  directory lock, validate the manifest, clean rollback format, identity,
  version, integrity and foreign keys in a read-only transaction. They
  return planned with changed=false. The writer reservation and actual
  backup are still pending. No fence or backup is created.
* Backup repeats validation and holds a separate SQLite BEGIN IMMEDIATE
  reservation while the read snapshot stays open. Contention blocks
  preparation. The module exclusively creates cut and syncs admission
  with attempt, manifest pin, versions and device, inode, size and times.
  It uses SQLite's backup API for backups/ATTEMPT/backup.sqlite, syncs the
  file and directories, reopens and verifies the copy, compares the full
  destination image against the live snapshot, records both SHA-256 digests,
  and rechecks source identity and contract. No fixed database size limit
  applies. Stream image hashes and comparisons in 1 MiB chunks and require
  available storage before writing custody; normal filesystem and SQLite
  resource failures fail closed. The caller controls the operation timeout,
  including blocking filesystem calls.
* The module syncs cut/receipt.json and its directory before publishing
  cut/acknowledged. It then syncs the cut directory before returning backup
  success or starting any migration. Require successful module completion, acknowledgement
  and matching evidence together. A visible receipt alone cannot establish
  a successful sync. A missing acknowledgement after a crash is uncertain.
  Even success leaves cut occupied. A new or repeated attempt cannot adopt
  it. Preserve partial state and investigate offline. Never delete guards
  or replay based on a timeout. Failure after fence creation reports
  incomplete and changed=true. Earlier refusals report blocked.
* Keep logs restricted. The result contains bounded categories, counts,
  versions and the backup digest. Ansible may log task inputs. Keep all
  credentials out of the contract.

## Exact snapshot comparison

Only a clean DELETE-mode database and a fresh empty destination are supported.
After integrity, foreign-key and version checks, the module streams the
clean rollback-format source through a descriptor opened before either
SQLite connection. The source read transaction and separate BEGIN IMMEDIATE
reservation protect that exact inode; file identity, page count, size and
timestamps must agree. The raw descriptor remains open until both SQLite
connections close, avoiding accidental release of POSIX record locks. Image
size does not determine memory usage.

The expected destination starts as this exact snapshot. For the first
commit to an empty backup the module predicts the file change counter,
schema cookie and version-valid-for integer at offsets 24, 40 and 92 as
one. Offset 96 must contain the linked SQLite version number. All four
fields are four-byte big-endian integers. Every byte of the actual file
must equal the prediction. No destination bytes are ignored or used to
derive the expected image. Unsupported SQLite behavior or any mismatch
leaves the cut occupied without a verified receipt or acknowledgement.
This deliberately rejects even logically equivalent files with different
physical layouts. The receipt binds the original exact source and
the actual destination separately.

The installed collection test in tests/unit/test_sqlite.py exercises
ansibler check and ansible-playbook on disposable localhost data. The scanner uses
the pinned offline lifecycle contract described in check.md before running
the play. Module effects remain unverified by static analysis. A separate process
checks SQLite contention at admission and receipt time. These tests
do not prove systemd integration or power loss durability.

## A3b1 · first additive upgrade

Use the same private directory and cooperative writer protocol. In the
example above change schema to sqlite-v2 and add two required fields.
Set revision to the admitted release digest and source_sha256 to the
expected exact clean source image digest. Both are 64 lowercase hex
digits bound by the trusted manifest pin. The release identity is an
admission input. It does not establish the running application revision.
Only use a controlled offline baseline with no existing ansibler_history.
Reject unknown writers, systemd-managed installations and first installs
at the controller. Unit names alone do not certify service state.

Each reviewed file contains exactly one additive statement such as
`CREATE TABLE events(id INTEGER PRIMARY KEY, value TEXT);`. The grammar
allows lowercase simple identifiers, uppercase keywords, up to 32 columns
of INTEGER, TEXT, REAL or BLOB with optional PRIMARY KEY and at most
8192 bytes per step. No comments, expressions, DML, attached databases,
transaction commands, triggers or PRAGMAs. Plan checks the grammar,
digest, versions, snapshot and table availability. SQLite still decides
SQL validity at execution. The installed CLI validates operation against
the pinned offline 0.6.0 collection before the play.

Use operation migrate in one call. Check mode returns planned. A separate
backup operation consumes the cut and cannot be continued. The module
holds the exclusive directory flock and SQLite reservation from backup
through the migration transaction. Compliant writers must still reject
cut after the SQLite commit and after the module exits.

1. The existing receipt and acknowledged marker refer **only to backup**.
   The module syncs intent.json before DDL. It executes the admitted steps
   in order with foreign keys enabled and synchronous FULL. All schema
   changes, per-step history with attempt, SQL hash, revision and manifest
   pin, and user_version share one transaction.
2. Check integrity, foreign keys, target, ordered history and stored table
   definitions. Sync commit_pending.json and recheck the backup digest
   before COMMIT. Errors before commit close the uncommitted connection
   for SQLite rollback. No inverse SQL runs.
3. Sync and reopen the same database, repeat verification, hash the final
   snapshot and recheck the backup. Require success, cut/migration.json
   with migrated_fenced and cut/migration_ack together. The module syncs
   cut again after creating migration_ack and before success. The fence stays
   occupied even on success. No automatic replay or service restart.
4. A marker may be visible during or after a failed directory sync. Treat
   both acknowledgements as insufficient without a successful module result.
   On sync error the module reports changed and incomplete, preserves all
   evidence and blocks replay. Backup acknowledgement failure prevents DDL.
   Migration acknowledgement failure occurs after commit. Reconcile the
   attempt, ledger, database and receipts offline before any recovery.
   An incomplete result may include a committed database. Preserve every
   file. A pending marker is not commit evidence. Real child SIGKILL tests
   cover both sides of commit, leaving a journal before commit or a durable
   ledger after commit. The tests do not prove a hot journal, storage failure
   recovery or a power cut.

## Further increments

A3b2 adds [controlled recovery](recovery.md) in collection 0.7.0.
Ordinary migration still refuses all sidecars. A3b3 rehearses
effective systemd fencing and independent read-only probe authorization in the [guest](systemd-lab.md).
New installs, multiple upgrades and activation remain separate.

## Controller-side copy and promotion reservation

For a product that builds a distinct replacement database (for example a
Django presentation cutover), an Ansible module returning after a backup
cannot maintain the SQLite reservation across later tasks. The reviewed
stdlib-only `bootstrap/sqlite_reservation.py` is a synchronous controller
helper, not a second deployment or authorization mechanism. Vendor the exact
helper in the consumer bundle and verify it against the same Ansibler source
revision used by the controller.

The consumer must first establish a durable service-start gate, drain all
known writers, verify service-account and cgroup quiescence, and control the
private database directory. The helper opens a single raw descriptor **before**
opening the live SQLite connection, verifies standalone DELETE format and
takes `BEGIN EXCLUSIVE` without application SQL. It streams a byte-exact
snapshot to a new owner-private custody file and verifies its hash and the
still-reserved source. The product independently validates integrity and
performs its conversion on that private snapshot. Never open/close another
descriptor to the source inode in the controller process while reserved;
that could drop POSIX SQLite locks.

Before replacing the live path, the helper verifies the prepared candidate,
rechecks the original inode and digest and refuses observed foreign open
handles on that inode. It then atomically promotes the candidate inside the
same private directory, synchronizes the directory and retains the SQLite
reservation on the old inode until context exit. The caller owns the
durable activation/rollback receipt, prior image retention, final database and
release health readback, and ordered reopening of application services.
A partial result or ambiguous interruption must be reconciled; do not
automatically retry. This does not make a database immune to an arbitrary
root process directly changing files. The owner's process and start-gate
contract remains necessary. No fixed database size limit is imposed.
