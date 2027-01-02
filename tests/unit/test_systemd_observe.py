"""Isolated observations: no unit is controlled or queried on a live host."""

import subprocess
import unittest
from pathlib import Path
from unittest.mock import patch

from extensions.gway.plugins.modules import systemd_observe as observer


def block(name: str, state: str = "active") -> str:
    return "\n".join(
        f"{key}={value}"
        for key, value in zip(
            observer.FIELDS,
            (
                name,
                "loaded",
                state,
                "running",
                "simple",
                "enabled",
                "123",
            ),
            strict=True,
        )
    )


class SystemdObservationTests(unittest.TestCase):
    def test_complete_batch_one_read_only_call(self) -> None:
        names = ["example.service", "example-worker.service"]
        raw = block(names[0]) + "\n\n" + block(names[1], "inactive") + "\n"
        response = subprocess.CompletedProcess([], 0, raw, "")
        with patch(
            "extensions.gway.plugins.modules.systemd_observe.subprocess.run",
            return_value=response,
        ) as run:
            observed = observer.observe(names)
        self.assertEqual(observed[names[0]]["ActiveState"], "active")
        self.assertEqual(observed[names[1]]["ActiveState"], "inactive")
        run.assert_called_once()
        command = run.call_args.args[0]
        self.assertEqual(command[:4], ["/usr/bin/systemctl", "show", "--all", "--no-pager"])
        self.assertEqual(command[-3:], ["--", *names])
        self.assertTrue(run.call_args.kwargs["check"])

    def test_refuse_patterns_duplicates_and_other_unit_types(self) -> None:
        for names in (
            [],
            ["*.service"],
            ["-x.service"],
            ["path/name.service"],
            ["example.socket"],
            ["example.service"] * 2,
        ):
            with (
                self.subTest(names=names),
                patch("extensions.gway.plugins.modules.systemd_observe.subprocess.run") as run,
            ):
                with self.assertRaises(ValueError):
                    observer.observe(names)
                run.assert_not_called()

    def test_partial_duplicate_alias_or_invalid_response_is_refused(self) -> None:
        name = "example.service"
        good = block(name)
        for raw in (
            good.replace("MainPID=123", ""),
            good + "\nMainPID=456",
            block("alias.service"),
            good + "\n\n" + good,
            good.replace("MainPID=123", "MainPID=not-a-pid"),
            good + "\nUnreviewed=private",
        ):
            with self.subTest(raw=raw), self.assertRaises(ValueError):
                observer.parse_observation(raw, (name,))

    @unittest.skipUnless(Path("/run/systemd/system").is_dir(), "requires local systemd")
    def test_native_manager_read_only(self) -> None:
        observed = observer.observe(["systemd-journald.service"])
        self.assertEqual(observed["systemd-journald.service"]["Id"], "systemd-journald.service")
        self.assertEqual(observed["systemd-journald.service"]["LoadState"], "loaded")

    def test_missing_second_service_fails(self) -> None:
        with self.assertRaises(ValueError):
            observer.parse_observation(
                block("example.service"), ("example.service", "other.service")
            )
