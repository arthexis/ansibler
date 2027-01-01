"""Exercise the production activation boundary on isolated local fixtures."""

import tempfile
import unittest
from pathlib import Path

from bootstrap.activation import Activation, ActivationError, activate


class ActivationTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.revision = "a" * 40
        self.older = self.root / "releases" / ("b" * 40) / "source"
        self.newer = self.root / "releases" / self.revision / "source"
        self.evidence = self.root / "evidence"
        for path in (self.older, self.newer, self.evidence):
            path.mkdir(parents=True)
        self.evidence.chmod(0o700)
        (self.root / "current").symlink_to(self.older)
        self.attempt = Activation(self.root, self.evidence, self.revision, self.newer)
        self.events: list[str] = []

    def stop(self) -> None:
        self.events.append("stop")

    def observe(self) -> None:
        self.events.append("observe")
        self.attempt.check()

    def prepare(self, attempt: Activation) -> None:
        self.events.append("prepare")
        backup = self.evidence / "before.sqlite3"
        backup.write_bytes(b"test custody")
        backup.chmod(0o600)
        attempt.record_backup(backup)

    def verify(self) -> None:
        self.events.append("verify")

    def start(self) -> None:
        self.events.append("start")
        self.assertFalse(self.attempt.gate.exists())

    def restore(self) -> None:
        self.events.append("restore")
        self.attempt.check()

    def restart(self) -> None:
        self.events.append("restart")
        self.assertFalse(self.attempt.gate.exists())

    def execute(self, failure: str = "") -> None:
        def prepare(attempt: Activation) -> None:
            self.prepare(attempt)
            if failure == "prepare":
                raise ValueError("failed preparation")

        def promote() -> None:
            self.events.append("promote")
            if failure == "promote":
                raise ValueError("failed promotion")

        def start() -> None:
            self.start()
            if failure == "start":
                raise ValueError("failed health")

        activate(
            self.attempt,
            stop=self.stop,
            observe_stopped=self.observe,
            prepare=prepare,
            promote=promote,
            verify_candidate=self.verify,
            start_and_verify=start,
            restore_before_reopen=self.restore,
            restart_previous=self.restart,
        )

    def test_success(self) -> None:
        self.execute()
        self.assertEqual(
            self.events,
            ["stop", "observe", "prepare", "observe", "promote", "observe", "verify", "start"],
        )
        self.assertEqual(self.attempt.pointer.resolve(), self.newer)
        self.assertTrue((self.evidence / "activated.json").is_file())
        self.assertFalse(self.attempt.pending.exists())

    def test_pre_reopen_failure_rolls_back_under_fence(self) -> None:
        with self.assertRaisesRegex(ValueError, "failed promotion"):
            self.execute("promote")
        self.assertEqual(
            self.events,
            [
                "stop",
                "observe",
                "prepare",
                "observe",
                "promote",
                "stop",
                "observe",
                "restore",
                "restart",
            ],
        )
        self.assertEqual(self.attempt.pointer.resolve(), self.older)
        self.assertTrue((self.evidence / "rolled-back.json").is_file())
        self.assertFalse(self.attempt.pending.exists())

    def test_preparation_failure_does_not_restore_unmodified_store(self) -> None:
        with self.assertRaisesRegex(ValueError, "failed preparation"):
            self.execute("prepare")
        self.assertNotIn("restore", self.events)
        self.assertEqual(self.attempt.pointer.resolve(), self.older)

    def test_post_reopen_failure_never_restores(self) -> None:
        with self.assertRaisesRegex(ValueError, "failed health"):
            self.execute("start")
        self.assertNotIn("restore", self.events)
        self.assertNotIn("restart", self.events)
        self.assertEqual(self.attempt.pointer.resolve(), self.newer)
        self.assertTrue(self.attempt.gate.exists())
        self.assertTrue(self.attempt.pending.exists())
        with self.assertRaisesRegex(ActivationError, "activation_pending"):
            Activation(self.root, self.evidence, self.revision, self.newer).begin()

    def test_gate_replacement_is_refused(self) -> None:
        self.attempt.begin()
        self.attempt.gate.write_text("different revision")
        with self.assertRaisesRegex(ActivationError, "activation_gate"):
            self.attempt.reopen()
        self.assertTrue(self.attempt.pending.exists())
        self.assertTrue(self.attempt.gate.exists())

    def test_receipt_never_overwrites_custody(self) -> None:
        receipt = self.evidence / "activated.json"
        receipt.write_text("prior evidence")
        with self.assertRaises(FileExistsError):
            self.execute()
        self.assertEqual(receipt.read_text(), "prior evidence")
        self.assertTrue(self.attempt.pending.exists())
        self.assertTrue(self.attempt.gate.exists())
        self.assertNotIn("restore", self.events)

    def test_unfinished_attempt_refuses_replay(self) -> None:
        self.attempt.begin()
        with self.assertRaisesRegex(ActivationError, "activation_pending"):
            Activation(self.root, self.evidence, self.revision, self.newer).begin()
        self.assertTrue(self.attempt.gate.exists())

    def test_continuous_sqlite_custody_with_activation(self) -> None:
        import os
        import sqlite3
        from contextlib import closing

        from bootstrap.sqlite_reservation import SQLiteReservation, sha256_file

        store = self.root / "store"
        store.mkdir(mode=0o700)
        database = store / "db.sqlite3"
        candidate = store / "candidate.sqlite3"
        before = self.evidence / "before.sqlite3"
        with closing(sqlite3.connect(database)) as conn:
            conn.execute("CREATE TABLE example(value INTEGER)")
            conn.execute("INSERT INTO example VALUES(1)")
            conn.commit()
        database.chmod(0o600)
        original = sha256_file(database)
        reservation = SQLiteReservation(database, os.getuid())
        proc = self.root / "proc"
        proc.mkdir()

        def prepare(attempt: Activation) -> None:
            reservation.__enter__()
            reservation.snapshot(before)
            attempt.record_backup(before)
            # Candidate is never the live inode.
            import shutil

            shutil.copyfile(before, candidate)
            candidate.chmod(0o600)
            with closing(sqlite3.connect(candidate)) as conn:
                conn.execute("UPDATE example SET value=4")
                conn.commit()

        def promote() -> None:
            reservation.promote(candidate, sha256_file(candidate), proc=proc)
            reservation.__exit__(None, None, None)

        def verify() -> None:
            with closing(sqlite3.connect(database)) as conn:
                self.assertEqual(conn.execute("SELECT value FROM example").fetchone(), (4,))

        try:
            activate(
                self.attempt,
                stop=self.stop,
                observe_stopped=self.observe,
                prepare=prepare,
                promote=promote,
                verify_candidate=verify,
                start_and_verify=self.start,
                restore_before_reopen=self.restore,
                restart_previous=self.restart,
            )
        finally:
            reservation.__exit__(None, None, None)
        self.assertEqual(sha256_file(before), original)
        self.assertTrue((self.evidence / "activated.json").exists())

    def test_writer_reappears_after_preparation_blocks_promotion(self) -> None:
        observations = 0

        def observe() -> None:
            nonlocal observations
            observations += 1
            self.attempt.check()
            if observations >= 2:
                raise ActivationError("writer still active")

        with self.assertRaisesRegex(ActivationError, "writer still active"):
            activate(
                self.attempt,
                stop=self.stop,
                observe_stopped=observe,
                prepare=self.prepare,
                promote=lambda: self.fail("unsafe promotion"),
                verify_candidate=self.verify,
                start_and_verify=self.start,
                restore_before_reopen=self.restore,
                restart_previous=self.restart,
            )
        self.assertTrue(self.attempt.gate.exists())
        self.assertTrue(self.attempt.pending.exists())
        self.assertEqual(self.attempt.pointer.resolve(), self.older)
        self.assertNotIn("restore", self.events)

    def test_controller_selection_is_retained_in_existing_receipt(self) -> None:
        import json

        self.attempt = Activation(
            self.root,
            self.evidence,
            self.revision,
            self.newer,
            controller=("installed", "2.16.3"),
        )
        self.execute()
        initial = json.loads((self.evidence / "activated.json").read_text().splitlines()[0])
        self.assertEqual(initial["controller"], {"source": "installed", "core": "2.16.3"})
        with self.assertRaisesRegex(ActivationError, "activation_controller"):
            Activation(
                self.root,
                self.evidence,
                self.revision,
                self.newer,
                controller=("unknown", "2.16.3"),
            )
