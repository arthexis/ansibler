"""Local deployment source has no Git/branch/network precondition."""

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from ansibler.local_source import InvalidLocalSource, observe_local_source


class LocalSourceTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.launcher = self.root / "deploy.sh"
        self.launcher.write_text("#!/bin/sh\n# local fixture\n")
        self.launcher.chmod(0o755)
        self.hook = self.root / "ansible/hooks/cut/main.yml"
        self.hook.parent.mkdir(parents=True)
        self.hook.write_text("[]\n")
        self.declaration = self.root / "ansible/release.yml"
        self.declaration.write_text(
            json.dumps(
                {
                    "version": 1,
                    "provider": "fixture",
                    "revision": "initial",
                    "services": {},
                    "stores": {},
                    "migrations": {},
                    "hooks": {"pre_cut": [], "cut": ["hooks/cut/main.yml"], "post_cut": []},
                    "entrypoints": [],
                }
            )
        )

    def test_archive_without_git_and_local_changes_are_accepted(self) -> None:
        with patch("subprocess.Popen", side_effect=AssertionError("no Git")):
            first = observe_local_source(self.root)
            # A person may intentionally edit the local files before deploy.
            self.hook.write_text("# local edit\n[]\n")
            second = observe_local_source(self.root)
        self.assertEqual(first.release.provider, "fixture")
        self.assertEqual(first.declaration_sha256, second.declaration_sha256)
        self.assertNotEqual(first.deployment_inputs_sha256, second.deployment_inputs_sha256)

    def test_broken_declaration_or_missing_hook_refuses(self) -> None:
        old = self.declaration.read_text()
        self.declaration.write_text("invalid: [")
        with self.assertRaises(InvalidLocalSource):
            observe_local_source(self.root)
        self.declaration.write_text(old)
        self.hook.unlink()
        with self.assertRaises(InvalidLocalSource):
            observe_local_source(self.root)

    def test_corrupt_hook_or_launcher_refused(self) -> None:
        self.hook.write_text("not: a task list")
        with self.assertRaises(InvalidLocalSource):
            observe_local_source(self.root)
        self.hook.write_text("[]")
        self.launcher.chmod(0o600)
        with self.assertRaises(InvalidLocalSource):
            observe_local_source(self.root)

    def test_branch_metadata_is_ignored(self) -> None:
        first = observe_local_source(self.root)
        (self.root / ".git").mkdir()
        (self.root / ".git/HEAD").write_text("ref: refs/heads/experimental\n")
        second = observe_local_source(self.root)
        (self.root / ".git/HEAD").write_text("ref: refs/heads/main\n")
        self.assertEqual(first, second)
        self.assertEqual(second, observe_local_source(self.root))
