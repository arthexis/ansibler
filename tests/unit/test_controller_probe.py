"""The optional installed controller is a compatibility optimization."""

import os
import subprocess
import sys
import tempfile
import types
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
                "Python 3.11/3.12/3.13, ansible-core >= 2.14; offline fallback pins ansible-core 2.21.7",
            )
            lock.write_text("ansible-core==arbitrary-output")
            self.assertEqual(
                controller_probe.expected_profile(lock),
                "Python 3.11/3.12/3.13, ansible-core >= 2.14; offline fallback uses the bundle lock",
            )

    def test_bootstrap_matches_wheelhouse_abi(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            python = work / "python"
            python.touch()
            (work / "sample-1-cp313-cp313-manylinux_2_17_aarch64.whl").touch()
            with (
                patch.object(controller_probe, "candidates", return_value=[python]),
                patch(
                    "bootstrap.controller_probe.subprocess.run",
                    return_value=subprocess.CompletedProcess([], 0),
                ) as run,
            ):
                self.assertEqual(controller_probe.bootstrap(work), python)
                self.assertIn("((3, 13),)", run.call_args.args[0][-1])

    def test_multiple_hashes_share_a_single_version(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            lock = Path(directory) / "lock"
            lock.write_text(
                "ansible-core==2.21.7 --hash=sha256:"
                + "a" * 64
                + " --hash=sha256:"
                + "b" * 64
                + "\n"
            )
            self.assertEqual(
                controller_probe.expected_profile(lock),
                "Python 3.11/3.12/3.13, ansible-core >= 2.14; offline fallback pins ansible-core 2.21.7",
            )

    def test_runtime_policy_is_independent_of_development_lock(self) -> None:
        modules = {
            name: types.ModuleType(name)
            for name in ("ansible", "ansible.cli", "ansible.cli.playbook", "ansible.cli.galaxy")
        }
        for version in ("2.14.18", "2.16.3", "2.19.0"):
            with (
                patch.dict(sys.modules, modules),
                patch("importlib.metadata.version", return_value=version),
                patch.object(sys, "version_info", (3, 11)),
            ):
                exec(controller_probe.CHECK, {})
        for version in ("2.13.9", "2.16.0rc1"):
            with (
                patch.dict(sys.modules, modules),
                patch("importlib.metadata.version", return_value=version),
                patch.object(sys, "version_info", (3, 12)),
                self.assertRaises(SystemExit) as stopped,
            ):
                exec(controller_probe.CHECK, {})
            self.assertEqual(stopped.exception.code, 12)

    def test_native_jammy_profile_is_explicit_and_narrow(self) -> None:
        modules = {
            name: types.ModuleType(name)
            for name in ("ansible", "ansible.cli", "ansible.cli.playbook", "ansible.cli.galaxy")
        }
        with tempfile.TemporaryDirectory() as directory:
            marker = Path(directory) / "controller-profile"
            self.assertEqual(controller_probe.read_runtime_profile(marker), "standard")
            marker.write_text("native-jammy-2.12\n")
            profile = controller_probe.read_runtime_profile(marker)
            for py, version, accepted in (
                ((3, 10), "2.12.10", True),
                ((3, 10), "2.12.0rc1", False),
                ((3, 10), "2.11.9", False),
                ((3, 10), "2.13.9", False),
                ((3, 11), "2.12.10", False),
                ((3, 11), "2.14.18", True),
            ):
                with (
                    self.subTest(py=py, core=version),
                    patch.dict(sys.modules, modules),
                    patch("importlib.metadata.version", return_value=version),
                    patch.object(sys, "version_info", py),
                ):
                    if accepted:
                        exec(controller_probe.runtime_check(profile), {})
                    else:
                        with self.assertRaises(SystemExit):
                            exec(controller_probe.runtime_check(profile), {})
            with (
                patch.dict(sys.modules, modules),
                patch("importlib.metadata.version", return_value="2.12.10"),
                patch.object(sys, "version_info", (3, 10)),
                self.assertRaises(SystemExit),
            ):
                exec(controller_probe.CHECK, {})
            for value in ("", "unknown\n", "native-jammy-2.12\nextra\n"):
                marker.write_text(value)
                with self.assertRaises(ValueError):
                    controller_probe.read_runtime_profile(marker)
