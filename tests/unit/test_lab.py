"""Through the installed wheel and the unmodified generated launcher."""

import errno
import fcntl
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from ansibler.deploy import deploy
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

    def test_socket_schema_cannot_enter_synthetic_executor(self) -> None:
        self.path.write_text(
            self.valid.replace("version: 2", "version: 3")
            + "\nsockets: {api: {service: api, accept: true}}\n"
        )
        self.assertEqual(self.call("plan", code=1)["error"], "gate_or_execution_failed")
        self.assertFalse(list(self.lab.iterdir()))

    def test_concurrent_apply(self) -> None:
        fd = os.open(self.lab, os.O_RDONLY | os.O_DIRECTORY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX)
            self.assertEqual(self.call("status", code=1)["error"], "busy")
            result = self.call("apply", "--approve", "0" * 64, code=1)
            self.assertEqual(result["error"], "busy")
            self.assertFalse(list(self.lab.iterdir()))
        finally:
            os.close(fd)

    def args(self, op: str) -> list[str]:
        approval = ["--approve", "a" * 64] if op == "apply" else []
        return ["--declaration", str(self.path), "--", op, "--lab", str(self.lab), *approval]

    def test_root_refused_before_open(self) -> None:
        with (
            patch("ansibler.deploy.os.geteuid", return_value=0),
            patch("ansibler.deploy.os.open") as opened,
            patch("ansibler.deploy.plan") as scan,
            patch("ansibler.deploy.mark") as mark,
            patch("ansibler.deploy.Workers") as workers,
        ):
            for op in ("plan", "apply", "status"):
                self.assertEqual(deploy(self.args(op)), 1)
            for operation in (opened, scan, mark, workers):
                operation.assert_not_called()
        self.assertFalse(list(self.lab.iterdir()))

    def final_sync(self, failure: BaseException | None) -> int:
        sync = os.fsync
        observed = False

        def intercept(fd: int) -> None:
            nonlocal observed
            if "stop_observed" in os.listdir(fd):
                observed = True
                self.assertNotIn("complete", os.listdir(fd))
                # Hold apply inside the sync boundary while a separate CLI reads.
                busy = self.call("status", code=1)
                self.assertEqual(busy["error"], "busy")
                self.assertTrue(busy["fenced"])
                if failure:
                    raise failure
            sync(fd)

        with (
            patch("ansibler.deploy.plan", return_value={"digest": "a" * 64, "start": ["api"]}),
            patch("ansibler.deploy.os.fsync", side_effect=intercept),
        ):
            code = deploy(self.args("apply"))
        self.assertTrue(observed)
        return code

    def test_terminal_sync_eio(self) -> None:
        self.assertEqual(self.final_sync(OSError(errno.EIO, "sync failed")), 1)
        state = self.call("status", code=1)
        self.assertTrue(state["fenced"])
        self.assertEqual(state["phase"], "stop_observed")
        self.assertNotEqual(state["next_action"], "none")
        self.assertFalse((self.lab / "complete").exists())
        self.assertEqual(self.call("apply", "--approve", "a" * 64, code=1)["error"], "occupied")

    def test_interrupted_terminal_sync(self) -> None:
        self.assertEqual(self.final_sync(KeyboardInterrupt()), 1)
        self.assertTrue(self.call("status", code=1)["fenced"])

    def test_terminal_publication(self) -> None:
        self.assertEqual(self.final_sync(None), 0)
        self.assertEqual(self.call("status")["phase"], "complete")
        # Simulate losing only the unsynced acknowledgement on restart.
        (self.lab / "complete").rmdir()
        self.assertTrue(self.call("status", code=1)["fenced"])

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
