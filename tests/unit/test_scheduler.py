import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansibler.local import Measurement
from collection.plugins.module_utils.lifecycle import Refused
from collection.plugins.module_utils.scheduler import Authorization, Calendar, pause, resume

REV = "b" * 64
POLICY = Calendar(("enabled", "disabled"), 20, REV, True)


class Probe:
    def __init__(self) -> None:
        self.active: tuple[str, ...] = ("enabled",)
        self.count = 0
        self.measured: str | None = REV
        self.increment = 1
        self.result = True
        self.matches_policy = True

    def matches(self, policy: Calendar) -> bool:
        return self.matches_policy and policy == POLICY

    def identity(self) -> str:
        return "fixture"

    def daemon(self) -> Measurement:
        return Measurement(REV, self.measured, True)

    def running(self, name: str) -> bool:
        return name in self.active

    def writes(self, name: str) -> int:
        return self.count if name == "enabled" else 0

    def idle(self, name: str) -> bool:
        return True

    def stop(self, name: str) -> None:
        self.active = ()

    def enable_previous(self, names: tuple[str, ...], attempt: str) -> None:
        self.active = names
        self.count += self.increment

    def succeeded(self, name: str, attempt: str) -> bool:
        return self.result


class SchedulerTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.path = Path(temp.name).resolve()
        self.reader = Probe()
        with patch("time.time", return_value=10):
            self.snap = pause(POLICY, self.reader, self.path, "1" * 32)
        clock = patch("time.time", return_value=21)
        mono = patch("time.monotonic", return_value=21 - self.snap.offset)
        clock.start()
        mono.start()
        self.addCleanup(clock.stop)
        self.addCleanup(mono.stop)
        self.done = self.path / "fence/complete"

    def attempt(self, token: str) -> str:
        return resume(
            self.snap,
            Authorization(self.snap.digest(), token * 32, REV),
            self.reader,
            self.path,
        )

    def test_fresh_attempt(self) -> None:
        for token, measurement, expected in (
            ("2", None, "unknown"),
            ("3", "a" * 64, "revision_mismatch"),
        ):
            self.reader.measured = measurement
            self.assertEqual(self.attempt(token), expected)
            self.assertFalse(self.reader.active)
            self.assertEqual(self.reader.count, 0)
            self.assertFalse(self.done.exists())
        self.reader.measured = REV
        with self.assertRaises(FileExistsError):
            self.attempt("3")
        self.assertEqual(self.attempt("4"), "verified")
        self.assertEqual(self.reader.active, ("enabled",))
        self.assertEqual(self.reader.count, 1)
        self.assertTrue(self.done.exists())
        with self.assertRaises(Refused):
            self.attempt("5")

    def test_authority_and_window(self) -> None:
        with self.assertRaises(Refused):
            self.attempt("1")
        with self.assertRaises(Refused):
            resume(self.snap, Authorization("0" * 64, "2" * 32, REV), self.reader, self.path)
        with patch("time.time", return_value=19), self.assertRaises(Refused):
            self.attempt("2")
        self.reader.matches_policy = False
        with self.assertRaises(Refused):
            self.attempt("2")
        self.assertFalse(self.reader.active)

    def test_duplicate(self) -> None:
        self.reader.increment = 2
        with self.assertRaises(Refused):
            self.attempt("2")
        self.assertFalse(self.done.exists())

    def test_oneshot_failure(self) -> None:
        self.reader.result = False
        with self.assertRaises(Refused):
            self.attempt("2")
        self.assertFalse(self.done.exists())

    def test_terminal_sync_failure(self) -> None:
        with (
            patch("os.fsync", side_effect=[None, None, None, None, OSError("io")]),
            self.assertRaises(OSError),
        ):
            self.attempt("2")
        self.assertEqual(self.reader.count, 1)
        self.assertFalse(self.done.exists())
        with self.assertRaises(Refused):
            self.attempt("3")

    def test_clock_steps(self) -> None:
        for shift in (-120, 120):
            with patch("time.time", return_value=21 + shift), self.assertRaises(Refused):
                self.attempt("4")
        self.assertEqual(self.reader.count, 0)
        self.assertEqual(self.attempt("4"), "verified")

    def test_orphan_attempt(self) -> None:
        (self.path / "fence" / ("d" * 32)).mkdir()
        with self.assertRaises(Refused):
            self.attempt("2")
        self.assertFalse(self.reader.active)

    def test_multiple_windows(self) -> None:
        from dataclasses import replace

        multi = replace(POLICY, additional=(23, 26))
        multi.validate()
        for invalid in ((20,), (19,), (26, 23), (23, 23)):
            with self.assertRaises(Refused):
                replace(POLICY, additional=invalid).validate()
