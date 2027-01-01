import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bootstrap.writer_observation import WriterObservation, WriterObservationError


class WriterObservationTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        (self.root / "cgroup.controllers").touch()
        self.group = self.root / "example.slice" / "example.service"
        self.group.mkdir(parents=True)
        self.events = self.group / "cgroup.events"
        self.events.write_text("populated 0\n")
        self.db = self.root / "db.sqlite3"
        self.observation = WriterObservation(
            ("example.service", "example@*.service"),
            ("**/example.service",),
            self.db,
            None,
            cgroup_root=self.root,
        )

    @patch("bootstrap.writer_observation.subprocess.check_output", return_value="")
    def test_idle(self, output: object) -> None:
        self.observation.check()

    @patch(
        "bootstrap.writer_observation.subprocess.check_output",
        return_value="example.service active",
    )
    def test_active(self, output: object) -> None:
        with self.assertRaisesRegex(WriterObservationError, "writer_units_active"):
            self.observation.wait(0)

    @patch("bootstrap.writer_observation.subprocess.check_output", return_value="")
    def test_cgroup_and_sidecar(self, output: object) -> None:
        self.events.write_text("populated 1\n")
        with self.assertRaisesRegex(WriterObservationError, "writer_cgroup_populated"):
            self.observation.check()
        self.events.write_text("populated 0\n")
        Path(str(self.db) + "-wal").touch()
        with self.assertRaisesRegex(WriterObservationError, "store_sidecar_present"):
            self.observation.check()

    @patch(
        "bootstrap.writer_observation.subprocess.check_output",
        side_effect=["example.service deactivating", ""],
    )
    @patch("bootstrap.writer_observation.time.sleep")
    def test_settling(self, sleep: object, output: object) -> None:
        self.observation.wait()

    @patch("bootstrap.writer_observation.subprocess.check_output", return_value="")
    def test_unavailable_is_not_success(self, output: object) -> None:
        self.events.unlink()
        with self.assertRaisesRegex(WriterObservationError, "writer_observation_changed"):
            self.observation.check()
