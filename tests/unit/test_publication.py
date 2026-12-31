"""Faults under a private disposable publication root."""

import os
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import Mock, patch

from collection.plugins.module_utils.lifecycle import Refused
from collection.plugins.module_utils.publication import Release, digest, measure, publish

OLD = digest(b"old")
NEW = digest(b"new")
REQUEST = Release(NEW, NEW, "a" * 64, "b" * 64)


class PublicationTests(unittest.TestCase):
    def setUp(self) -> None:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        state = Path(work.name)
        self.cut = Mock()
        self.cut.fence = state / "fence"
        self.cut.fence.mkdir()
        self.cut.plan.active = OLD
        self.cut.admission = "approved"
        self.reader = Mock()
        self.reader.confirm.return_value = True
        self.reader.compatible.return_value = True
        self.root = state / "packages"
        for path in (self.root, self.root / "baseline", self.root / "baseline/current"):
            path.mkdir(0o700)
        (self.root / "baseline/current/run.py").write_bytes(b"old")
        self.live = self.root / "live"
        self.live.symlink_to("baseline")

    def apply(self) -> str:
        return publish(self.cut, self.reader, REQUEST, b"new")

    def test_switch_once(self) -> None:
        proof = self.apply()
        receipt = self.cut.fence / "consumed/publication.json"
        self.assertEqual(proof, digest(receipt.read_bytes()))
        self.assertEqual(measure(self.root, "pair", OLD).active, NEW)
        with self.assertRaises(Refused):
            self.apply()
        (self.live / "previous/run.py").write_bytes(b"changed")
        with self.assertRaises(Refused):
            measure(self.root, "pair", OLD)

    def test_fail_before_consumption(self) -> None:
        with self.assertRaises(Refused):
            publish(self.cut, self.reader, replace(REQUEST, admitted=OLD), b"new")
        with self.assertRaises(Refused):
            publish(self.cut, self.reader, REQUEST, b"other")
        self.reader.confirm.return_value = False
        with self.assertRaises(Refused):
            self.apply()
        self.reader.confirm.return_value = True
        self.reader.compatible.return_value = False
        with self.assertRaises(Refused):
            self.apply()
        self.assertFalse((self.cut.fence / "consumed").exists())

    def test_no_follow(self) -> None:
        self.live.unlink()
        self.live.symlink_to("../packages/baseline")
        with self.assertRaises(Refused):
            self.apply()
        self.assertFalse((self.cut.fence / "consumed").exists())

    def test_exit_zero_stale_alias(self) -> None:
        with patch("os.replace"), self.assertRaises(Refused):
            self.apply()
        self.assertEqual(os.readlink(self.live), "baseline")
        self.assertFalse((self.cut.fence / "consumed/publication.json").exists())

    def test_missing_post_switch_backup(self) -> None:
        self.reader.confirm.side_effect = [True, True, False]
        with self.assertRaises(Refused):
            self.apply()
        self.assertEqual(os.readlink(self.live), "pair")
        self.assertFalse((self.cut.fence / "consumed/publication.json").exists())

    def test_failed_directory_sync_after_switch(self) -> None:
        sync = os.fsync

        def fail(fd: int) -> None:
            if os.readlink(self.live) == "pair":
                raise OSError
            sync(fd)

        with patch("os.fsync", side_effect=fail), self.assertRaises(OSError):
            self.apply()
        self.assertTrue((self.cut.fence / "consumed/intent.json").exists())
        self.assertFalse((self.cut.fence / "consumed/publication.json").exists())
        with self.assertRaises(Refused):
            self.apply()

    def test_reservation_without_intent(self) -> None:
        from collection.plugins.module_utils.publication import put

        with patch(put.__module__ + ".put", side_effect=OSError), self.assertRaises(OSError):
            self.apply()
        self.assertEqual(os.listdir(self.cut.fence / "consumed"), [])
        with self.assertRaises(FileExistsError):
            self.apply()
        self.assertEqual(os.readlink(self.live), "baseline")

    def test_last_fsync_reconcile(self) -> None:
        from collection.plugins.module_utils.lifecycle import Plan, Topology, binding
        from collection.plugins.module_utils.recovery import reconcile

        attempt = "a" * 32
        self.cut.attempt = attempt
        self.cut.plan = Plan(
            Topology((("api", ()),), (), ("api",)), OLD, OLD, OLD, OLD, "store"
        )
        self.cut.running = ("api.service",)
        self.cut.admission = binding(self.cut.plan, attempt) + " api.service"
        sync = os.fsync
        consumed = self.cut.fence / "consumed"

        def fail(fd: int) -> None:
            if (consumed / "published_fenced").exists():
                raise OSError
            sync(fd)

        with patch("os.fsync", side_effect=fail), self.assertRaises(OSError):
            self.apply()
        self.assertTrue((consumed / "published_fenced").is_dir())
        evidence = consumed / "publication.json"
        original = evidence.read_bytes()

        def recover(ticket: str = attempt) -> str:
            return reconcile(self.cut, self.reader, REQUEST, "recover", ticket, "b" * 32)

        with self.assertRaises(Refused):
            recover("c" * 32)
        evidence.write_bytes(b"{}")
        with self.assertRaises(Refused):
            recover()
        evidence.write_bytes(original)
        self.reader.confirm.return_value = False
        with self.assertRaises(Refused):
            recover()
        self.reader.confirm.return_value = True
        self.assertEqual(recover(), NEW)
        with self.assertRaises(Refused):
            recover()
        self.reader.restore_previous.assert_not_called()
