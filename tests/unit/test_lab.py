"""Through the installed wheel and the unmodified generated launcher."""

import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any

from ansibler.lab import Workers


class Lab(unittest.TestCase):
    def setUp(self) -> None:
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        root = Path(work.name).resolve()
        project = root / "consumer A"
        project.mkdir()
        self.lab = root / "state"
        self.lab.mkdir(0o700)
        cli = shutil.which("ansibler")
        assert cli
        self.env = {"ANSIBLER_BIN": cli}
        subprocess.run(
            [
                cli,
                "init",
                project,
                "--template",
                "consumer-v1",
                "--provider",
                "lab",
                "--write",
                "-j",
            ],
            check=True,
            capture_output=True,
        )
        self.launcher = project / "deploy.sh"
        self.path = project / "ansible/release.yml"
        self.valid = (
            self.path.read_text()
            .replace("services: {}", "services: {api: {needs: [db]}, db: {needs: []}}")
            .replace("timers: {}", "timers: {sync: {service: api}}")
            .replace("stores: {}", "stores: {data: {owner: db, writers: [api, db]}}")
            .replace("paths: {}", "paths: {data: local}")
        )
        self.path.write_text(self.valid)

    def call(self, op: str, *args: str, code: int = 0) -> dict[str, Any]:
        result = subprocess.run(
            [self.launcher, op, "--lab", self.lab, *args],
            env=self.env,
            capture_output=True,
            text=True,
            timeout=75,
        )
        self.assertEqual(result.returncode, code, result)
        return dict(json.loads(result.stdout.splitlines()[-1]))

    def test_concurrent_apply(self) -> None:
        fd = os.open(self.lab, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            result = self.call("apply", "--approve", "0" * 64, code=1)
            self.assertEqual(result["error"], "busy")
            self.assertFalse(list(self.lab.iterdir()))
        finally:
            os.close(fd)

    def test_cycle(self) -> None:
        self.assertEqual(self.call("status")["phase"], "empty")
        plan = self.call("plan")
        self.assertEqual(plan["stop"], ["sync.timer", "api", "db"])
        self.assertEqual(plan["writers"], {"data": ["api", "db"]})
        self.path.write_text(self.valid.replace("initial", "changed"))
        self.call("apply", "--approve", plan["digest"], code=1)
        self.assertFalse(list(self.lab.iterdir()))
        self.path.write_text(self.valid)
        result = self.call("apply", "--approve", plan["digest"])
        self.assertEqual(result["phase"], "complete")
        self.assertEqual(self.call("status"), result)
        self.call("apply", "--approve", plan["digest"], code=1)

    def test_reject_before_fence(self) -> None:
        plan = self.call("plan")
        self.path.write_text(
            self.valid.replace(
                "migrations: {}",
                "migrations: {data: {source: 1, target: 2, gates: [fence, quiesce, backup, verify, rollback_ready]}}",
            )
        )
        self.call("plan", code=1)
        self.call("apply", "--approve", plan["digest"], code=1)
        self.path.write_text(self.valid)
        hook = self.path.parent / "hooks/cut/tasks/main.yml"
        hook.write_text("- ansible.builtin.command: never-run")
        self.call("plan", code=1)
        hook.unlink()
        hook.symlink_to(self.path)
        self.call("plan", code=1)
        self.assertFalse(list(self.lab.iterdir()))

    def test_interrupted_attempt(self) -> None:
        digest = self.call("plan")["digest"]
        with subprocess.Popen(
            [self.launcher, "apply", "--lab", self.lab, "--approve", digest],
            stdout=subprocess.PIPE,
            env=self.env,
        ) as child:
            assert child.stdout
            event = json.loads(child.stdout.readline())
            child.kill()
            child.wait()
        receipt = self.call("status", code=1)
        self.assertEqual(event["attempt"], receipt["attempt"])
        self.assertTrue(receipt["fenced"])
        for rev in ("other", "initial"):
            self.path.write_text(self.valid.replace("initial", rev))
            self.assertEqual(
                self.call("apply", "--approve", digest, code=1)["error"], "occupied"
            )
        self.assertEqual(self.call("status", code=1), receipt)

    def test_failed_worker(self) -> None:
        workers = Workers()
        self.addCleanup(workers.cleanup)
        workers.start(["api"])
        child = workers.live["api"]
        child.kill()
        child.wait()
        with self.assertRaises((RuntimeError, BrokenPipeError)):
            workers.verify(["api"])
