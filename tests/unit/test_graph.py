import json
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ansibler import adapter
from ansibler.graph import MAX_BYTES, scan
from ansibler.model import Graph, Span

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/local"


class GraphTests(unittest.TestCase):
    def graph(self, sources: dict[str, str]) -> Graph:
        with TemporaryDirectory() as work:
            root = Path(work)
            for name, text in sources.items():
                path = root / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text(text)
            return scan(root)

    def test_shared_imports_and_roles(self) -> None:
        with patch.object(adapter, "_load", wraps=adapter._load) as load:
            result = scan(FIXTURE)
            self.assertEqual(load.call_count, 6)
        self.assertEqual(result, scan(FIXTURE))
        self.assertEqual(
            [d.rule for d in result.diagnostics], ["GRAPH002", "GRAPH002", "TASK002"]
        )
        docs = {a.path: a for a in result.artifacts}
        site = docs["site.yml"]
        self.assertEqual(
            [e.target for e in site.edges],
            [
                "setup.yml",
                "roles/demo/tasks/main.yml",
                "roles/demo/handlers/main.yml",
                "tasks/shared.yml",
                "tasks/shared.yml",
                None,
                "roles/demo/tasks/other.yaml",
                "roles/demo/handlers/main.yml",
                None,
            ],
        )
        self.assertEqual(
            [t.section for t in site.tasks],
            ["tasks/block", "tasks/rescue", "tasks/always", "tasks", "tasks", "handlers"],
        )
        task = docs["tasks/shared.yml"].tasks[0]
        self.assertEqual(task.span, Span("tasks/shared.yml", 2, 3, 26))
        self.assertEqual((task.original, task.action), ("ansible.builtin.command", "command"))
        self.assertEqual(json.loads(task.arguments_json), {"argv": ["echo", "ready"]})

    def test_version_and_plugin_boundary(self) -> None:
        with patch.object(adapter, "version", return_value="0"):
            with self.assertRaises(RuntimeError):
                scan(FIXTURE)
        with patch("ansibler.adapter.options.skip_action_validation", False):
            with self.assertRaises(RuntimeError):
                scan(FIXTURE)

    def test_role_metadata_cycle_and_alternate_handler(self) -> None:
        graph = self.graph(
            {
                "site.yml": "- hosts: localhost\n  tasks:\n    - import_role: {name: demo, handlers_from: other}",
                "roles/demo/meta/main.yml": "dependencies: [demo]",
                "roles/demo/tasks/main.yml": "- ping: {}",
                "roles/demo/handlers/main.yml": "- debug: {}",
                "roles/demo/handlers/other.yml": "- debug: {}",
            }
        )
        site = graph.artifacts[-1]
        self.assertEqual(
            [e.target for e in site.edges],
            [
                "roles/demo/tasks/main.yml",
                "roles/demo/handlers/other.yml",
                "roles/demo/meta/main.yml",
            ],
        )
        self.assertEqual([d.rule for d in graph.diagnostics], ["GRAPH004"])

    def test_cycle_and_missing(self) -> None:
        result = self.graph(
            {
                "a.yml": "- import_tasks: b.yml",
                "b.yml": "- import_tasks: a.yml\n- import_tasks: absent.yml",
            }
        )
        self.assertEqual(
            [(d.rule, d.span.line) for d in result.diagnostics],
            [("GRAPH004", 1), ("GRAPH003", 2)],
        )

    def test_rejections(self) -> None:
        for text, rule in [
            ("- debug: {}\n  debug: {}", "YAML002"),
            ("- debug: {}\n  ping: {}", "TASK001"),
            ("- block: []\n  debug: {}", "TASK001"),
            ("- debug: [", "YAML001"),
            ("- debug: &a [*a]", "YAML001"),
            ("- debug: !vault secret", "YAML001"),
            ("- debug: {}\n---\n- debug: {}", "YAML001"),
            ("- debug: " + "[" * 55 + "0" + "]" * 55, "YAML001"),
            ("- import_tasks: ../outside.yml", "PATH001"),
            ("- import_role: {name: ../demo}", "PATH001"),
            ("#" * (MAX_BYTES + 1), "LIMIT001"),
        ]:
            with self.subTest(rule=rule, sample=text[:32]):
                self.assertEqual(
                    [d.rule for d in self.graph({"a.yml": text}).diagnostics], [rule]
                )

    def test_classification(self) -> None:
        graph = self.graph(
            {
                "group_vars/all.yml": "x: 1",
                "inventory/hosts.yml": "all: {}",
                "release.yml": "version: 1",
                "tasks/main.yml": "- import_tasks: '{{ filename }}'",
            }
        )
        self.assertEqual(
            [a.kind for a in graph.artifacts],
            ["variables", "inventory", "declaration", "tasks"],
        )
        self.assertIsNone(graph.artifacts[-1].edges[0].target)
        self.assertEqual({d.rule for d in graph.diagnostics}, {"TASK002", "GRAPH002"})

    def test_isolation(self) -> None:
        with TemporaryDirectory() as work:
            root = Path(work)
            marker = root / "called"
            (root / "ansible.cfg").write_text(
                "[defaults]\nvault_password_file=./vault.sh\ninventory=./inventory.sh\n"
            )
            for script in ("vault.sh", "inventory.sh"):
                path = root / script
                path.write_text(f"#!/bin/sh\ntouch {marker}\n")
                path.chmod(0o700)
            (root / "vault.yml").write_text("$ANSIBLE_VAULT;1.1;AES256\nsensitive")
            (root / "site.yml").write_text(f"""- hosts: localhost
  tasks:
    - debug:
        msg: "{{{{ lookup('pipe', 'touch {marker}') }}}}"
    - command: touch {marker}
""")
            (root / "redirect.yml").symlink_to(root / "site.yml")
            result = subprocess.run(
                ["ansibler", "check", "-j"], cwd=root, text=True, capture_output=True
            )
            self.assertEqual(result.returncode, 1, result)
            self.assertNotIn("sensitive", result.stdout + result.stderr)
            self.assertNotIn("touch", result.stdout)
            self.assertFalse(marker.exists())
            self.assertEqual(
                [d["rule"] for d in json.loads(result.stdout)["diagnostics"]],
                ["PATH001", "TASK002", "YAML003"],
            )
