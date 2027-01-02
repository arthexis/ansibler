"""Synthetic R9b subprocess. Never open a real ledger or execute a provider."""

import hashlib
import json
import os
import subprocess
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

from extensions.gway.plugins.modules.provider_register import Registry

FAKE = r"""#!/usr/bin/python3 -I
import hashlib, json, pathlib, sys
_, provider, op, *args = sys.argv
assert provider == "provider" and args.pop() == "-j"
if op == "validate":
    assert args == ["-", "-M"]
    data = sys.stdin.buffer.read()
    print(json.dumps(dict(status="validated", changed=False, artifact_verified=True,
                          manifest_sha256=hashlib.sha256(data).hexdigest(),
                          source_id=json.loads(data)["source_id"])))
    sys.exit()
subject, flag, ledger, *rest = args
assert flag == "--ledger"
db = pathlib.Path(ledger)
n, value = json.loads(db.read_text())
changed = False
if op == "status":
    assert rest == ["-M"] and subject == "example"
    status = "status"
else:
    assert rest[0] == "--if-generation" and len(rest) == 2
    if op == "register":
        assert subject == "-"
        desired = hashlib.sha256(sys.stdin.buffer.read()).hexdigest()
        status = "registered"
    else:
        assert subject == "example" and op == "unregister"
        desired = None
        status = "withdrawn"
    if desired != value:
        assert int(rest[1]) == n
        changed = True
        n += 1
        value = desired
        db.write_text(json.dumps([n, value]))
print(json.dumps(dict(source_id="example", status=status, generation=n, changed=changed,
                      manifest_sha256=value, active=value is not None)))
"""


class ProviderTests(unittest.TestCase):
    def setUp(self) -> None:
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.cli = self.root / "trusted binary"
        self.cli.write_text(FAKE)
        self.cli.chmod(0o700)
        self.file = self.root / "synthetic state"
        self.file.write_text("[0,null]")
        entry = "/opt/example/current/run.py"
        self.params: dict[str, Any] = dict(
            binary=str(self.cli),
            binary_sha256=hashlib.sha256(self.cli.read_bytes()).hexdigest(),
            source_id="example",
            ledger=str(self.file),
            generation=0,
            state="present",
            manifest=dict(
                schema_version=1,
                source_id="example",
                transport=dict(
                    type="stdio",
                    executable=entry,
                    executable_sha256="a" * 64,
                    argv=[entry, "private-sentinel"],
                ),
                tools=[],
            ),
        )

    def test_check_update_retry_and_withdraw(self) -> None:
        registry = Registry(self.params)
        self.assertTrue(registry.run(True)["changed"])
        self.assertEqual(self.file.read_text(), "[0,null]")
        self.assertTrue(registry.run(False)["changed"])
        before = self.file.stat().st_mtime_ns
        self.assertFalse(registry.run(False)["changed"])
        self.assertEqual(self.file.stat().st_mtime_ns, before)
        self.params["manifest"]["revision"] = "b" * 40
        with self.assertRaises(ValueError):
            registry.run(False)
        self.params["generation"] = 1
        self.assertEqual(registry.run(False)["generation"], 2)
        self.params.update(state="absent", generation=2, manifest=None)
        self.assertTrue(registry.run(True)["changed"])
        self.assertEqual(registry.run(False)["generation"], 3)
        self.assertFalse(registry.run(False)["changed"])

    def test_malformed_or_untrusted(self) -> None:
        registry = Registry(self.params)
        for delta in (
            {"generation": True},
            {"manifest": {"schema_version": False}},
            {"state": "absent"},
            {"source_id": "--version"},
            {"binary_sha256": "f" * 64},
        ):
            with patch.dict(self.params, delta), self.assertRaises(ValueError):
                registry.run(False)
        with patch.object(registry, "status", side_effect=[(0, None), (0, None)]):
            with self.assertRaises(ValueError):
                registry.run(False)
            self.assertTrue(registry.pending)

    def test_bounded_output(self) -> None:
        for output in ("x" * 9000, '{"a":1,"a":2}', "private-sentinel"):
            self.cli.write_text("#!/usr/bin/python3\nprint(" + repr(output) + ")\n")
            self.params["binary_sha256"] = hashlib.sha256(self.cli.read_bytes()).hexdigest()
            with self.assertRaises(ValueError):
                Registry(self.params).run(False)
        self.assertEqual(self.file.read_text(), "[0,null]")

    def test_installed_collection(self) -> None:
        def run(*args: str) -> str:
            proc = subprocess.run(
                args,
                cwd=self.root,
                env={**os.environ, "ANSIBLE_COLLECTIONS_PATH": str(self.root)},
                text=True,
                capture_output=True,
                timeout=60,
            )
            log = proc.stdout + proc.stderr
            self.assertNotIn("private-sentinel", log)
            self.assertEqual(proc.returncode, 0, log)
            return log

        run("ansible-galaxy", "collection", "build", str(Path("extensions/gway").resolve()))
        run(
            "ansible-galaxy",
            "collection",
            "install",
            "./ansibler-gway-0.3.2.tar.gz",
            "--offline",
            "-p",
            str(self.root),
        )
        module = "ansibler.gway.provider_register"
        run("ansible-doc", "-j", module)
        task = {module: self.params, "no_log": True}
        play = dict(hosts="localhost", connection="local", gather_facts=False, tasks=[task])
        (self.root / "test.yml").write_text(json.dumps([play]))
        cmd = ("ansible-playbook", "-i", "localhost,", "test.yml")
        self.assertIn("changed=1", run(*cmd, "--check"))
        self.assertEqual(self.file.read_text(), "[0,null]")
        self.assertIn("changed=1", run(*cmd))
        self.assertIn("changed=0", run(*cmd))

    def test_declaration_fixture_dispatch_is_metadata_only(self) -> None:
        self.params.update(backend="declaration_fixture", generation=None)
        self.params["manifest"]["revision"] = "b" * 40
        registry = Registry(self.params)
        receipt = dict(
            source_id="example",
            revision="b" * 40,
            declaration_changed=True,
            runtime_registered=False,
            authority_changed=False,
            event_sequence=1,
        )
        with patch.object(registry, "call", return_value=receipt) as call:
            self.assertEqual(registry.run(True)["state"], "unchecked")
            call.assert_not_called()
            result = registry.run(False)
            self.assertTrue(result["changed"])
            self.assertFalse(result["runtime_registered"])
            self.assertEqual(
                call.call_args.args[0],
                ["register", "-", "--declaration-db", self.params["ledger"]],
            )
        self.params.update(state="absent", manifest=None, expected_event=1)
        withdrawn = dict(
            source_id="example",
            declaration_changed=False,
            runtime_registered=False,
            authority_changed=False,
            event_sequence=None,
            status="absent",
        )
        with patch.object(registry, "call", return_value=withdrawn) as call:
            self.assertFalse(registry.run(False)["changed"])
            self.assertEqual(
                call.call_args.args[0],
                [
                    "unregister",
                    "example",
                    "--declaration-db",
                    self.params["ledger"],
                    "--if-event",
                    "1",
                ],
            )
        stale = dict(
            source_id="example",
            declaration_changed=False,
            runtime_registered=False,
            authority_changed=False,
            event_sequence=2,
            status="stale",
        )
        with patch.object(registry, "call", return_value=stale):
            self.assertEqual(registry.run(False)["state"], "stale")

    def test_declaration_fixture_refuses_runtime_or_ambiguous_receipt(self) -> None:
        self.params.update(backend="declaration_fixture", generation=None)
        self.params["manifest"]["revision"] = "b" * 40
        for result in (
            dict(
                source_id="example",
                revision="b" * 40,
                declaration_changed=True,
                runtime_registered=True,
                authority_changed=False,
                event_sequence=1,
            ),
            dict(
                source_id="example",
                revision="b" * 40,
                declaration_changed=True,
                runtime_registered=False,
                authority_changed=True,
                event_sequence=1,
            ),
        ):
            registry = Registry(self.params)
            with (
                patch.object(registry, "call", return_value=result),
                self.assertRaises(ValueError),
            ):
                registry.run(False)
            self.assertTrue(registry.pending)
