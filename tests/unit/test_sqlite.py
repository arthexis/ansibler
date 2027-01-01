"""Private disposable stores. No system services or production inventory."""

import errno
import fcntl
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Mapping
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from collection.plugins.modules.sqlite_migrate import Preparation

ATTEMPT = "a" * 32
MODULE = "ansibler.lifecycle.sqlite_migrate"


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha_path(path: Path) -> str:
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


class BackupTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.store = self.root / "private"
        self.store.mkdir(mode=0o700)
        self.db = self.store / "store.sqlite"
        self.dest = self.store / "backups"
        self.dest.mkdir(mode=0o700)
        self.guard = self.store / "cut"
        self.sql = self.store / "next.sql"
        self.sql.write_text("CREATE TABLE future(x INTEGER);")
        self.manifest = self.store / "migration.json"
        self.manifest.write_text(
            json.dumps(
                dict(
                    schema="sqlite-v1",
                    attempt=ATTEMPT,
                    database=self.db.name,
                    destination="backups",
                    protocol="directory-flock-v1",
                    writers=["demo.service", "demo.timer"],
                    source=1,
                    target=2,
                    migrations=[
                        dict(id="next", sha256=sha(self.sql.read_bytes()), source=1, target=2)
                    ],
                )
            )
        )
        self.pin = sha(self.manifest.read_bytes())
        with closing(sqlite3.connect(self.db)) as db:
            db.executescript(
                "PRAGMA user_version=1; CREATE TABLE p(id INTEGER PRIMARY KEY); CREATE TABLE c(ref INTEGER REFERENCES p); INSERT INTO p VALUES (42);"
            )
        (self.dest / "custom").write_text("keep")
        self.before = self.snapshot()

    def snapshot(self) -> dict[str, tuple[bytes, int, int]]:
        return {
            p.name: (p.read_bytes(), p.stat().st_ino, p.stat().st_mtime_ns)
            for p in self.store.rglob("*")
            if p.is_file()
        }

    def backup(self) -> dict[str, object]:
        return Preparation().run(str(self.store), self.pin, ATTEMPT, "backup", False)

    def blocked(self) -> None:
        with self.assertRaises((ValueError, OSError, sqlite3.Error)):
            self.backup()
        self.assertFalse(self.guard.exists())

    def test_exact_directories(self) -> None:
        for path in (self.store, self.dest):
            for mode in (0o500, 0o750, 0o1700):
                with self.subTest(path=path.name, mode=mode):
                    path.chmod(mode)
                    try:
                        self.blocked()
                        with self.assertRaises(ValueError):
                            Preparation().run(
                                str(self.store), self.pin, ATTEMPT, "backup", True
                            )
                    finally:
                        path.chmod(0o700)
        self.assertEqual(self.snapshot(), self.before)

    def test_valid_but_different_copy(self) -> None:
        from collection.plugins.modules.sqlite_migrate import sync

        def alter(path: Path) -> None:
            if path.name == "backup.sqlite":
                data = path.read_bytes()
                # Single rowid in the leaf of table p. Change only 42 to 43.
                pos = data.index(bytes([2, 42, 2, 0]), 100) + 1
                path.write_bytes(data[:pos] + bytes([43]) + data[pos + 1 :])
            sync(path)

        with (
            patch("collection.plugins.modules.sqlite_migrate.sync", side_effect=alter),
            self.assertRaises(ValueError),
        ):
            self.backup()
        with closing(sqlite3.connect(self.dest / ATTEMPT / "backup.sqlite")) as db:
            self.assertEqual(db.execute("SELECT * FROM p").fetchall(), [(43,)])
            self.assertEqual(db.execute("PRAGMA integrity_check").fetchall(), [("ok",)])
            self.assertEqual(db.execute("PRAGMA foreign_key_check").fetchall(), [])
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
        self.assertEqual(self.snapshot()[self.db.name], self.before[self.db.name])
        self.assertTrue(self.guard.is_dir())
        self.assertFalse((self.guard / "receipt.json").exists())
        self.assertFalse((self.guard / "acknowledged").exists())

    def test_each_sync_failure(self) -> None:
        for index in range(8):
            with self.subTest(index=index):
                case = BackupTests()
                case.setUp()
                try:
                    with (
                        patch("os.fsync", side_effect=[None] * index + [OSError()]),
                        self.assertRaises(OSError),
                    ):
                        case.backup()
                    self.assertTrue(case.guard.is_dir())
                    self.assertFalse((case.guard / "acknowledged").exists())
                    self.assertEqual(case.snapshot()[case.db.name], case.before[case.db.name])
                finally:
                    case.doCleanups()

    def test_writer(self) -> None:
        fd = os.open(self.store, os.O_DIRECTORY | os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_SH)
            self.blocked()
        finally:
            os.close(fd)
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            self.blocked()
        self.assertEqual(self.before, self.snapshot())

    def test_wal_journal(self) -> None:
        journal = self.store / "store.sqlite-journal"
        journal.write_bytes(b"custody")
        self.blocked()
        self.assertEqual(journal.read_bytes(), b"custody")
        journal.unlink()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("PRAGMA journal_mode=WAL")
            db.execute("INSERT INTO p VALUES (43)")
            db.commit()
            self.blocked()
        self.blocked()

    def test_invalid_fk(self) -> None:
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO c VALUES (99)")
            db.commit()
        self.blocked()

    def test_contract(self) -> None:
        original = json.loads(self.manifest.read_bytes())
        change: Mapping[str, object]
        for change in (
            {"source": True},
            {"target": 3},
            {"writers": []},
            {"attempt": "b" * 32},
            {"destination": "../other"},
            {"migrations": original["migrations"] * 2},
            {"extra": 1},
        ):
            self.manifest.write_text(json.dumps({**original, **change}))
            self.pin = sha(self.manifest.read_bytes())
            self.blocked()
        self.manifest.write_text(json.dumps(original))
        self.pin = sha(self.manifest.read_bytes())
        self.sql.write_text("private-sentinel")
        self.blocked()

    def test_paths(self) -> None:
        external = self.root / "outside"
        self.db.rename(external)
        self.db.symlink_to(external)
        self.blocked()
        self.db.unlink()
        self.db.hardlink_to(external)
        self.blocked()
        self.db.unlink()
        external.rename(self.db)
        (self.dest / ATTEMPT).mkdir()
        self.blocked()

    def test_backup_ack_eio(self) -> None:
        self.ack_failure("backup", "acknowledged", 1)

    def test_migration_ack_eio(self) -> None:
        self.ack_failure("migrate", "migration_ack", 3)

    def test_backup_ack_eio_blocks_ddl(self) -> None:
        self.ack_failure("migrate", "acknowledged", 1)

    def ack_failure(self, operation: str, marker: str, version: int) -> None:
        from collection.plugins.modules import sqlite_migrate

        if operation == "migrate":
            self.upgrade()
        real_sync = os.fsync

        def inject(fd: int) -> None:
            if (self.guard / marker).is_dir() and os.path.samestat(
                os.fstat(fd), self.guard.stat()
            ):
                raise OSError(errno.EIO, "private-sentinel")
            real_sync(fd)

        with (
            patch("ansible.module_utils.basic.AnsibleModule") as constructor,
            patch("os.fsync", side_effect=inject),
        ):
            module = constructor.return_value
            module.params = dict(
                store=str(self.store),
                manifest_sha256=self.pin,
                attempt=ATTEMPT,
                operation=operation,
            )
            module.check_mode = False
            sqlite_migrate.main()
            module.exit_json.assert_not_called()
            module.fail_json.assert_called_once()
            failure = module.fail_json.call_args.kwargs
            self.assertEqual(failure["state"], "incomplete")
            self.assertTrue(failure["changed"])
            self.assertNotIn("private-sentinel", str(failure))
        self.assertTrue((self.guard / marker).is_dir())
        self.assertEqual((self.guard / "intent.json").exists(), version == 3)
        self.assertEqual((self.guard / "migration.json").exists(), version == 3)
        with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as db:
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (version,))
        before = self.snapshot()
        with self.assertRaises(ValueError):
            Preparation().run(str(self.store), self.pin, ATTEMPT, operation, False)
        self.assertEqual(before, self.snapshot())

    def test_sync_interruption(self) -> None:
        job = Preparation()
        with patch("os.fsync", side_effect=OSError), self.assertRaises(OSError):
            job.run(str(self.store), self.pin, ATTEMPT, "backup", False)
        self.assertTrue(job.changed and self.guard.is_dir())
        self.assertFalse((self.guard / "receipt.json").exists())
        with self.assertRaises(ValueError):
            self.backup()

    def test_external_reservation(self) -> None:
        from collection.plugins.modules.sqlite_migrate import write

        def probe(path: Path, data: dict[str, object]) -> None:
            result = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    """
import sqlite3, sys
db=sqlite3.connect(sys.argv[1],timeout=0)
try:
    db.execute("BEGIN IMMEDIATE")
except sqlite3.OperationalError as exc:
    if exc.sqlite_errorcode == sqlite3.SQLITE_BUSY:
        sys.exit(0)
sys.exit(1)
""",
                    str(self.db),
                ],
                timeout=10,
            )
            self.assertEqual(result.returncode, 0)
            write(path, data)

        with patch(
            "collection.plugins.modules.sqlite_migrate.write", side_effect=probe
        ) as calls:
            self.assertEqual(self.backup()["state"], "backup_verified")
            self.assertEqual(calls.call_count, 2)

    def test_documentation_matches_argument_spec(self) -> None:
        from collection.plugins.modules import sqlite_migrate

        # Capture the reviewed local source's runtime spec only in this test.
        # The scanner never imports a collection or a consumer module.
        with patch("ansible.module_utils.basic.AnsibleModule") as constructor:
            constructor.side_effect = SystemExit
            with self.assertRaises(SystemExit):
                sqlite_migrate.main()
        actual = constructor.call_args.kwargs
        self.assertTrue(actual["supports_check_mode"])
        from ansibler.lifecycle_catalog import _literal

        docs = _literal(Path(sqlite_migrate.__file__).read_bytes())
        self.assertEqual(
            actual["argument_spec"],
            {
                key: {k: v for k, v in option.items() if k != "description"}
                for key, option in docs["options"].items()
            },
        )

    def upgrade(self, sql: str = "CREATE TABLE second(k TEXT PRIMARY KEY, v INTEGER);") -> None:
        manifest = json.loads(self.manifest.read_bytes())
        manifest.update(
            schema="sqlite-v2",
            revision="e" * 64,
            source_sha256=sha_path(self.db),
            target=3,
        )
        (self.store / "later.sql").write_text(sql)
        manifest["migrations"].append(
            dict(id="later", source=2, target=3, sha256=sha(sql.encode()))
        )
        self.manifest.write_text(json.dumps(manifest))
        self.pin = sha(self.manifest.read_bytes())

    def migrate(self) -> None:
        Preparation().run(str(self.store), self.pin, ATTEMPT, "migrate", False)

    def test_streaming_migrate_and_restore_over_previous_limit(self) -> None:
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE payload(data BLOB)")
            db.executemany("INSERT INTO payload VALUES(zeroblob(1048576))", [()] * 80)
            db.commit()
        self.assertGreater(self.db.stat().st_size, 80 * 1024 * 1024)
        self.upgrade()
        original = sha_path(self.db)
        self.migrate()
        receipt = json.loads((self.guard / "migration.json").read_bytes())
        self.assertEqual(receipt["source_sha256"], original)
        self.assertEqual(receipt["final_sha256"], sha_path(self.db))
        backup = self.dest / ATTEMPT / "backup.sqlite"
        self.assertEqual(receipt["backup_sha256"], sha_path(backup))
        approval = self.ticket(sha_path(self.db), True)
        self.assertEqual(self.recover(approval, True), "restored_fenced")
        self.assertEqual(sha_path(self.db), receipt["backup_sha256"])
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM payload").fetchone(), (80,))
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))

    def test_insufficient_capacity_refuses_without_reservation(self) -> None:
        before = self.snapshot()
        with (
            patch(
                "collection.plugins.modules.sqlite_migrate.shutil.disk_usage",
                return_value=SimpleNamespace(free=0),
            ),
            self.assertRaises(ValueError),
        ):
            self.backup()
        self.assertFalse(self.guard.exists())
        self.assertEqual(self.snapshot(), before)

    def test_migration_admission(self) -> None:
        with self.assertRaises(ValueError):
            self.migrate()
        self.upgrade("CREATE TABLE test(v TEXT); COMMIT;")
        with self.assertRaises(ValueError):
            self.migrate()
        self.upgrade()
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO p VALUES(77)")
            db.commit()
        with self.assertRaises(ValueError):
            self.migrate()
        self.assertFalse(self.guard.exists())

    def test_atomic_failure(self) -> None:
        self.upgrade("CREATE TABLE invalid(k TEXT, k INTEGER);")
        with self.assertRaises(sqlite3.Error):
            self.migrate()
        self.assertEqual(self.db.read_bytes(), self.before[self.db.name][0])
        self.assertTrue((self.guard / "intent.json").exists())
        self.assertFalse((self.guard / "migration_ack").exists())
        with self.assertRaises(ValueError):
            self.migrate()

    def test_corrupt_backup_before_commit(self) -> None:
        from collection.plugins.modules.sqlite_migrate import write

        self.upgrade()

        def damage(path: Path, data: dict[str, object]) -> None:
            write(path, data)
            if path.name == "commit_pending.json":
                (self.dest / ATTEMPT / "backup.sqlite").write_bytes(b"corrupt")

        with (
            patch("collection.plugins.modules.sqlite_migrate.write", side_effect=damage),
            self.assertRaises(ValueError),
        ):
            self.migrate()
        self.assertEqual(self.db.read_bytes(), self.before[self.db.name][0])
        self.assertFalse((self.guard / "migration_ack").exists())

    def test_kill_before_commit(self) -> None:
        self.interrupt(False)

    def test_kill_after_commit(self) -> None:
        self.interrupt(True)

    def interrupt(self, committed: bool) -> None:
        self.upgrade()
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                """
import os,sys,signal
from collection.plugins.modules import sqlite_migrate as m
write=m.write
def interrupt(path,data):
    if path.name=="migration.json" and sys.argv[3]=="True":
        os.kill(os.getpid(),signal.SIGKILL)
    write(path,data)
    if path.name=="commit_pending.json" and sys.argv[3]=="False":
        os.kill(os.getpid(),signal.SIGKILL)
m.write=interrupt
m.Preparation().run(sys.argv[1],sys.argv[2],"a"*32,"migrate",False)
""",
                str(self.store),
                self.pin,
                str(committed),
            ],
            timeout=15,
        )
        self.assertEqual(child.returncode, -9)
        self.assertTrue((self.guard / "commit_pending.json").exists())
        self.assertFalse((self.guard / "migration_ack").exists())
        if committed:
            with closing(sqlite3.connect(self.db.as_uri() + "?mode=ro", uri=True)) as db:
                self.assertEqual(
                    db.execute("SELECT count(*) FROM ansibler_history").fetchone(), (2,)
                )
        else:
            self.assertTrue((self.store / "store.sqlite-journal").exists())
        before = self.snapshot()
        with self.assertRaises(ValueError):
            self.migrate()
        self.assertEqual(before, self.snapshot())

    def ticket(
        self, expected: str, restore: bool = False, phase: str = "pre_activation"
    ) -> str:
        data = dict(
            operation="restore_backup" if restore else "recover_clone",
            manifest_sha256=self.pin,
            attempt=ATTEMPT,
            revision="e" * 64,
            device=self.db.stat().st_dev,
            inode=self.db.stat().st_ino,
            expected_sha256=expected,
            version=3 if restore else 1,
            phase=phase,
            writes="none",
            effects="none",
            confirmed_receipt=sha((self.guard / "migration.json").read_bytes())
            if restore
            else None,
        )
        path = self.store / "recovery.json"
        path.write_text(json.dumps(data))
        return sha(path.read_bytes())

    def recover(self, approval: str, restore: bool = False) -> str:
        return str(
            Preparation().run(
                str(self.store),
                self.pin,
                ATTEMPT,
                "restore_backup" if restore else "recover_clone",
                False,
                approval,
            )["state"]
        )

    def test_wal_clone(self) -> None:
        self.crash(True)

    def test_hot_clone(self) -> None:
        self.crash(False)

    def crash(self, wal: bool) -> None:
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("CREATE TABLE pads(v BLOB)")
            db.executemany("INSERT INTO pads VALUES (zeroblob(4000))", [()] * 80)
            db.commit()
        self.upgrade()
        expected = sha(self.db.read_bytes())
        proc = subprocess.run(
            [
                sys.executable,
                "-c",
                """
import sqlite3,sys,hashlib,signal,os
db=sqlite3.connect(sys.argv[1])
if sys.argv[2]=="True":
    db.execute("PRAGMA journal_mode=WAL")
    db.execute("INSERT INTO p VALUES(99)")
    db.commit()
    print(hashlib.sha256(db.serialize()).hexdigest(),flush=True)
db.execute("PRAGMA cache_size=3")
db.execute("UPDATE pads SET v=randomblob(4000)")
os.kill(os.getpid(),signal.SIGKILL)
""",
                str(self.db),
                str(wal),
            ],
            capture_output=True,
            text=True,
            timeout=15,
        )
        self.assertEqual(proc.returncode, -9)
        if wal:
            expected = proc.stdout.strip()
            self.assertTrue((self.store / "store.sqlite-wal").exists())
        else:
            self.assertNotEqual(expected, sha(self.db.read_bytes()))
            self.assertEqual(
                (self.store / "store.sqlite-journal").read_bytes()[:8],
                bytes.fromhex("d9d505f920a163d7"),
            )
        raw = {p.name: p.read_bytes() for p in self.store.glob("store.sqlite*")}
        approval = self.ticket(expected)
        self.assertEqual(self.recover(approval), "clone_verified")
        for name, data in raw.items():
            self.assertEqual(data, (self.store / name).read_bytes())
            self.assertEqual(data, (self.guard / "recovery/raw" / name).read_bytes())
        self.assertEqual(
            sha((self.guard / "recovery/stage/store.sqlite").read_bytes()), expected
        )
        with self.assertRaises(ValueError):
            self.recover(approval)

    def test_no_restore_after_write(self) -> None:
        self.upgrade()
        self.migrate()
        before = sha(self.db.read_bytes())
        with self.assertRaises(ValueError):
            self.recover(self.ticket(before, True, "activated"), True)
        with closing(sqlite3.connect(self.db)) as db:
            db.execute("INSERT INTO p VALUES(88)")
            db.commit()
        after = sha(self.db.read_bytes())
        for target in (before, after):
            with self.assertRaises(ValueError):
                self.recover(self.ticket(target, True), True)
        self.assertEqual(sha(self.db.read_bytes()), after)

    def test_custody_write_error(self) -> None:
        self.upgrade()
        self.migrate()
        before = self.db.read_bytes()
        token = self.ticket(sha(before), True)
        with (
            patch("os.fsync", side_effect=[None, None, OSError(errno.EIO, "sync")]),
            self.assertRaises(OSError),
        ):
            self.recover(token, True)
        self.assertEqual(self.db.read_bytes(), before)
        self.assertFalse((self.guard / "recovery/custody.json").exists())
        with self.assertRaises(ValueError):
            self.recover(token, True)

    def test_kill_at_replacement(self) -> None:
        self.upgrade()
        self.migrate()
        before = self.db.read_bytes()
        token = self.ticket(sha(before), True)
        child = subprocess.run(
            [
                sys.executable,
                "-c",
                """
import os,sys,signal
from collection.plugins.modules import sqlite_migrate as m
replace=os.replace
def stop(a,b):
    replace(a,b)
    os.kill(os.getpid(),signal.SIGKILL)
m.os.replace=stop
m.Preparation().run(sys.argv[1],sys.argv[2],"a"*32,"restore_backup",False,sys.argv[3])
""",
                str(self.store),
                self.pin,
                token,
            ],
            timeout=15,
        )
        self.assertEqual(child.returncode, -9)
        work = self.guard / "recovery"
        self.assertEqual((work / "raw/store.sqlite").read_bytes(), before)
        self.assertTrue((work / "replace_pending.json").is_file())
        self.assertFalse((work / "result.json").exists())
        self.assertEqual(
            self.db.read_bytes(), (self.dest / ATTEMPT / "backup.sqlite").read_bytes()
        )
        with self.assertRaises(ValueError):
            self.recover(token, True)

    def test_mismatched_image(self) -> None:
        self.upgrade()
        with self.assertRaises(ValueError):
            self.recover(self.ticket("0" * 64))
        self.assertTrue((self.guard / "recovery/custody.json").is_file())
        self.assertFalse((self.guard / "recovery/result.json").exists())

    def test_first_restore_after_old_atime(self) -> None:
        self.upgrade()
        self.migrate()
        original = self.db.read_bytes()
        approval = self.ticket(sha(original), True)
        os.utime(self.db, ns=(1_000_000_000, self.db.stat().st_mtime_ns))
        before = self.db.stat()
        self.assertEqual(self.recover(approval, True), "restored_fenced")
        work = self.guard / "recovery"
        self.assertEqual((work / "raw/store.sqlite").read_bytes(), original)
        info = json.loads((work / "custody.json").read_bytes())["files"]["store.sqlite"]
        self.assertNotIn("atime", info)
        self.assertEqual(
            info,
            dict(
                device=before.st_dev,
                inode=before.st_ino,
                uid=before.st_uid,
                gid=before.st_gid,
                mode=before.st_mode,
                nlink=before.st_nlink,
                size=len(original),
                mtime=before.st_mtime_ns,
                ctime=before.st_ctime_ns,
                sha256=sha(original),
            ),
        )

    def test_restore_ack_failure(self) -> None:
        self.upgrade()
        self.migrate()
        token = self.ticket(sha(self.db.read_bytes()), True)
        real = os.fsync

        def fault(fd: int) -> None:
            if (self.guard / "recovery/ack").exists():
                raise OSError(errno.EIO, "sync")
            real(fd)

        with patch("os.fsync", side_effect=fault), self.assertRaises(OSError):
            self.recover(token, True)
        self.assertTrue((self.guard / "recovery/ack").exists())
        with self.assertRaises(ValueError):
            self.recover(token, True)

    def test_installed_play(self) -> None:
        self.play(False)

    def test_installed_migration(self) -> None:
        self.upgrade()
        self.before = self.snapshot()
        self.play(True)

    def play(self, migrate: bool) -> None:
        env = {
            **os.environ,
            "ANSIBLE_COLLECTIONS_PATH": str(self.root),
            "ANSIBLE_LOCAL_TEMP": str(self.root / "tmp"),
        }

        def run(*args: str, code: int = 0) -> str:
            result = subprocess.run(
                args, cwd=self.root, env=env, text=True, capture_output=True, timeout=60
            )
            log = result.stdout + result.stderr
            self.assertEqual(result.returncode, code, log)
            self.assertNotIn("private-sentinel", log)
            return log

        run("ansible-galaxy", "collection", "build", str(Path("collection").resolve()))
        run(
            "ansible-galaxy",
            "collection",
            "install",
            "./ansibler-lifecycle-0.8.2.tar.gz",
            "--offline",
            "-p",
            str(self.root),
        )
        import textwrap

        published = subprocess.run(
            ["ansible-doc", "-j", MODULE],
            env=env,
            cwd=self.root,
            text=True,
            capture_output=True,
            check=True,
            timeout=45,
        )
        example = json.loads(published.stdout)[MODULE]["examples"]
        self.assertTrue(example.strip())
        wrapper = self.root / "examples.yml"
        wrapper.write_text(
            "- hosts: localhost\n  gather_facts: false\n  tasks:\n"
            + textwrap.indent(example, "    ")
        )
        run("ansible-playbook", "-i", "localhost,", "--syntax-check", str(wrapper))
        play = self.root / "ansible/prepare.yml"
        play.parent.mkdir()
        play.write_text(f"""---
- name: Offline preparation
  hosts: localhost
  connection: local
  gather_facts: false
  tasks:
    - name: Validate or prepare
      {MODULE}:
        store: '{self.store}'
        manifest_sha256: '{self.pin}'
        attempt: '{ATTEMPT}'
        operation: backup
      register: result
    - name: Require exact state
      ansible.builtin.assert:
        that:
          - result.state == ('planned' if ansible_check_mode else 'backup_verified')
          - result.changed != ansible_check_mode
""")
        args = (
            "ansible-playbook",
            "-i",
            "localhost,",
            "-e",
            "ansible_python_interpreter=" + sys.executable,
            str(play),
        )
        if migrate:
            play.write_text(
                play.read_text()
                .replace("operation: backup", "operation: migrate")
                .replace("backup_verified", "migrated_fenced")
            )
            run(
                "ansibler",
                "check",
                str(play.parent),
                "--json",
                "--lifecycle-root",
                str(self.root),
            )
            run(*args, "--check")
            self.assertEqual(self.snapshot(), self.before)
            run(*args)
            self.assertTrue((self.guard / "migration_ack").is_dir())
            receipt = json.loads((self.guard / "migration.json").read_bytes())
            self.assertEqual(receipt["final_sha256"], sha(self.db.read_bytes()))
            self.assertEqual(receipt["revision"], "e" * 64)
            with closing(sqlite3.connect(self.db)) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (3,))
                self.assertEqual(
                    db.execute(
                        "SELECT id,target,manifest FROM ansibler_history ORDER BY target"
                    ).fetchall(),
                    [("next", 2, self.pin), ("later", 3, self.pin)],
                )
                self.assertEqual(db.execute("SELECT * FROM p").fetchall(), [(42,)])
            self.assertIn("blocked", run(*args, code=2))
            approval = self.ticket(receipt["final_sha256"], True)
            play.write_text(
                play.read_text()
                .replace(
                    "operation: migrate",
                    f"operation: restore_backup\n        recovery_sha256: '{approval}'",
                )
                .replace("migrated_fenced", "restored_fenced")
                .replace("'planned'", "'recovery_planned'")
            )
            run(
                "ansibler",
                "check",
                str(play.parent),
                "--json",
                "--lifecycle-root",
                str(self.root),
            )
            run(*args, "--check")
            self.assertFalse((self.guard / "recovery").exists())
            run(*args)
            self.assertEqual(sha(self.db.read_bytes()), receipt["backup_sha256"])
            self.assertEqual(
                sha((self.guard / "recovery/raw/store.sqlite").read_bytes()),
                receipt["final_sha256"],
            )
            self.assertIn("blocked", run(*args, code=2))
            return
        check = ("ansibler", "check", str(play.parent), "--json")
        approved = (*check, "--lifecycle-root", str(self.root))

        def rules(log: str) -> set[str]:
            return {d["rule"] for d in json.loads(log)["diagnostics"]}

        self.assertIn("MOD001", rules(run(*check)))
        self.assertNotIn("MOD001", rules(run(*approved)))
        valid = play.read_text()
        marker = self.root / "executed"
        for replacement, expected, status in (
            ("private-sentinel: private-sentinel", "MOD002", 1),
            ("operation: private-sentinel", "MOD005", 1),
            ("operation: [private-sentinel]", "MOD004", 1),
            ("operation: 17", "MOD007", 0),
            (f"""operation: "{{{{ lookup('pipe', 'touch {marker}') }}}}" """, "TASK002", 0),
        ):
            play.write_text(valid.replace("operation: backup", replacement))
            findings = rules(run(*approved, code=status))
            self.assertIn(expected, findings)
            self.assertNotIn("MOD001", findings)
        play.write_text(valid.replace(f"        attempt: '{ATTEMPT}'", ""))
        self.assertIn("MOD003", rules(run(*approved, code=1)))
        play.write_text(valid)
        package = self.root / "ansible_collections/ansibler/lifecycle"
        source = package / "plugins/modules/sqlite_migrate.py"
        manifest = package / "MANIFEST.json"
        for path, data in (
            (source, f"open({str(marker)!r},'w').close() # private-sentinel"),
            (manifest, manifest.read_text().replace("0.8.2", "0.5.1")),
        ):
            old = path.read_bytes()
            try:
                path.write_text(data)
                run(*approved, code=2)
            finally:
                path.write_bytes(old)
        alias = self.root / "alias"
        alias.symlink_to(self.root, target_is_directory=True)
        for invalid in (alias, self.root / "absent"):
            run(*check, "--lifecycle-root", str(invalid), code=2)
        extra = package / "plugins/action"
        extra.mkdir()
        try:
            run(*approved, code=2)
        finally:
            extra.rmdir()
        self.assertFalse(marker.exists())
        self.assertFalse(self.guard.exists())
        self.assertEqual(self.snapshot(), self.before)
        self.assertNotIn("MOD001", rules(run(*approved)))
        run(*args, "--check")
        self.assertEqual(self.snapshot(), self.before)
        self.assertFalse(self.guard.exists())
        self.sql.write_text("private-sentinel")
        self.assertIn("blocked", run(*args, code=2))
        self.sql.write_bytes(self.before["next.sql"][0])
        run(*args)
        self.assertEqual(self.snapshot()[self.db.name], self.before[self.db.name])
        self.assertEqual(self.snapshot()["custom"], self.before["custom"])
        copy = self.dest / ATTEMPT / "backup.sqlite"
        receipt = json.loads((self.guard / "receipt.json").read_bytes())
        self.assertEqual(receipt["source_sha256"], sha(self.db.read_bytes()))
        self.assertEqual(receipt["backup_sha256"], sha(copy.read_bytes()))
        self.assertEqual(receipt["manifest_sha256"], self.pin)
        self.assertEqual(receipt["attempt"], ATTEMPT)
        with closing(sqlite3.connect(copy)) as db:
            self.assertEqual(db.execute("SELECT * FROM p").fetchall(), [(42,)])
            self.assertEqual(db.execute("PRAGMA user_version").fetchone(), (1,))
        after = self.snapshot()
        self.assertIn("blocked", run(*args, code=2))
        self.assertEqual(after, self.snapshot())
