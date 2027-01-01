"""Read-only checked-out revision: no network or arbitrary deployment."""

import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansibler.checkout import UnverifiedCheckout, observe_checkout


class CheckoutTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.git("init", "--quiet")
        self.file = self.root / "deploy.sh"
        self.file.write_text("fixture\n")
        self.git("add", "deploy.sh")
        self.git(
            "-c",
            "user.name=Fixture",
            "-c",
            "user.email=fixture@example.invalid",
            "commit",
            "--quiet",
            "-m",
            "Fixture",
        )

    def git(self, *args: str) -> str:
        return subprocess.check_output(
            ["/usr/bin/git", *args], cwd=self.root, text=True
        ).strip()

    def test_observes_current_commit_without_writing_index(self) -> None:
        before = (self.root / ".git/index").read_bytes()
        expected = self.git("rev-parse", "HEAD")
        self.assertEqual(observe_checkout(self.root).commit, expected)
        self.assertEqual((self.root / ".git/index").read_bytes(), before)
        self.git("checkout", "--quiet", "--detach", expected)
        self.assertEqual(observe_checkout(self.root).commit, expected)

    def test_dirty_tracked_and_untracked_refused(self) -> None:
        self.file.write_text("changed\n")
        with self.assertRaises(UnverifiedCheckout):
            observe_checkout(self.root)
        self.git("checkout", "--", "deploy.sh")
        (self.root / "unexpected").write_text("fixture")
        with self.assertRaises(UnverifiedCheckout):
            observe_checkout(self.root)

    def test_nested_or_linked_path_refused(self) -> None:
        nested = self.root / "nested"
        nested.mkdir()
        with self.assertRaises(UnverifiedCheckout):
            observe_checkout(nested)
        linked = nested / "linked"
        linked.symlink_to(self.root, target_is_directory=True)
        with self.assertRaises(UnverifiedCheckout):
            observe_checkout(linked)

    def test_moving_head_refused(self) -> None:
        with patch(
            "ansibler.checkout._git",
            side_effect=[
                str(self.root).encode() + b"\n",
                b"a" * 40 + b"\n",
                b"",
                b"b" * 40 + b"\n",
            ],
        ):
            with self.assertRaisesRegex(UnverifiedCheckout, "changed during observation"):
                observe_checkout(self.root)
