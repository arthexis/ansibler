"""Timing records are observational; no real service or network mutation."""

from __future__ import annotations

import fcntl
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

from bootstrap.callback_plugins.ansibler_timing import Recorder
from bootstrap.timed_playbook import inherited_lock_fd, read_receipt

ROOT = Path(__file__).resolve().parents[2]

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

    def test_inherited_lock_contract_preserves_only_the_selected_regular_fd(self) -> None:
        self.assertEqual(inherited_lock_fd({}), ())
        with tempfile.TemporaryFile() as lock:
            fd = lock.fileno()
            with self.assertRaises(ValueError):
                inherited_lock_fd({"ANSIBLER_INHERITED_LOCK_FD": str(fd)})
            os.set_inheritable(fd, True)
            env = {"ANSIBLER_INHERITED_LOCK_FD": str(fd)}
            self.assertEqual(inherited_lock_fd(env), (fd,))
            self.assertNotIn("ANSIBLER_INHERITED_LOCK_FD", env)
        for val in ("0", "abc", "999999999999999999"):
            with self.subTest(value=val), self.assertRaises(ValueError):
                inherited_lock_fd({"ANSIBLER_INHERITED_LOCK_FD": val})

    def test_caller_owned_lock_remains_until_controller_exits(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            work = Path(directory)
            wrapper = work / "timed_playbook.py"
            shutil.copyfile(ROOT / "bootstrap/timed_playbook.py", wrapper)
            controller = work / "run-playbook.sh"
            # A bounded, inert subprocess represents the local controller.
            controller.write_text(
                f"#!{sys.executable}\n"
                "import pathlib, time\n"
                "root = pathlib.Path(__file__).parent\n"
                "(root / 'started').touch()\n"
                "deadline = time.monotonic() + 5\n"
                "while not (root / 'finish').exists() and time.monotonic() < deadline:\n"
                "    time.sleep(.02)\n"
                "(root / 'finished').touch()\n"
            )
            controller.chmod(0o700)
            lock = work / "owner.lock"
            fd = os.open(lock, os.O_CREAT | os.O_RDWR, 0o600)
            try:
                fcntl.flock(fd, fcntl.LOCK_EX)
                process = subprocess.Popen(
                    [sys.executable, "-I", str(wrapper)],
                    env=dict(os.environ, ANSIBLER_INHERITED_LOCK_FD=str(fd)),
                    pass_fds=(fd,),
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            finally:
                os.close(fd)

            def wait_for(name: str) -> None:
                until = time.monotonic() + 4
                while not (work / name).exists() and time.monotonic() < until:
                    time.sleep(0.02)
                self.assertTrue((work / name).exists())

            try:
                wait_for("started")
                process.kill()
                process.wait(timeout=3)
                with lock.open("r+") as contender:
                    with self.assertRaises(BlockingIOError):
                        fcntl.flock(contender.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                    (work / "finish").touch()
                    wait_for("finished")
                    until = time.monotonic() + 3
                    while True:
                        try:
                            fcntl.flock(contender.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
                            break
                        except BlockingIOError:
                            if time.monotonic() >= until:
                                self.fail("the exited controller retained the lock")
                            time.sleep(0.02)
            finally:
                (work / "finish").touch()
                if process.poll() is None:
                    process.kill()
                    process.wait(timeout=3)
