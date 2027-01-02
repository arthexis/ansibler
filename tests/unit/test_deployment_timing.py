"""Timing records are observational; no real service or network mutation."""

from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from bootstrap.callback_plugins.ansibler_timing import Recorder
from bootstrap.timed_playbook import read_receipt

MS = 1_000_000
BEGIN = "ansibler_critical_begin"
HEALTHY = "ansibler_critical_healthy"


class DeploymentTimingTest(unittest.TestCase):
    def test_phases_and_verified_interval(self) -> None:
        r = Recorder()
        r.start("prepare", ["ansibler_phase_pre_cut"], 0)
        r.result("prepare", "local", "ok", False, 10 * MS)
        r.start("stop", ["ansibler_phase_cut", BEGIN], 12 * MS)
        r.result("stop", "local", "ok", True, 20 * MS)
        r.start("health", ["ansibler_phase_post_cut", HEALTHY], 30 * MS)
        r.result("health", "local", "ok", False, 42 * MS)
        result = r.receipt()
        self.assertEqual(result["critical_ms"], 30)
        self.assertEqual(result["critical_status"], "verified")
        self.assertEqual(
            result["phase_task_ms"],
            {"pre_cut": 10, "cut": 8, "post_cut": 12, "unclassified": 0},
        )
        # Stable, bounded classification; no payload, task names or host names.
        self.assertNotIn("local", json.dumps(result))

    def test_first_install_noop_pre_stopped_and_check_mode(self) -> None:
        for outcome, changed, check_mode in (
            ("skipped", False, False),
            ("ok", False, False),
            ("ok", True, True),
        ):
            with self.subTest(outcome=outcome, changed=changed, check_mode=check_mode):
                r = Recorder()
                r.start("stop", [BEGIN], 0, check_mode)
                r.result("stop", "local", outcome, changed, MS)
                r.start("health", [HEALTHY], 2 * MS, check_mode)
                r.result("health", "local", "ok", False, 3 * MS)
                self.assertIsNone(r.receipt()["critical_ms"])
                self.assertEqual(r.receipt()["critical_status"], "not_applicable")

    def test_failed_and_unfinished_stop_never_report_verified(self) -> None:
        for outcome in ("failed", "unreachable", "unfinished", "changed"):
            with self.subTest(outcome=outcome):
                r = Recorder()
                r.start("stop", [BEGIN], 0)
                if outcome != "unfinished":
                    r.result(
                        "stop", "local", "ok" if outcome == "changed" else outcome, True, MS
                    )
                self.assertIsNone(r.receipt()["critical_ms"])
                self.assertEqual(r.receipt()["critical_status"], "unverified")

    def test_multiple_hosts_cannot_claim_single_local_critical_window(self) -> None:
        r = Recorder()
        r.start("stop", [BEGIN], 0)
        r.result("stop", "a", "ok", True, MS)
        r.result("stop", "b", "ok", True, 2 * MS)
        r.start("health", [HEALTHY], 3 * MS)
        r.result("health", "a", "ok", False, 4 * MS)
        self.assertEqual(r.receipt()["critical_status"], "unverified")
        self.assertIsNone(r.receipt()["critical_ms"])

    def test_read_receipt_with_missing_or_invalid_document(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / "receipt.json"
            self.assertEqual(read_receipt(path)["critical_status"], "unverified")
            path.write_text(
                '{"schema":"ansibler/timing/v1","critical_ms":42}', encoding="utf-8"
            )
            self.assertIsNone(read_receipt(path)["critical_ms"])
            r = Recorder()
            path.write_text(json.dumps(r.receipt()), encoding="utf-8")
            self.assertEqual(read_receipt(path)["critical_status"], "not_applicable")
