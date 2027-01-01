"""Fresh private release tree for each in-process or installed policy test."""

import shutil
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

FIXTURE = Path(__file__).resolve().parent / "fixtures/deployment"


class PolicyFixture(unittest.TestCase):
    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = shutil.copytree(FIXTURE, Path(work.name) / "example")
        self.release = self.root / "release.yml"
        self.pre = self.root / "hooks/inspect.yml"
        self.cut = self.root / "hooks/switch.yml"
