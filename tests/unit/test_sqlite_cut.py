import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from collection.plugins.module_utils.lifecycle import Plan, Refused, Topology
from collection.plugins.module_utils.sqlite_cut import Cut, seal

SPEC = Topology((("worker", ()),), (("live", "worker"), ("idle", "worker")), ("worker",))
REV = "a" * 64
PLAN = Plan(SPEC, REV, REV, REV, REV, "store")
A, B = "a" * 32, "b" * 32


class Probe:
    def __init__(self) -> None:
        self.running = {"worker.service", "live.timer"}
        self.stops: list[str] = []
        self.writes = 1
        self.confirmed = False

    def policy_matches(self, spec: Topology) -> bool:
        return spec == SPEC

    def identity(self) -> str:
        return "store"

    def counter(self, writer: str) -> int:
        return self.writes

    def stop(self, unit: str) -> None:
        self.stops.append(unit)
        self.running.discard(unit)

    def active(self, unit: str) -> bool:
        return unit in self.running

    def inactive_empty(self, unit: str) -> bool:
        return not self.active(unit)

    def confirm(self, cut: Cut, receipt: str) -> bool:
        return self.confirmed and receipt == REV


class CutTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.state = Path(tmp.name).resolve()
        self.reader = Probe()
        with patch("collection.plugins.module_utils.sqlite_cut.time.sleep"):
            self.cut = seal(self.state, PLAN, self.reader, A)

    def test_fresh_and_once(self) -> None:
        self.assertEqual(self.reader.stops, list(reversed(SPEC.order())))
        with self.assertRaises(Refused):
            self.cut.permit_probe(self.reader, B, REV)
        self.reader.confirmed = True
        with self.assertRaises(Refused):
            self.cut.permit_probe(self.reader, A, REV)
        self.assertEqual(
            self.cut.permit_probe(self.reader, B, REV), ("worker.service", "live.timer")
        )
        with self.assertRaises(Refused):
            self.cut.permit_probe(self.reader, "c" * 32, REV)

    def test_drift(self) -> None:
        self.reader.confirmed = True
        self.reader.writes += 1
        with self.assertRaises(Refused):
            self.cut.permit_probe(self.reader, B, REV)
        self.assertFalse((self.cut.fence / "consumed").exists())

    def test_consumed_on_eio(self) -> None:
        self.reader.confirmed = True
        with patch("os.fsync", side_effect=OSError), self.assertRaises(OSError):
            self.cut.permit_probe(self.reader, B, REV)
        with self.assertRaises(FileExistsError):
            self.cut.permit_probe(self.reader, B, REV)
