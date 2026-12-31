import subprocess
import unittest
from contextlib import redirect_stderr, redirect_stdout
from io import StringIO
from unittest.mock import Mock

from ansibler.local import Measurement, inspect_local


class LocalTests(unittest.TestCase):
    def test_exit_is_not_readback(self) -> None:
        a, b = "a" * 64, "b" * 64
        old = Measurement(a, a, True)
        self.assertTrue(inspect_local("plan", b, b, lambda: old)["accepted"])
        self.assertFalse(inspect_local("plan", b, a, lambda: old)["accepted"])
        for readback, state in [
            (old, "revision_mismatch"),
            (Measurement(b, a, True), "revision_mismatch"),
            (Measurement(None, None, True), "unknown"),
            (Measurement(b, b, False), "unhealthy"),
            (Measurement(b, b, True), "verified"),
        ]:
            result = inspect_local("apply", b, b, lambda: readback, backend_exit=0)
            self.assertEqual(result["state"], state)
            self.assertIs(result["accepted"], state == "verified")

    def test_no_baseline_or_observer(self) -> None:
        def missing() -> Measurement:
            raise FileNotFoundError

        for gate in ("plan", "status"):
            self.assertEqual(
                inspect_local(
                    "plan" if gate == "plan" else "status", "a" * 64, "a" * 64, missing
                )["state"],
                "unknown",
            )

    def assert_private_failure(self, failure: subprocess.SubprocessError) -> None:
        reader = Mock(side_effect=failure)
        stdout, stderr = StringIO(), StringIO()
        with redirect_stdout(stdout), redirect_stderr(stderr):
            result = inspect_local("apply", "a" * 64, "a" * 64, reader, backend_exit=0)
        reader.assert_called_once_with()
        self.assertEqual(
            result,
            dict(version=1, gate="apply", accepted=False, state="unknown", phase="readback"),
        )
        self.assertEqual((stdout.getvalue(), stderr.getvalue()), ("", ""))

    def test_reader_nonzero(self) -> None:
        self.assert_private_failure(
            subprocess.CalledProcessError(
                1, ["private-command"], output=b"private-output", stderr=b"private-error"
            )
        )

    def test_reader_timeout(self) -> None:
        self.assert_private_failure(
            subprocess.TimeoutExpired(
                ["private-command"], 2, output=b"private-output", stderr=b"private-error"
            )
        )

    def test_invalid_reader_contract(self) -> None:
        with self.assertRaises(TypeError):
            inspect_local("status", "a" * 64, "a" * 64, Mock(return_value=None))
