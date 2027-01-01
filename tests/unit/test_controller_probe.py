"""The optional installed controller is a compatibility optimization."""

import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from bootstrap import controller_probe


class ControllerProbeTest(unittest.TestCase):
    def test_selection_uses_only_successful_compatible_interpreter(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            first, second = Path(directory) / "first", Path(directory) / "second"
            first.touch()
            second.touch()
            lock = Path(directory) / "lock"
            with (
                patch.object(controller_probe, "candidates", return_value=[first, second]),
                patch(
                    "bootstrap.controller_probe.subprocess.run",
                    side_effect=[
                        subprocess.CompletedProcess([], 1),
                        subprocess.CompletedProcess([], 0),
                    ],
                ) as run,
            ):
                self.assertEqual(controller_probe.probe(lock), (second, ()))
                self.assertEqual(run.call_count, 2)
                self.assertEqual(run.call_args.args[0][:4], [str(second), "-I", "-B", "-c"])
            with (
                patch.object(controller_probe, "candidates", return_value=[first]),
                patch(
                    "bootstrap.controller_probe.subprocess.run",
                    side_effect=subprocess.TimeoutExpired([], 15),
                ),
            ):
                self.assertEqual(controller_probe.probe(lock), (None, (14,)))

    def test_shell_launcher_not_interpreted(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            launcher = Path(directory) / "ansible-playbook"
            launcher.write_bytes(b"#!/bin/sh\nexit 0\n")
            with (
                patch.dict(os.environ, {"ANSIBLER_CONTROLLER_PYTHON": ""}),
                patch("bootstrap.controller_probe.shutil.which", return_value=str(launcher)),
            ):
                self.assertNotIn(Path("/bin/sh"), controller_probe.candidates())
                launcher.write_bytes(b"#!/opt/approved/bin/python3.12\n")
                self.assertIn(
                    Path("/opt/approved/bin/python3.12"), controller_probe.candidates()
                )

    def test_reports_fixed_reason_codes_only(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            paths = [Path(directory) / str(i) for i in range(5)]
            for path in paths:
                path.touch()
            lock = Path(directory) / "lock"
            lock.write_text("ansible-core==2.21.7 --hash=sha256:" + "a" * 64 + "\n")
            with (
                patch.object(controller_probe, "candidates", return_value=paths),
                patch(
                    "bootstrap.controller_probe.subprocess.run",
                    side_effect=[
                        subprocess.CompletedProcess([], code) for code in (10, 11, 12, 13, 99)
                    ],
                ),
            ):
                self.assertEqual(controller_probe.probe(lock), (None, (10, 11, 12, 13, 14)))
            self.assertEqual(
                controller_probe.expected_profile(lock),
                "Python 3.12, ansible-core 2.21.7 and locked active dependencies",
            )
            lock.write_text("ansible-core==arbitrary-output")
            self.assertEqual(
                controller_probe.expected_profile(lock),
                "Python 3.12 and the bundle's exact controller lock",
            )
