# A3b2 · offline SQLite runbook

Use collection 0.7.0 only in the private, non-root, cooperative laboratory
described in [SQLite preparation](sqlite.md). All writers must honor
directory-flock-v1 and refuse any cut. Require protected paths, local
durable storage, one database, the original sqlite-v2 package and a
trusted controller with independent records. Do not operate on live
services, untrusted SQLite files or concurrent same-UID changes. No
systemd service is stopped or started here. See [the A3b3 guest experiment](systemd-lab.md) for the separate service boundary.
Neither operation removes the cut or executes forward or inverse SQL.

## Admission

1. Stop if the attempt, compatible code, complete writer coverage,
   activation history or external effects are uncertain. Retain every
   original. Do not open the original database with a SQLite client.
2. The controller supplies the original manifest digest and attempt plus
   a separately admitted SHA-256 of recovery.json in the store. Use the
   exact fields below. These are illustrative placeholders. Never
   manufacture approval from the directory being recovered. The trusted
   controller must attest no production writes or effects and retain
   independent evidence of successful migration before authorizing restore.
   A visible acknowledgement after an I/O error is insufficient.

```json
{
  "operation": "recover_clone",
  "manifest_sha256": "<original manifest SHA-256>",
  "attempt": "<original attempt>",
  "revision": "<admitted revision SHA-256>",
  "device": 101,
  "inode": 234,
  "expected_sha256": "<independent serialized committed image SHA-256>",
  "version": 1,
  "phase": "pre_activation",
  "writes": "none",
  "effects": "none",
  "confirmed_receipt": null
}
```

3. Scan the trusted play with ansibler check and the pinned offline
   lifecycle root. Run check mode first. recovery_planned validates
   inputs and inventory only. It creates no custody or SQLite connection.
   Require a fresh protected work area and sufficient space for multiple
   copies. Each original must be nonempty. Check the capacity for the actual
   copy set and stream all file digests and copies instead of imposing a
   database-size ceiling.

```yaml
- name: Verify an offline recovery candidate
  ansibler.lifecycle.sqlite_migrate:
    operation: recover_clone
    store: /private/lab
    manifest_sha256: "{{ admitted_manifest }}"
    attempt: "{{ admitted_attempt }}"
    recovery_sha256: "{{ admitted_recovery }}"
```

## Choose one operation per cut

**recover_clone** can establish a cut or use a matching admitted cut.
With an exclusive directory lock, inventory the database, rollback journal
or WAL and optional SHM. Reject mixed or unexpected suffixes. Preserve
the raw set in cut/recovery/raw and sync custody.json before opening
a disposable stage. Record device, inode, owner, group, mode, link count, size, nanosecond
mtime and ctime, and digest. Exclude atime because reading may advance it. Recheck the set for drift. Only SQLite on stage may replay a hot
journal or checkpoint WAL. Rebuild the volatile SHM index there.
Require exact expected image bytes, integrity, foreign keys, source or
target version and, for target, matching migration history and definitions.
clone_verified certifies only this independent candidate. Original bytes
stay in place. No automatic promotion or second operation is supported.
Without a trusted committed image digest stop for offline investigation.

**restore_backup** is a separate module operation for a confirmed,
still-fenced upgrade. Use that operation in both play and authorization.
Set version to target, expected_sha256 to the previously confirmed
post-migration image and confirmed_receipt to the independently retained
SHA-256 of cut/migration.json. Require the original clean device/inode,
matching ledger, receipt set, hashes and no sidecars or other fence events.
A changed current image blocks replacement even with a new ticket.
After custody, verify the exact backup and source version on a private
copy. Sync replace_pending.json before replacing store.sqlite atomically
on the same filesystem. Sync both directories and verify again. The
restored file is private and has a new inode. Keep its matching code
offline until separate authorization. No deployment command is added.

## Interruption and errors

Require the module result, matching result.json and synced ack together.
On an error, missing evidence, SIGKILL or lost response retain the cut.
A pending replacement can mean either image is present. Compare the raw
inventory, independent digests, backup and ledger offline. Never infer
success from a missing file or replay a consumed request. An existing
recovery directory always blocks another attempt. Escalate ambiguous
cases for manual reconciliation on a separate copy. Never delete a
journal, reset the cut or restart writers as a recovery shortcut.

Tests kill SQLite writers with dirty pages in DELETE and WAL mode and
kill a restore process immediately after replacement. Injected sync
failures cover custody and the final visible acknowledgement. These
are process and I/O tests, not hardware power-loss certification.
