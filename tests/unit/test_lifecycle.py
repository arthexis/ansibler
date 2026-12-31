"""Controller tests without a host adapter."""

import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from graphlib import CycleError
from pathlib import Path
from unittest.mock import patch

from ansibler.local import Measurement
from collection.plugins.module_utils.lifecycle import Refused, Topology, preview, rehearse

SPEC = Topology((("worker", ("base",)), ("base", ())), (("sync", "worker"),), ("worker",))
REV = "a" * 64
ATTEMPT = "b" * 32


class Probe:
    def __init__(self) -> None:
        self.stops: list[str] = []
        self.started = False
        self.store = "store"
        self.matches = True
        self.empty = True
        self.value = 0
        self.moving = False

    def policy_matches(self, spec: Topology) -> bool:
        return self.matches and spec == SPEC

    def read(self) -> Measurement:
        return Measurement(REV, REV, True)

    def identity(self) -> str:
        return self.store

    def stop(self, unit: str) -> None:
        self.stops.append(unit)

    def inactive_empty(self, unit: str) -> bool:
        return self.empty and unit in self.stops

    def counter(self, writer: str) -> int:
        self.value += int(self.moving)
        return self.value

    @contextmanager
    def restart(self, order: tuple[str, ...], attempt: str) -> Iterator[int]:
        self.started = True
        yield 0


class LifecycleTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.reader = Probe()
        self.plan = preview(SPEC, REV, REV, self.reader)

    def test_bad_topology(self) -> None:
        for invalid in (
            Topology(SPEC.services, (("timer", "missing"),), SPEC.writers),
            Topology(SPEC.services, (), ("missing",)),
            Topology((("base", ("base",)),), (), ("base",)),
        ):
            with self.assertRaises((Refused, CycleError)):
                invalid.order()

    def test_pre_cut_drift(self) -> None:
        with self.assertRaises(Refused):
            preview(SPEC, "c" * 64, "c" * 64, self.reader)
        self.reader.store = "other"
        with self.assertRaises(Refused):
            rehearse(self.plan, self.reader, self.root, ATTEMPT)
        self.reader.store = self.plan.store
        self.reader.matches = False
        with self.assertRaises(Refused):
            rehearse(self.plan, self.reader, self.root, ATTEMPT)
        self.assertFalse(self.reader.stops)
        self.assertFalse(list(self.root.iterdir()))

    def test_incomplete_and_occupied(self) -> None:
        self.reader.empty = False
        self.assertEqual(rehearse(self.plan, self.reader, self.root, ATTEMPT), "incomplete")
        self.assertFalse(self.reader.started)
        for name in ("c" * 32, ATTEMPT):
            with self.assertRaises(FileExistsError):
                rehearse(self.plan, self.reader, self.root, name)

    def test_moving_writer(self) -> None:
        self.reader.moving = True
        with patch("collection.plugins.module_utils.lifecycle.time.sleep"):
            self.assertEqual(rehearse(self.plan, self.reader, self.root, ATTEMPT), "incomplete")
        self.assertFalse(self.reader.started)
        self.assertEqual(self.reader.stops, ["sync.timer", "worker.service", "base.service"])
        self.assertFalse((self.root / "fence/complete").exists())

    def test_sync_failure(self) -> None:
        with patch("collection.plugins.module_utils.lifecycle.os.fsync", side_effect=OSError):
            with self.assertRaises(OSError):
                rehearse(self.plan, self.reader, self.root, ATTEMPT)
        self.assertFalse(self.reader.stops)
        self.assertTrue((self.root / "fence").exists())
        self.assertFalse((self.root / "fence/complete").exists())

    def test_truncated_history_blocks_restart(self) -> None:
        def truncate(seconds: float) -> None:
            path = self.root / "fence/receipt"
            path.write_text(path.read_text().splitlines()[0] + "\n")

        with patch(
            "collection.plugins.module_utils.lifecycle.time.sleep", side_effect=truncate
        ):
            self.assertEqual(rehearse(self.plan, self.reader, self.root, ATTEMPT), "incomplete")
        self.assertFalse(self.reader.started)
