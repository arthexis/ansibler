"""Acceptance through the installed CLI. Never execute a generated playbook."""

import json
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path


def snapshot(root: Path) -> dict[str, tuple[bytes, int, int, int]]:
    return {
        str(p.relative_to(root)): (
            p.read_bytes() if p.is_file() else b"",
            s.st_ino,
            s.st_mtime_ns,
            s.st_mode,
        )
        for p in [root, *root.rglob("*")]
        for s in [p.stat()]
    }


class ConsumerTests(unittest.TestCase):
    def setUp(self) -> None:
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.work = Path(temp.name)
        self.root = self.work / "GWay Remote"
        self.root.mkdir()
        self.launcher = self.root / "deploy.sh"
        self.release = self.root / "ansible/release.yml"
        self.init = [
            "ansibler",
            "init",
            str(self.root),
            "--template",
            "consumer-v1",
            "--provider",
            "remote_example",
            "-j",
        ]

    def invoke(self, *args: str, code: int = 0) -> str:
        result = subprocess.run(args, cwd=self.work, capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result)
        return result.stdout

    def test_fixed_point_and_customization(self) -> None:
        before = snapshot(self.root)
        plan = json.loads(self.invoke(*self.init, "--no-mutate"))
        self.assertEqual(plan["template"], "consumer-v1")
        self.assertEqual(len(plan["files"]), 10)
        self.assertEqual(snapshot(self.root), before)
        self.invoke(*self.init, "--write")
        self.assertEqual(self.launcher.stat().st_mode & 0o7777, 0o755)
        self.assertIn('provider: "remote_example"', self.release.read_text())
        self.assertFalse((self.root / "ansible/install.yml").exists())
        self.invoke(*self.init, "--check")
        other = self.work / "different"
        other.mkdir()
        self.invoke(
            "ansibler",
            "init",
            str(other),
            "--template",
            "consumer-v1",
            "--provider",
            "other",
            "--write",
        )
        self.assertEqual(self.launcher.read_bytes(), (other / "deploy.sh").read_bytes())
        (self.root / "ansible/hooks/local.md").write_text("private notes")
        before = snapshot(self.root)
        self.invoke(*self.init, "--write")
        self.assertEqual(snapshot(self.root), before)
        check = ["ansibler", "check", str(self.root), "-j"]
        result = json.loads(self.invoke(*check))
        self.assertEqual(
            result["summary"], {"files": 7, "tasks": 3, "errors": 0, "unverified": 1}
        )
        self.assertEqual(result["diagnostics"][0]["rule"], "REF002")
        self.assertEqual(snapshot(self.root), before)
        hook = self.root / "ansible/hooks/pre_cut/tasks/main.yml"
        hook.write_text("- ansible.builtin.apt: {update_cache: false}\n  check_mode: false\n")
        invalid = json.loads(self.invoke(*check, code=1))
        self.assertTrue(
            {"PHASE001", "PHASE002", "PHASE005"} <= {d["rule"] for d in invalid["diagnostics"]}
        )
        self.launcher.unlink()
        custom = snapshot(self.root)
        self.invoke(*self.init, "--write", code=1)
        self.assertEqual(snapshot(self.root), custom)

    def test_collisions_and_inputs(self) -> None:
        self.invoke("ansibler", "init", str(self.root), "--template", "consumer-v1", code=2)
        self.invoke("ansibler", "init", str(self.root), "--provider", "demo", code=2)
        self.invoke(*self.init[:-2], "../unsafe", "--write", code=2)
        self.launcher.write_text("operator owned")
        before = snapshot(self.root)
        self.invoke(*self.init, "--write", code=1)
        self.assertEqual(snapshot(self.root), before)
        self.launcher.unlink()
        (self.root / "ansible").mkdir()
        link = self.root / "ansible/hooks"
        link.symlink_to(self.work)
        self.invoke(*self.init, "--write", code=1)
        self.assertFalse(self.launcher.exists())
        self.assertFalse((self.work / "cut").exists())
        link.unlink()
        alternate = self.root / "ansible/release.yaml"
        alternate.write_text("local")
        self.invoke(*self.init, "--write", code=1)
        self.assertFalse(self.launcher.exists())
        alternate.unlink()
        self.invoke(*self.init, "--write")
        self.launcher.chmod(0o644)
        before = snapshot(self.root)
        self.invoke(*self.init, "--write", code=1)
        self.assertEqual(snapshot(self.root), before)

    def test_launcher(self) -> None:
        self.invoke(*self.init, "--write")
        cli = shutil.which("ansibler")
        assert cli
        double = self.work / "test cli"

        def call(binary: str, *args: str, code: int = 2) -> str:
            result = subprocess.run(
                [self.launcher, *args],
                cwd=self.work,
                env={"ANSIBLER_BIN": binary, "PATH": str(self.work)},
                text=True,
                capture_output=True,
            )
            self.assertEqual(result.returncode, code, result)
            return result.stdout + result.stderr

        self.assertIn("unavailable", call(str(double), "status"))
        self.assertIn("absolute", call("ansibler", "plan"))
        double.write_text("#!/bin/sh\necho 'ansibler 0.1.0'\n")
        double.chmod(0o755)
        self.assertIn("Incompatible", call(str(double), "apply"))
        for op in ("plan", "apply", "status", "recover", "rollback", "remove"):
            self.assertIn("unsupported", call(cli, op))
        double.write_text("""#!/usr/bin/python3
import json, sys
if sys.argv[1:] == ["--version"]:
    print("ansibler 0.8.0")
else:
    print(json.dumps(sys.argv[1:]))
    sys.exit(37)
""")
        args = ["plan", "a b", "", "*", "$(exit 1)", "--declaration", "other"]
        self.assertEqual(
            json.loads(call(str(double), *args, code=37)),
            ["deploy", "--declaration", str(self.release), "--", *args],
        )
        for op in ("restore", "repair", "other"):
            self.assertIn("Unsupported", call(str(double), op))
        self.release.unlink()
        self.release.symlink_to(double)
        self.assertIn("linked", call(str(double), "plan"))

    def test_socket_topology_is_static_only(self) -> None:
        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        shutil.copytree(fixtures / "consumer", self.root / "ansible")
        seed = self.release.read_text().replace("version: 2", "version: 3")
        seed += "\nsockets: {api: {service: api, accept: true}, control: {service: maintenance, accept: false}}\n"
        self.release.write_text(seed)
        check = ["ansibler", "check", str(self.root), "-j"]
        valid = json.loads(self.invoke(*check))
        self.assertEqual(
            [d["rule"] for d in valid["diagnostics"]], ["DEP004", "DEP006", "REF002"]
        )
        for old, new, rule in (
            ("version: 3", "version: 2", "DEC001"),
            (
                "service: maintenance, accept: false",
                "service: missing, accept: false",
                "DEP005",
            ),
            ("accept: true", 'accept: "true"', "DEP005"),
            (
                "control: {service: maintenance, accept: false}",
                "control: {service: maintenance, accept: true}",
                "DEP005",
            ),
        ):
            with self.subTest(new=new):
                self.release.write_text(seed.replace(old, new))
                report = json.loads(self.invoke(*check, code=1))
                self.assertIn(rule, [d["rule"] for d in report["diagnostics"]])

    def test_schema_and_compatibility_boundary(self) -> None:
        fixtures = Path(__file__).resolve().parents[1] / "fixtures"
        result = json.loads(
            self.invoke("ansibler", "check", str(fixtures / "compat"), "-j", code=1)
        )
        self.assertEqual(
            [d["rule"] for d in result["diagnostics"] if d["level"] == "error"],
            ["YAML001", "PATH001", "MOD004", "MOD004"],
        )
        # include_tasks.apply is a valid mapping, but inherited task keywords
        # and their effects cannot be established from static shape alone.
        self.assertEqual(
            [
                (d["rule"], d["level"])
                for d in result["diagnostics"]
                if d["message"].endswith("(apply)")
            ],
            [("MOD007", "unverified")],
        )
        shutil.copytree(fixtures / "consumer", self.root / "ansible")
        check = ["ansibler", "check", str(self.root), "-j"]
        valid = json.loads(self.invoke(*check))
        self.assertEqual([d["rule"] for d in valid["diagnostics"]], ["DEP004", "REF002"])
        seed = self.release.read_text()
        for old, new, rule in [
            ("service: maintenance", "service: missing", "DEP003"),
            ("paths: {ledger: ledger_path}", "paths: {}", "REF001"),
            ("ledger_path", "/etc/example", "DEC001"),
            ("profile: edge", "profile: '{{ profile }}'", "DEC001"),
            ("current/run.py", "current/../run.py", "PATH002"),
            ("current/run.py", "current/releases/r2/run.py", "PATH002"),
            ("current/run.py", "previous/bin/worker-deadbeef", "PATH002"),
        ]:
            with self.subTest(new=new):
                self.release.write_text(seed.replace(old, new))
                report = json.loads(self.invoke(*check, code=1))
                self.assertIn(rule, [d["rule"] for d in report["diagnostics"]])
