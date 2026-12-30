import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path


class InitTests(unittest.TestCase):
    def setUp(self) -> None:
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name)
        self.output = self.root / "ansible"

    def cli(self, *args: str, code: int = 0) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["ansibler", "init", *args], cwd=self.root, capture_output=True, text=True
        )
        self.assertEqual(result.returncode, code, result)
        return result

    def test_plan_and_check_do_not_write(self) -> None:
        for flag in ("--plan", "-M", "--no-mutate", "--dry-run"):
            self.assertEqual(self.cli(flag).stdout, self.cli().stdout)
        self.cli("--check", code=1)
        self.cli("--write", "-M", code=2)
        self.cli("--write", "--check", code=2)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_named_target_and_timing(self) -> None:
        result = self.cli("--target", ".", "--write", "-j", "-t")
        self.assertIn("init ", result.stderr)
        self.assertEqual(json.loads(result.stdout)["template"], "v1")
        self.cli(".", "--check")
        self.cli(".", "--target", ".", code=2)
        self.cli("--target", ".", "--target", ".", code=2)

    def test_conflict_prevents_all_writes(self) -> None:
        self.output.mkdir()
        custom = self.output / "install.yml"
        custom.write_text("private sentinel")
        for flag in ("--check", "--write"):
            result = self.cli(flag, "-j", code=1)
            self.assertNotIn("sentinel", result.stdout)
            self.assertEqual(
                [f["rule_id"] for f in json.loads(result.stdout)["files"]],
                ["INIT001", "INIT002"],
            )
            self.assertEqual(json.loads(result.stdout)["files"][1]["status"], "conflict")
        self.assertEqual(list(self.output.iterdir()), [custom])
        self.assertEqual(custom.read_text(), "private sentinel")

    def test_reject_nonregular_files(self) -> None:
        self.output.mkdir()
        os.mkfifo(self.output / "README.md")
        self.cli("--write", code=1)
        self.assertFalse((self.output / "install.yml").exists())

    def test_symlinked_parent_and_target(self) -> None:
        real = self.root / "real"
        real.mkdir()
        self.output.symlink_to(real)
        self.cli("--write", code=1)
        self.cli("ansible", "--write", code=2)
        self.cli("real/..", "--write", code=2)
        self.cli("missing", "--write", code=2)
        self.assertEqual(list(real.iterdir()), [])

    def test_linked_file(self) -> None:
        self.output.mkdir()
        target = self.root / "other"
        (self.output / "install.yml").symlink_to(target)
        self.cli("--write", code=1)
        self.assertFalse(target.exists())

    def test_preserve_unmanaged_files(self) -> None:
        self.output.mkdir()
        other = self.output / "custom.yml"
        other.write_text("local")
        self.cli("--write")
        self.cli("--check")
        self.assertEqual(other.read_text(), "local")

    def test_partial_scaffold_preserves_customization_and_recovers(self) -> None:
        # Model interruption after the first managed file was written.
        self.output.mkdir()
        first = self.output / "README.md"
        original = (Path(__file__).resolve().parents[2] / "ansible/README.md").read_bytes()
        first.write_bytes(original)
        self.cli("--check", code=1)
        first.write_text("local edit")
        conflict = self.cli("--write", "--json", code=1)
        self.assertEqual(json.loads(conflict.stdout)["files"][0]["rule_id"], "INIT002")
        self.assertEqual(first.read_text(), "local edit")
        self.assertFalse((self.output / "install.yml").exists())

        first.rename(self.root / "saved.md")
        first.write_bytes(original)
        before = first.stat()
        result = self.cli("--write", "--json")
        self.assertEqual(
            [f["status"] for f in json.loads(result.stdout)["files"]], ["matching", "created"]
        )
        self.assertEqual(first.stat().st_ino, before.st_ino)
        self.assertEqual(first.stat().st_mtime_ns, before.st_mtime_ns)
        self.assertEqual((self.root / "saved.md").read_text(), "local edit")
        self.cli("--check")
