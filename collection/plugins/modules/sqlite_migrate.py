#!/usr/bin/python
"""A3b1. Prepare or migrate SQLite in a private cooperative store."""

from __future__ import annotations

import fcntl
import hashlib
import json
import os
import re
import sqlite3
import stat
import time
from contextlib import closing
from dataclasses import dataclass
from pathlib import Path

DOCUMENTATION = """
---
module: sqlite_migrate
short_description: Validate a forward chain and prepare a verified SQLite backup
description:
  - For one private cooperative laboratory store. Only sqlite-v2 supports additive table migrations.
version_added: "0.5.0"
author: Ansibler contributors
options:
  store:
    type: str
    required: true
    description: Canonical private directory containing migration.json.
  manifest_sha256:
    type: str
    required: true
    description: Trusted digest of the admitted manifest bytes.
  attempt:
    type: str
    required: true
    description: Admitted 32 digit lowercase hexadecimal attempt.
  recovery_sha256:
    type: str
    description: Trusted recovery admission digest for clone or restore only.
  operation:
    type: str
    choices: [plan, backup, migrate, recover_clone, restore_backup]
    default: plan
    description: Check mode always plans.
attributes:
  check_mode:
    support: full
    description: Validate without creating a fence or backup.
"""
EXAMPLES = """
- name: Inspect the admitted store
  ansibler.lifecycle.sqlite_migrate:
    store: /private/lab
    manifest_sha256: "{{ admitted_manifest_digest }}"
    attempt: "{{ admitted_attempt }}"
    operation: plan
"""
RETURN = """
state:
  description: Plan, backup, migration, clone or restoration outcome. Failure is blocked or incomplete.
  type: str
  returned: always
"""


def require(ok: bool) -> None:
    if not ok:
        raise ValueError


def unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    require(len(result) == len(pairs))
    return result


def hex_id(value: object, length: int) -> None:
    require(
        isinstance(value, str)
        and len(value) == length
        and bool(re.fullmatch("[a-f0-9]+", value))
    )


def protected(path: Path, directory: bool = False) -> os.stat_result:
    info = path.lstat()
    require(info.st_uid == os.geteuid() and not info.st_mode & 0o022)
    if directory:
        require(stat.S_ISDIR(info.st_mode) and stat.S_IMODE(info.st_mode) == 0o700)
    else:
        require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    return info


def file_bytes(path: Path, limit: int) -> bytes:
    require(0 < protected(path).st_size <= limit)
    with path.open("rb") as stream:
        data = stream.read(limit + 1)
    require(0 < len(data) <= limit)
    return data


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def version(value: object) -> int:
    if type(value) is not int or not 0 <= value < 2**31:
        raise ValueError
    return value


@dataclass(frozen=True)
class Step:
    name: str
    target: int
    sha256: str
    table: str
    sql: str


def table_name(sql: str) -> str:
    # One statement in a closed grammar. No expressions, virtual tables,
    # transaction control, triggers, PRAGMAs, comments or identifiers to expand.
    ident = r"[a-z][a-z0-9_]{0,62}"
    column = rf"{ident} (?:TEXT|INTEGER|BLOB|REAL)(?: PRIMARY KEY)?"
    match = re.fullmatch(
        rf"CREATE TABLE ({ident}) *\(({column}(?:, *{column}){{0,31}})\);?", sql, re.ASCII
    )
    if not match or match[1].startswith(("sqlite_", "ansibler_")):
        raise ValueError
    return match[1]


@dataclass(frozen=True)
class Chain:
    source: int
    target: int
    count: int
    steps: tuple[Step, ...]
    revision: str | None
    baseline: str | None


def contract(root: Path, pin: str, attempt: str) -> Chain:
    hex_id(pin, 64)
    hex_id(attempt, 32)
    raw = file_bytes(root / "migration.json", 65536)
    require(digest(raw) == pin)
    spec = json.loads(raw.decode("utf8"), object_pairs_hook=unique)
    require(
        isinstance(spec, dict)
        and set(spec)
        == ({"revision", "source_sha256"} if spec.get("schema") == "sqlite-v2" else set())
        | {
            "schema",
            "attempt",
            "database",
            "destination",
            "protocol",
            "writers",
            "source",
            "target",
            "migrations",
        }
    )
    require(spec["schema"] in ("sqlite-v1", "sqlite-v2") and spec["attempt"] == attempt)
    upgrade = spec["schema"] == "sqlite-v2"
    if upgrade:
        hex_id(spec["revision"], 64)
        hex_id(spec["source_sha256"], 64)
    steps: list[Step] = []
    require(spec["database"] == "store.sqlite" and spec["destination"] == "backups")
    require(spec["protocol"] == "directory-flock-v1")
    writers = spec["writers"]
    require(isinstance(writers, list) and 0 < len(writers) <= 32)
    require(
        all(
            isinstance(w, str) and re.fullmatch(r"[a-z][a-z0-9_-]{0,62}\.(service|timer)", w)
            for w in writers
        )
    )
    require(len(set(writers)) == len(writers))
    source = last = version(spec["source"])
    migrations = spec["migrations"]
    require(isinstance(migrations, list) and 0 < len(migrations) <= 64)
    ids = set()
    for entry in migrations:
        require(isinstance(entry, dict) and set(entry) == {"id", "sha256", "source", "target"})
        name = entry["id"]
        require(
            isinstance(name, str)
            and re.fullmatch("[a-z][a-z0-9_-]{0,62}", name) is not None
            and name not in ids
        )
        ids.add(name)
        require(version(entry["source"]) == last and version(entry["target"]) > last)
        last = entry["target"]
        sql = file_bytes(root / (name + ".sql"), 1048576)
        require(digest(sql) == entry["sha256"] and bool(sql.decode("utf8").strip()))
        if upgrade:
            require(len(sql) <= 8192)
            literal = sql.decode("utf8").strip()
            steps.append(Step(name, last, entry["sha256"], table_name(literal), literal))
    require(last == version(spec["target"]))
    return Chain(
        source, last, len(ids), tuple(steps), spec.get("revision"), spec.get("source_sha256")
    )


def identity(db: Path) -> tuple[int, ...]:
    info = protected(db)
    require(100 <= info.st_size <= 64 * 1024 * 1024)
    for suffix in ("-wal", "-shm", "-journal"):
        try:
            Path(str(db) + suffix).lstat()
        except FileNotFoundError:
            continue
        raise ValueError
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns


def header_check(db: Path) -> None:
    # Never close an unrelated descriptor on the source while SQLite holds
    # POSIX record locks. Closing one would release this process's locks.
    with db.open("rb") as stream:
        header = stream.read(20)
    require(header.startswith(b"SQLite format 3\x00") and header[18:20] == b"\x01\x01")


def connect(path: Path, mode: str) -> sqlite3.Connection:
    return sqlite3.connect(
        path.as_uri() + "?mode=" + mode, uri=True, timeout=0, isolation_level=None
    )


def verify(conn: sqlite3.Connection, source: int, deadline: float) -> None:
    conn.set_progress_handler(lambda: int(time.monotonic() > deadline), 1000)
    conn.execute("PRAGMA trusted_schema=OFF")
    conn.execute("PRAGMA temp_store=MEMORY")
    if not conn.in_transaction:
        conn.execute("BEGIN")
    require(conn.execute("PRAGMA user_version").fetchone() == (source,))
    require(conn.execute("PRAGMA integrity_check").fetchall() == [("ok",)])
    require(conn.execute("PRAGMA foreign_key_check").fetchone() is None)


def equivalent(src: sqlite3.Connection, copy: Path, size: int) -> tuple[str, str]:
    # Read through the live transaction. Opening and closing the source path
    # separately here would drop the process's POSIX SQLite locks.
    image = src.serialize()
    require(len(image) == size)
    source_hash = digest(image)
    expected = bytearray(image)
    del image
    # Fresh, empty destination, first DELETE-mode commit. Predict every
    # rewritten header field independently, never mask destination bytes.
    for offset in (24, 40, 92):
        expected[offset : offset + 4] = (1).to_bytes(4, "big")
    major, minor, patch = sqlite3.sqlite_version_info
    expected[96:100] = (major * 1000000 + minor * 1000 + patch).to_bytes(4, "big")
    actual = file_bytes(copy, size)
    require(actual == expected)
    return source_hash, digest(actual)


def sync(path: Path) -> None:
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def acknowledge(fence: Path, name: str) -> None:
    # Publication can be visible before the parent entry is durable. On EIO
    # retain all evidence and let the caller report an incomplete operation.
    (fence / name).mkdir(mode=0o700)
    sync(fence)


def write(path: Path, data: dict[str, object]) -> None:
    with path.open("x", encoding="ascii") as out:
        json.dump(data, out, sort_keys=True)
        out.flush()
        os.fsync(out.fileno())
    sync(path.parent)


@dataclass
class Preparation:
    changed: bool = False

    def run(
        self,
        store: str,
        manifest_sha256: str,
        attempt: str,
        operation: str,
        check: bool,
        recovery_sha256: str | None = None,
    ) -> dict[str, object]:
        root = Path(store)
        require(
            os.geteuid() != 0
            and str(root.resolve(strict=True)) == store
            and operation in ("plan", "backup", "migrate", "recover_clone", "restore_backup")
        )
        protected(root, True)
        fd = os.open(root, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            require(os.path.samestat(os.fstat(fd), protected(root, True)))
            if operation in ("recover_clone", "restore_backup"):
                return reconcile(
                    self,
                    root,
                    manifest_sha256,
                    attempt,
                    operation,
                    check,
                    recovery_sha256 or "",
                )
            require(recovery_sha256 is None)
            return self.prepare(
                root,
                manifest_sha256,
                attempt,
                operation != "plan" and not check,
                operation == "migrate",
            )
        finally:
            os.close(fd)

    def prepare(
        self, root: Path, pin: str, attempt: str, backup: bool, migrate: bool = False
    ) -> dict[str, object]:
        require(hasattr(sqlite3.Connection, "serialize"))
        chain = contract(root, pin, attempt)
        require(not migrate or bool(chain.steps))
        db = root / "store.sqlite"
        dest = root / "backups"
        protected(dest, True)
        fence = root / "cut"
        target = dest / attempt
        require(not os.path.lexists(fence) and not os.path.lexists(target))
        original = identity(db)
        header_check(db)
        deadline = time.monotonic() + 30
        with closing(connect(db, "ro")) as src:
            require(src.execute("PRAGMA journal_mode").fetchone() == ("delete",))
            verify(src, chain.source, deadline)
            require(identity(db) == original)
            if chain.steps:
                require(digest(src.serialize()) == chain.baseline)
                names = {step.table for step in chain.steps}
                require(len(names) == chain.count)
                names.add("ansibler_history")
                for name in names:
                    require(
                        src.execute(
                            "SELECT 1 FROM sqlite_schema WHERE name=? COLLATE NOCASE", (name,)
                        ).fetchone()
                        is None
                    )
            result: dict[str, object] = dict(
                changed=False,
                state="planned",
                source=chain.source,
                target=chain.target,
                count=chain.count,
            )
            if not backup:
                return result
            # Keep the read transaction open to prevent replacement by a SQLite
            # commit. A separate connection reserves the sole writer slot.
            with closing(connect(db, "rw")) as guard:
                if migrate:
                    guard.execute("PRAGMA foreign_keys=ON")
                    guard.execute("PRAGMA trusted_schema=OFF")
                    guard.execute("PRAGMA synchronous=FULL")
                    require(guard.execute("PRAGMA foreign_keys").fetchone() == (1,))
                guard.execute("BEGIN IMMEDIATE")
                require(identity(db) == original)
                fence.mkdir(mode=0o700)
                self.changed = True
                sync(root)
                admission: dict[str, object] = dict(
                    attempt=attempt,
                    manifest_sha256=pin,
                    revision=chain.revision,
                    identity=original,
                    source=chain.source,
                    target=chain.target,
                )
                write(fence / "admission.json", admission)
                target.mkdir(mode=0o700)
                sync(dest)
                copy = target / "backup.sqlite"
                copy.touch(mode=0o600, exist_ok=False)

                def progress(status: int, remaining: int, total: int) -> None:
                    require(
                        status in (sqlite3.SQLITE_OK, sqlite3.SQLITE_DONE)
                        and time.monotonic() < deadline
                    )

                with closing(connect(copy, "rw")) as output:
                    src.backup(output, pages=128, progress=progress, sleep=0)
                sync(copy)
                sync(target)
                identity(copy)
                header_check(copy)
                with closing(connect(copy, "ro")) as saved:
                    verify(saved, chain.source, deadline)
                source_hash, checksum = equivalent(src, copy, original[2])
                require(identity(db) == original and contract(root, pin, attempt) == chain)
                write(
                    fence / "receipt.json",
                    {
                        **admission,
                        "source_sha256": source_hash,
                        "backup_sha256": checksum,
                        "state": "backup_verified",
                    },
                )
                acknowledge(fence, "acknowledged")
                if migrate:
                    require(source_hash == chain.baseline)
                    src.execute("ROLLBACK")
                    evidence = {
                        **admission,
                        "backup_sha256": checksum,
                        "source_sha256": source_hash,
                    }
                    apply_chain(guard, chain, fence, attempt, pin, evidence, deadline)
                    sync(db)
                    sync(root)
                    require(identity(db)[:2] == original[:2])
                    with closing(connect(db, "ro")) as observed:
                        verify(observed, chain.target, deadline)
                        readback(observed, chain, attempt, pin)
                        final_hash = digest(observed.serialize())
                    require(digest(file_bytes(copy, 64 * 1024 * 1024)) == checksum)
                    write(
                        fence / "migration.json",
                        {**evidence, "state": "migrated_fenced", "final_sha256": final_hash},
                    )
                    acknowledge(fence, "migration_ack")
                    return {
                        **result,
                        "changed": True,
                        "state": "migrated_fenced",
                        "backup_sha256": checksum,
                    }
                return {
                    **result,
                    "changed": True,
                    "state": "backup_verified",
                    "backup_sha256": checksum,
                }


def readback(conn: sqlite3.Connection, chain: Chain, attempt: str, pin: str) -> None:
    rows = conn.execute("SELECT * FROM ansibler_history ORDER BY target").fetchall()
    require(
        rows
        == [(s.name, s.sha256, s.target, attempt, pin, chain.revision) for s in chain.steps]
    )
    for step in chain.steps:
        require(
            conn.execute(
                "SELECT sql FROM sqlite_schema WHERE type='table' AND name=?", (step.table,)
            ).fetchone()
            == (step.sql.removesuffix(";"),)
        )


def apply_chain(
    conn: sqlite3.Connection,
    chain: Chain,
    fence: Path,
    attempt: str,
    pin: str,
    evidence: dict[str, object],
    deadline: float,
) -> None:
    require(conn.in_transaction and time.monotonic() < deadline)
    write(fence / "intent.json", evidence)
    conn.execute(
        "CREATE TABLE ansibler_history (id TEXT PRIMARY KEY, sha256 TEXT, target INTEGER UNIQUE, attempt TEXT, manifest TEXT, revision TEXT)"
    )
    for step in chain.steps:
        conn.execute(step.sql)
        conn.execute(
            "INSERT INTO ansibler_history VALUES (?,?,?,?,?,?)",
            (step.name, step.sha256, step.target, attempt, pin, chain.revision),
        )
        conn.execute(f"PRAGMA user_version={step.target}")
    verify(conn, chain.target, deadline)
    readback(conn, chain, attempt, pin)
    require(conn.in_transaction and time.monotonic() < deadline)
    pages = conn.execute("PRAGMA page_count").fetchone()[0]
    size = conn.execute("PRAGMA page_size").fetchone()[0]
    require(pages * size <= 64 * 1024 * 1024)
    write(fence / "commit_pending.json", evidence)
    copy = fence.parent / "backups" / attempt / "backup.sqlite"
    require(digest(file_bytes(copy, 64 * 1024 * 1024)) == evidence["backup_sha256"])
    conn.execute("COMMIT")


LIMIT = 64 * 1024 * 1024
DB = "store.sqlite"


def file_metadata(path: Path) -> dict[str, object]:
    # The read itself may advance atime, including on relatime mounts.
    info = protected(path)
    return dict(
        device=info.st_dev,
        inode=info.st_ino,
        uid=info.st_uid,
        gid=info.st_gid,
        mode=info.st_mode,
        nlink=info.st_nlink,
        size=info.st_size,
        mtime=info.st_mtime_ns,
        ctime=info.st_ctime_ns,
    )


def inventory(root: Path) -> dict[str, dict[str, object]]:
    names = {n for n in os.listdir(root) if n == DB or n.startswith(DB + "-")}
    require(
        names
        in ({DB}, {DB, DB + "-journal"}, {DB, DB + "-wal"}, {DB, DB + "-wal", DB + "-shm"})
    )
    result = {}
    for name in sorted(names):
        path = root / name
        info = file_metadata(path)
        data = file_bytes(path, LIMIT)
        require(info == file_metadata(path) and len(data) == info["size"])
        result[name] = {**info, "sha256": digest(data)}
    return result


def duplicate(source: Path, dest: Path, checksum: object) -> None:
    data = file_bytes(source, LIMIT)
    require(digest(data) == checksum)
    dest.touch(mode=0o600, exist_ok=False)
    with dest.open("r+b") as out:
        require(out.write(data) == len(data))
        out.flush()
        os.fsync(out.fileno())
    require(digest(file_bytes(dest, LIMIT)) == checksum)
    sync(dest.parent)


def record_at(path: Path) -> dict[str, object]:
    data = json.loads(file_bytes(path, 65536), object_pairs_hook=unique)
    if not isinstance(data, dict):
        raise ValueError
    return data


def verified_restore(
    root: Path, chain: Chain, pin: str, attempt: str, expected: str
) -> tuple[Path, str]:
    fence = root / "cut"
    for name in ("acknowledged", "migration_ack"):
        protected(fence / name, True)
    admission = record_at(fence / "admission.json")
    info = protected(root / DB)
    pair = admission["identity"]
    require(
        isinstance(pair, list) and len(pair) == 5 and pair[:2] == [info.st_dev, info.st_ino]
    )
    require(
        admission
        == dict(
            attempt=attempt,
            identity=admission["identity"],
            manifest_sha256=pin,
            revision=chain.revision,
            source=chain.source,
            target=chain.target,
        )
    )
    backup = root / "backups" / attempt / "backup.sqlite"
    protected(backup.parent.parent, True)
    protected(backup.parent, True)
    identity(backup)
    header_check(backup)
    checksum = digest(file_bytes(backup, LIMIT))
    evidence = {**admission, "source_sha256": chain.baseline, "backup_sha256": checksum}
    require(record_at(fence / "receipt.json") == {**evidence, "state": "backup_verified"})
    for name in ("intent.json", "commit_pending.json"):
        require(record_at(fence / name) == evidence)
    require(
        record_at(fence / "migration.json")
        == {**evidence, "state": "migrated_fenced", "final_sha256": expected}
    )
    return backup, checksum


def inspect_image(
    path: Path,
    version_number: int,
    expected: str,
    chain: Chain,
    attempt: str,
    pin: str,
    mutable: bool = False,
) -> None:
    with closing(connect(path, "rw" if mutable else "ro&immutable=1")) as conn:
        verify(conn, version_number, time.monotonic() + 30)
        if version_number == chain.target:
            readback(conn, chain, attempt, pin)
        require(digest(conn.serialize()) == expected)
        conn.execute("ROLLBACK")
        if mutable:
            require(conn.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0] == 0)
    identity(path)
    sync(path)
    sync(path.parent)


def reconcile(
    job: Preparation,
    root: Path,
    pin: str,
    attempt: str,
    operation: str,
    check: bool,
    approval: str,
) -> dict[str, object]:
    chain = contract(root, pin, attempt)
    require(bool(chain.steps))
    hex_id(approval, 64)
    ticket = file_bytes(root / "recovery.json", 65536)
    require(digest(ticket) == approval)
    auth = json.loads(ticket, object_pairs_hook=unique)
    require(isinstance(auth, dict))
    current = inventory(root)
    expected = auth["expected_sha256"]
    hex_id(expected, 64)
    number = version(auth["version"])
    require(number in (chain.source, chain.target))
    require(type(auth["device"]) is int and type(auth["inode"]) is int)
    require(
        auth
        == dict(
            operation=operation,
            manifest_sha256=pin,
            attempt=attempt,
            revision=chain.revision,
            device=current[DB]["device"],
            inode=current[DB]["inode"],
            expected_sha256=expected,
            version=number,
            phase="pre_activation",
            writes="none",
            effects="none",
            confirmed_receipt=auth["confirmed_receipt"]
            if operation == "restore_backup"
            else None,
        )
    )
    fence = root / "cut"
    restore = operation == "restore_backup"
    exists = os.path.lexists(fence)
    if exists:
        protected(fence, True)
        require(not os.path.lexists(fence / "recovery"))
        admission = record_at(fence / "admission.json")
        require(
            admission["attempt"] == attempt
            and admission["manifest_sha256"] == pin
            and admission["revision"] == chain.revision
        )
        pair = admission["identity"]
        require(
            isinstance(pair, list) and pair[:2] == [current[DB]["device"], current[DB]["inode"]]
        )
    if restore:
        require(
            exists
            and number == chain.target
            and set(current) == {DB}
            and current[DB]["sha256"] == expected
        )
        require(
            set(os.listdir(fence))
            == {
                "admission.json",
                "intent.json",
                "receipt.json",
                "acknowledged",
                "commit_pending.json",
                "migration.json",
                "migration_ack",
            }
        )
        backup, checksum = verified_restore(root, chain, pin, attempt, expected)
    if restore:
        require(
            digest(file_bytes(fence / "migration.json", 65536)) == auth["confirmed_receipt"]
        )
    if check:
        return dict(changed=False, state="recovery_planned")
    if not exists:
        fence.mkdir(mode=0o700)
        job.changed = True
        sync(root)
    work = fence / "recovery"
    work.mkdir(mode=0o700)
    job.changed = True
    sync(fence)
    raw, stage = work / "raw", work / "stage"
    raw.mkdir(mode=0o700)
    stage.mkdir(mode=0o700)
    sync(work)
    for name, meta in current.items():
        duplicate(root / name, raw / name, meta["sha256"])
    require(inventory(root) == current)
    evidence = {**auth, "approval": approval, "files": current}
    write(work / "custody.json", evidence)
    # Only the disposable copy may undergo automatic SQLite recovery.
    for name, meta in current.items():
        if name != DB + "-shm":
            duplicate(raw / name, stage / name, meta["sha256"])
    candidate = stage / DB
    if DB + "-journal" in current:
        journal = file_bytes(stage / (DB + "-journal"), LIMIT)
        # Single database only. Never let SQLite chase a super-journal path.
        require(not journal.endswith(bytes.fromhex("d9d505f920a163d7")))

    inspect_image(candidate, number, expected, chain, attempt, pin, True)
    inspect_image(candidate, number, expected, chain, attempt, pin)
    require(inventory(root) == current and contract(root, pin, attempt) == chain)
    require(digest(file_bytes(candidate, LIMIT)) == expected)
    for name, meta in current.items():
        require(digest(file_bytes(raw / name, LIMIT)) == meta["sha256"])
    state = "clone_verified"
    output = expected
    if restore:
        replacement = work / "replacement.sqlite"
        duplicate(backup, replacement, checksum)
        inspect_image(replacement, chain.source, checksum, chain, attempt, pin)
        write(work / "replace_pending.json", {**evidence, "replacement": checksum})
        require(
            inventory(root) == current and digest(file_bytes(replacement, LIMIT)) == checksum
        )
        require(verified_restore(root, chain, pin, attempt, expected) == (backup, checksum))
        os.replace(replacement, root / DB)
        sync(root)
        sync(work)
        inspect_image(root / DB, chain.source, checksum, chain, attempt, pin)
        state = "restored_fenced"
        output = checksum
    write(work / "result.json", {**evidence, "state": state, "output_sha256": output})
    acknowledge(work, "ack")
    return dict(changed=True, state=state, output_sha256=output)


def main() -> None:
    from ansible.module_utils.basic import AnsibleModule  # type: ignore[import-untyped]

    module = AnsibleModule(
        argument_spec=dict(
            recovery_sha256=dict(type="str"),
            store=dict(type="str", required=True),
            manifest_sha256=dict(type="str", required=True),
            attempt=dict(type="str", required=True),
            operation=dict(
                type="str",
                choices=["plan", "backup", "migrate", "recover_clone", "restore_backup"],
                default="plan",
            ),
        ),
        supports_check_mode=True,
    )
    job = Preparation()
    try:
        result = job.run(**module.params, check=module.check_mode)
    except (
        KeyError,
        OSError,
        ValueError,
        TypeError,
        sqlite3.Error,
        RecursionError,
        OverflowError,
    ):
        module.fail_json(
            changed=job.changed,
            state="incomplete" if job.changed else "blocked",
            msg="SQLite preparation refused. Inspect protected state before retry.",
        )
        return
    module.exit_json(**result)


if __name__ == "__main__":
    main()
