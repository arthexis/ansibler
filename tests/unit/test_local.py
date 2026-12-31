import unittest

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
