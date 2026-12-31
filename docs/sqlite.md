# SQLite preparation in the disposable laboratory

Collection 0.5.0 introduces `ansibler.lifecycle.sqlite_migrate`. A3a ends
with a verified backup of the **source** version. The module never applies
SQL, opens admission, restores data or marks a migration complete. A
consumer requiring those operations must stop at planning.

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
pre-existing backups child must be mode 0700. Regular files must be owned,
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
  file and directories, reopens and verifies the copy, computes SHA-256,
  and rechecks source identity and contract. The 64 MiB limit and
  cooperative 30 second progress budget bound ordinary lab work. Blocking
  filesystem calls still need an outer timeout.
* The module syncs cut/receipt.json and its directory before publishing
  cut/acknowledged. Require successful module completion, acknowledgement
  and matching evidence together. A visible receipt alone cannot establish
  a successful sync. A missing acknowledgement after a crash is uncertain.
  Even success leaves cut occupied. A new or repeated attempt cannot adopt
  it. Preserve partial state and investigate offline. Never delete guards
  or replay based on a timeout. Failure after fence creation reports
  incomplete and changed=true. Earlier refusals report blocked.
* Keep logs restricted. The result contains bounded categories, counts,
  versions and the backup digest. Ansible may log task inputs. Keep all
  credentials out of the contract.

The installed collection test in tests/unit/test_sqlite.py exercises
ansibler check and ansible-playbook on disposable localhost data. Static
analysis leaves external module effects unverified. A separate process
checks SQLite contention at admission and receipt time. These tests
do not prove systemd integration or power loss durability.

A3b must address raw custody and controlled recovery of WAL and hot
journals, SIGKILL and storage faults, integration with service fencing,
transactional forward execution and independent schema/data postconditions.
Sidecars and WAL headers currently block admission. Never discard journals.
Future restoration requires a compatible code/data pair and proof that
no new production writes or effects would be lost. Otherwise reconcile
forward. Publication, activation and recovery commands remain separate.
