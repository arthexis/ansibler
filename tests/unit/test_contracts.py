import json
import os
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from ansibler import adapter, catalog
from ansibler.contracts import validate
from ansibler.graph import scan
from ansibler.model import Graph

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/contracts"


class ContractTests(unittest.TestCase):
    def check(self, text: str) -> Graph:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "tasks.yml").write_text(text)
            return validate(scan(root), catalog.catalog())

    def test_one_real_batch_and_one_parse(self) -> None:
        catalog._batch.cache_clear()
        with (
            patch.object(catalog, "_query", wraps=catalog._query) as query,
            patch.object(adapter, "_load", wraps=adapter._load) as parse,
        ):
            result = self.check("- ansible.builtin.command: echo ready\n" * 80)
            self.assertEqual(len(result.artifacts[0].tasks), 80)
            self.assertEqual(result.diagnostics, ())
            self.assertEqual(parse.call_count, 1)
            self.assertIs(catalog.catalog(), catalog.catalog())
            query.assert_called_once()
            (names,) = query.call_args.args
            self.assertEqual(len(names), len(set(names)))
            self.assertEqual(set(names), set(catalog.catalog()))
            with (
                patch("ansibler.catalog.version", return_value="other"),
                self.assertRaises(ValueError),
            ):
                catalog.catalog()
            with self.assertRaises(ValueError):
                catalog._batch("2.21.7", "other.collection", catalog.MODULES)
            query.assert_called_once()

    def test_missing_or_redirected_documentation(self) -> None:
        catalog._batch.cache_clear()
        with patch("subprocess.check_output", return_value=b"{}"):
            with self.assertRaises(ValueError):
                catalog.catalog()
        with patch.object(
            catalog,
            "_query",
            return_value={
                "ansible.builtin.assert": {
                    "doc": {
                        "collection": "ansible.builtin",
                        "module": "assert",
                        "filename": "/untrusted/assert.py",
                    }
                }
            },
        ):
            with self.assertRaises(ValueError):
                catalog.catalog()

    def test_known_forms(self) -> None:
        graph = self.check("""- ansible.builtin.command: echo hello
  args: {creates: /tmp/example}
- ansible.builtin.command: {argv: [echo, hello]}
- ansible.builtin.command: {cmd: echo}
- ansible.builtin.stat: {dest: /tmp/example, checksum: sha256, follow: false}
- ansible.builtin.assert: {that: [ready], msg: failed}
- ansible.builtin.iptables:
    tcp_flags: {flags: [SYN], flags_set: [SYN]}
- ansible.builtin.raw: echo ready
- ansible.builtin.shell: echo hello
""")
        self.assertEqual(graph.diagnostics, ())

    def test_debug_preserves_structured_literal_messages(self) -> None:
        result = self.check("""- ansible.builtin.debug:
    msg: {status: ready, runtime_verified: false}
- ansible.builtin.debug:
    msg: [ready, 42]
- ansible.builtin.debug: {msg: ready}
""")
        self.assertEqual(result.diagnostics, ())
        rejected = self.check("- ansible.builtin.fail: {msg: {status: failed}}")
        self.assertEqual(
            [d.rule for d in rejected.diagnostics if d.level == "error"], ["MOD004"]
        )

    def test_include_tasks_apply_mapping_remains_unverified(self) -> None:
        result = self.check("""- ansible.builtin.include_tasks:
    file: shared.yml
    apply: {become: true, tags: [maintenance]}
""")
        self.assertFalse([d for d in result.diagnostics if d.level == "error"])
        self.assertTrue(
            any(d.rule == "MOD007" and "(apply)" in d.message for d in result.diagnostics)
        )
        for invalid in ("text", "[become]", "true"):
            with self.subTest(invalid=invalid):
                result = self.check(
                    "- ansible.builtin.include_tasks: {file: shared.yml, apply: "
                    + invalid
                    + "}"
                )
                self.assertEqual(
                    [d.rule for d in result.diagnostics if d.level == "error"], ["MOD004"]
                )

    def test_literal_errors(self) -> None:
        for spec, rule in [
            ("stat: {path: /a, name: /b}", "MOD006"),
            ("stat: {path: /a, follow: wrong}", "MOD004"),
            ("stat: {checksum_algo: sha256}", "MOD003"),
            ("stat: {dest: /a, checksum: wrong}", "MOD005"),
            ("command: {cmd: echo, argv: [echo]}", "MOD008"),
            ("command: {argv: []}", "MOD008"),
            ("command: {argv: echo}", "MOD004"),
            ("command: {argv: [{arg: wrong}]}", "MOD004"),
            ("command: {free_form: echo}", "MOD002"),
            ("iptables: {tcp_flags: {flags: [{}]}}", "MOD004"),
            ("iptables: {tcp_flags: {other: []}}", "MOD002"),
            ("wait_for: {timeout: wrong}", "MOD004"),
            ("file: {path: '{{ target }}', state: wrong}", "MOD005"),
        ]:
            with self.subTest(spec=spec):
                result = self.check("- ansible.builtin." + spec)
                self.assertEqual(
                    [d.rule for d in result.diagnostics if d.level == "error"], [rule]
                )

    def test_unresolved_and_context(self) -> None:
        graph = self.check("""- stat: {}
- example.vendor.stat: {}
- ansible.builtin.unlisted: {}
- ansible.builtin.stat:
  args: "{{ options }}"
- ansible.builtin.stat: {path: /tmp, follow: "{{ flag }}"}
  when: enabled
- ansible.builtin.command: {argv: "{{ items }}"}
- ansible.builtin.stat: {}
  module_defaults:
    ansible.builtin.stat: {path: /tmp}
""")
        self.assertTrue(
            all(d.level == "unverified" for d in graph.diagnostics), graph.diagnostics
        )
        self.assertEqual(
            [d.span.line for d in graph.diagnostics if d.rule == "MOD001"], [1, 2, 3]
        )
        self.assertEqual(
            {d.rule for d in graph.diagnostics}, {"MOD001", "MOD007", "TASK002", "TASK003"}
        )
        self.assertEqual(graph.artifacts[0].tasks[4].context[0].keyword, "when")

    def test_defaults_cross_imports_without_reparsing(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "site.yml").write_text("""- hosts: localhost
  module_defaults:
    ansible.builtin.stat: {path: /tmp}
  tasks:
    - ansible.builtin.import_tasks: middle.yml
""")
            (root / "middle.yml").write_text("- ansible.builtin.import_tasks: leaf.yml")
            (root / "leaf.yml").write_text("- ansible.builtin.stat: {}")
            with patch.object(adapter, "_load", wraps=adapter._load) as parse:
                graph = validate(scan(root), catalog.catalog())
                self.assertEqual(parse.call_count, 3)
            self.assertEqual([d.rule for d in graph.diagnostics], ["MOD007", "TASK003"])

    def test_installed_cli_ignores_local_plugins(self) -> None:
        with TemporaryDirectory() as tmp:
            root = Path(tmp)
            marker = root / "executed"
            config = root / "ansible.cfg"
            config.write_text("[defaults]\nlibrary=library\naction_plugins=action_plugins\n")
            for directory in (
                "library",
                "action_plugins",
                "collections/ansible_collections/ansible/builtin/plugins/modules",
            ):
                folder = root / directory
                folder.mkdir(parents=True)
                (folder / "stat.py").write_text(
                    f"from pathlib import Path\nPath({str(marker)!r}).touch()\n"
                )
            (root / "invalid.yml").write_bytes((FIXTURE / "invalid.yml").read_bytes())
            env = {
                **os.environ,
                "ANSIBLE_CONFIG": str(config),
                "ANSIBLE_LIBRARY": str(root / "library"),
                "ANSIBLE_COLLECTIONS_PATH": str(root / "collections"),
            }
            before = sorted(root.rglob("*"))
            result = subprocess.run(
                ["ansibler", "check", "-j"], cwd=root, env=env, capture_output=True, text=True
            )
            self.assertEqual(result.returncode, 1, result)
            self.assertNotIn("sensitive", result.stdout + result.stderr)
            self.assertFalse(marker.exists())
            self.assertEqual(sorted(root.rglob("*")), before)
            self.assertEqual(
                [
                    (d["rule"], d["span"]["line"])
                    for d in json.loads(result.stdout)["diagnostics"]
                ],
                [("MOD002", 3), ("MOD003", 4), ("MOD005", 5), ("MOD004", 6)],
            )
