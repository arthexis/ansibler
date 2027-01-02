"""Exercise the shipped timed launcher with an inert local Ansible playbook."""

from __future__ import annotations

import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


class StandaloneTimingTest(unittest.TestCase):
    def test_real_controller_reports_total_phases_critical_and_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            playbook = work / "play.yml"
            env = dict(
                os.environ,
                HOME=directory,
                ANSIBLE_REMOTE_TEMP=str(work / "remote"),
                ANSIBLE_LOCAL_TEMP=str(work / "local"),
                ANSIBLER_CONTROLLER_PYTHON=sys.executable,
            )
            for case in ("upgrade", "first-install", "failure", "check", "post-health-failure"):
                with self.subTest(case=case):
                    tasks = [
                        {
                            "name": "Prepare",
                            "ansible.builtin.debug": {"msg": "fixture"},
                            "tags": ["ansibler_phase_pre_cut"],
                        },
                        {
                            "name": "Stop marker (inert fixture)",
                            "ansible.builtin.debug": {"msg": "fixture"},
                            "changed_when": True,
                            "when": case != "first-install",
                            "tags": ["ansibler_phase_cut", "ansibler_critical_begin"],
                        },
                    ]
                    if case == "failure":
                        tasks.append(
                            {
                                "name": "Fail during cut",
                                "ansible.builtin.fail": {"msg": "fixture"},
                            }
                        )
                    tasks.append(
                        {
                            "name": "Verified health marker (inert fixture)",
                            "ansible.builtin.debug": {"msg": "fixture"},
                            "tags": ["ansibler_phase_post_cut", "ansibler_critical_healthy"],
                        }
                    )
                    if case == "post-health-failure":
                        tasks.append(
                            {
                                "name": "Later unrelated failure",
                                "ansible.builtin.fail": {"msg": "fixture"},
                            }
                        )
                    playbook.write_text(
                        json.dumps(
                            [{"hosts": "localhost", "gather_facts": False, "tasks": tasks}]
                        )
                    )
                    args = [
                        str(ROOT / "bootstrap/run-timed-playbook.sh"),
                        "-i",
                        "localhost,",
                        "-c",
                        "local",
                        str(playbook),
                    ]
                    if case == "check":
                        args.append("--check")
                    result = subprocess.run(
                        args, cwd=work, env=env, text=True, capture_output=True, timeout=60
                    )
                    self.assertEqual(
                        result.returncode == 0,
                        case not in ("failure", "post-health-failure"),
                        result.stdout + result.stderr,
                    )
                    rows = [
                        json.loads(line.removeprefix("ANSIBLER_TOTAL "))
                        for line in result.stdout.splitlines()
                        if line.startswith("ANSIBLER_TOTAL ")
                    ]
                    self.assertEqual(len(rows), 1, result.stdout + result.stderr)
                    receipt = rows[0]
                    self.assertEqual(receipt["exit_code"], result.returncode)
                    self.assertGreater(receipt["elapsed_ms"], 0)
                    expected = {
                        "upgrade": "verified",
                        "first-install": "not_applicable",
                        "failure": "unverified",
                        "check": "not_applicable",
                        "post-health-failure": "verified",
                    }[case]
                    self.assertEqual(
                        receipt["critical_status"], expected, result.stdout + result.stderr
                    )
                    if case in ("upgrade", "post-health-failure"):
                        self.assertIsInstance(receipt["critical_ms"], int)
                        self.assertGreaterEqual(receipt["critical_ms"], 0)
                        self.assertLessEqual(receipt["critical_ms"], receipt["elapsed_ms"])
                    else:
                        self.assertIsNone(receipt["critical_ms"])
                    self.assertEqual(
                        set(receipt["phase_task_ms"]),
                        {"pre_cut", "cut", "post_cut", "unclassified"},
                    )
