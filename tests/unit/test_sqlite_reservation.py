"""Persistent SQLite reservation and byte-exact copy/promote on synthetic stores."""

import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from bootstrap.sqlite_reservation import ReservationError, SQLiteReservation, sha256_file


class ReservationTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.store = self.root / "store"
        self.store.mkdir(mode=0o700)
        self.custody = self.root / "custody"
        self.custody.mkdir(mode=0o700)
        self.proc = self.root / "proc"
        self.proc.mkdir(mode=0o700)
        self.db = self.store / "store.sqlite"
        self.create(self.db, 1)

    def create(self, path: Path, value: int) -> None:
        with closing(sqlite3.connect(path)) as db:
            db.execute("CREATE TABLE example(value INTEGER)")
            db.execute("INSERT INTO example VALUES(?)", (value,))
            db.commit()
        path.chmod(0o600)

    def compete(self) -> subprocess.CompletedProcess[bytes]:
        return subprocess.run(
            [
                sys.executable,
                "-c",
                "import sqlite3,sys; db=sqlite3.connect(sys.argv[1],timeout=0); "
                "db.execute('INSERT INTO example VALUES(9)'); db.commit()",
                str(self.db),
            ],
            capture_output=True,
            timeout=10,
        )

    def test_exclusive_lock_survives_snapshot_and_promotion(self) -> None:
        old = sha256_file(self.db)
        candidate = self.store / "candidate.sqlite"
        self.create(candidate, 4)
        new = sha256_file(candidate)
        with SQLiteReservation(self.db, os.getuid()) as reservation:
            self.assertNotEqual(self.compete().returncode, 0)
            backup = self.custody / "before.sqlite"
            self.assertEqual(reservation.snapshot(backup), old)
            self.assertEqual(sha256_file(backup), old)
            # A second writer still cannot commit after the snapshot and
            # while the caller would be preparing the candidate.
            self.assertNotEqual(self.compete().returncode, 0)
            reservation.promote(candidate, new, proc=self.proc)
        self.assertEqual(sha256_file(self.db), new)
        self.assertEqual(sha256_file(backup), old)
        self.assertEqual(self.compete().returncode, 0)
        with closing(sqlite3.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT value FROM example").fetchall(), [(4,), (9,)])

    def test_foreign_handle_blocks_promotion(self) -> None:
        candidate = self.store / "candidate.sqlite"
        self.create(candidate, 4)
        digest = sha256_file(candidate)
        original = sha256_file(self.db)
        holder = self.proc / "12345" / "fd"
        holder.mkdir(parents=True)
        (holder / "6").symlink_to(self.db)
        with SQLiteReservation(self.db, os.getuid()) as reservation:
            with self.assertRaisesRegex(ReservationError, "foreign_store_handle"):
                reservation.promote(candidate, digest, proc=self.proc)
            self.assertFalse(reservation.replaced)
        self.assertEqual(sha256_file(self.db), original)
        self.assertTrue(candidate.exists())

    def test_reservation_refuses_an_existing_transaction(self) -> None:
        with closing(sqlite3.connect(self.db)) as writer:
            writer.execute("BEGIN IMMEDIATE")
            with self.assertRaisesRegex(ReservationError, "writer_reservation_unavailable"):
                with SQLiteReservation(self.db, os.getuid()):
                    self.fail("unavailable writer lock accepted")

    def test_raw_overwrite_detected_without_allowing_promotion(self) -> None:
        # A trusted root-side process could ignore SQLite entirely. Preserve
        # the old evidence, and refuse rather than silently use a stale clone.
        candidate = self.store / "candidate.sqlite"
        self.create(candidate, 4)
        digest = sha256_file(candidate)
        with SQLiteReservation(self.db, os.getuid()) as reservation:
            backup = self.custody / "before.sqlite"
            before = reservation.snapshot(backup)
            # Separate process avoids closing a descriptor in the holder.
            subprocess.run(
                [
                    sys.executable,
                    "-c",
                    "import os,sys; f=os.open(sys.argv[1],os.O_WRONLY); "
                    "os.pwrite(f,b'X',200); os.close(f)",
                    str(self.db),
                ],
                check=True,
            )
            with self.assertRaisesRegex(ReservationError, "store_drift"):
                reservation.promote(candidate, digest, proc=self.proc)
        self.assertEqual(sha256_file(backup), before)
        self.assertTrue(candidate.exists())

    def test_existing_custody_refused(self) -> None:
        backup = self.custody / "before.sqlite"
        backup.write_bytes(b"prior custody")
        with SQLiteReservation(self.db, os.getuid()) as reservation:
            with self.assertRaises(FileExistsError):
                reservation.snapshot(backup)
        self.assertEqual(backup.read_bytes(), b"prior custody")
