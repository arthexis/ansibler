import json
import shutil
import subprocess
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from ansibler.declaration import Release
from ansibler.graph import scan
from ansibler.policy import check

FIXTURE = Path(__file__).resolve().parents[1] / "fixtures/deployment"
NEGATIVE = FIXTURE.parent / "unsafe-preflight.yml"


class PolicyTests(unittest.TestCase):
    def setUp(self) -> None:
        work = TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = shutil.copytree(FIXTURE, Path(work.name) / "example")
        self.release = self.root / "release.yml"
        self.pre = self.root / "hooks/inspect.yml"
        self.cut = self.root / "hooks/switch.yml"

    def errors(self) -> set[str]:
        return {d.rule for d in check(scan(self.root)).diagnostics if d.level == "error"}

    def test_graph(self) -> None:
        graph = check(scan(self.root))
        self.assertEqual([d.rule for d in graph.diagnostics], ["DB004"])
        release = next(a.declaration for a in graph.artifacts if a.kind == "declaration")
        assert isinstance(release, Release)
        self.assertEqual(release.stores[0].writers, ("api", "worker"))
        self.assertEqual(release.migrations[0].hook, release.hooks[-1].path)
        self.assertEqual(release.hooks[-1].phase, "cut")

    def test_declaration(self) -> None:
        original = self.release.read_text()
        for before, after, rule in [
            ("version: 1", "version: true", "DEC001"),
            ("version: 1", "version: 2", "DEC001"),
            ("provider: sample", "provider: sample\nnode: demo", "DEC001"),
            ("needs: [worker]", "needs: [missing]", "DEP001"),
            ("needs: []", "needs: [api]", "DEP002"),
            ("owner: api", "owner: missing", "DB001"),
            ("[api, worker]", "[]", "DB001"),
            ("[api, worker]", "[api, missing]", "DB001"),
            ("[api, worker]", "[api, api]", "DEC002"),
            ("target: 2", "target: 1", "DB002"),
            ("backup, ", "", "DB003"),
            ("hooks/inspect.yml", "../inspect.yml", "SCOPE001"),
            ("hooks/health.yml", "hooks/inspect.yml", "DEC002"),
            ("current/bin/sample", "releases/r2/bin/sample", "PATH002"),
            ("previous/bin/sample", "previous/bin/sample-abc1234", "PATH002"),
        ]:
            with self.subTest(after=after):
                self.release.write_text(original.replace(before, after))
                self.assertIn(rule, self.errors())

    def test_duplicate_policy(self) -> None:
        shutil.copy(self.release, self.root / "release.yaml")
        self.assertIn("DEC002", self.errors())

    def test_shadow_policy(self) -> None:
        folder = self.root / "group_vars"
        folder.mkdir()
        (folder / "all.yml").write_text("services: [worker]")
        self.assertIn("DEC002", self.errors())

    def test_scopes(self) -> None:
        self.cut.write_text(
            "- ansible.builtin.systemd_service: {name: foreign, state: started}"
        )
        self.assertIn("SCOPE003", self.errors())
        self.cut.write_text(
            "- ansible.builtin.copy: {content: data, dest: /srv/sample/staging/../other}"
        )
        self.assertIn("SCOPE003", self.errors())
        self.cut.unlink()
        self.assertIn("SCOPE001", self.errors())
        self.pre.rename(self.root / "orphan.yml")
        self.assertIn("SCOPE002", self.errors())

    def test_shared_import_and_migration_scope(self) -> None:
        self.pre.write_text("- ansible.builtin.import_tasks: switch.yml")
        self.assertIn("PHASE001", self.errors())
        self.pre.write_text("- ansible.builtin.import_tasks: ../migrations/r2/primary/main.yml")
        self.assertIn("PHASE004", self.errors())

    def test_unknown_effects(self) -> None:
        for action in [
            "ansible.builtin.shell: 'SELECT 1'",
            "stat: {path: /tmp}",
            "ansible.builtin.include_tasks: inspect.yml",
            "third.party.probe: {}",
            "ansible.builtin.stat: {path: '{{ path }}'}",
        ]:
            self.pre.write_text("- " + action)
            self.assertIn("PHASE002", self.errors())

    def test_node_and_post_cut(self) -> None:
        (
            self.root / "hooks/health.yml"
        ).write_text("""- ansible.builtin.copy: {content: data, dest: /srv/sample/staging/item}
  when: inventory_hostname == 'sample-123'
  changed_when: false
""")
        self.assertTrue({"NODE001", "PHASE001", "PHASE003"} <= self.errors())

    def test_arguments(self) -> None:
        self.cut.write_text("""- ansible.builtin.copy: {src: local, content: data, dest: /srv/sample/staging/item}
- ansible.builtin.systemd_service: {state: started}
""")
        self.assertTrue({"ARG001", "ARG002"} <= self.errors())
        self.cut.write_text("- ansible.builtin.systemd_service: {daemon_reload: true}")
        self.assertEqual(self.errors(), set())

    def test_installed_preflight(self) -> None:
        shutil.copy(NEGATIVE, self.pre)
        cmd = ["ansibler", "check", str(self.root), "-j"]
        result = subprocess.run(cmd, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result)
        diagnostics = json.loads(result.stdout)["diagnostics"]
        self.assertEqual(
            [d["span"]["line"] for d in diagnostics if d["rule"] == "PHASE005"], [3, 6]
        )
        self.assertTrue(
            {"MOD001", "PHASE001", "PHASE002", "PHASE003"} <= {d["rule"] for d in diagnostics}
        )
        self.assertEqual(
            result.stdout, subprocess.run(cmd, capture_output=True, text=True).stdout
        )

    def test_installed_closed_phase_context(self) -> None:
        # No migration and no DB004 warning to mask an otherwise clean result.
        text = self.release.read_text()
        self.release.write_text(
            text[: text.index("migrations:")]
            + "migrations: {}\n"
            + text[text.index("entrypoints:") :]
        )
        (self.root / "migrations/r2/primary/main.yml").unlink()
        for attribute, unit, rule in [
            ("collections: [example.demo]", "daemon_reload: true", None),
            ("", "daemon_reexec: true", "SCOPE004"),
            ("", "daemon-reexec: true", "SCOPE004"),
            ("", "name: api, state: started, scope: user", "SCOPE004"),
            ("", "name: api, state: started, scope: global", "SCOPE004"),
            ("", "name: api, state: started, scope: system", None),
            ("vars_files: ['{{ source }}']", "daemon_reload: true", "PHASE003"),
            ("vars_prompt: [{name: answer}]", "daemon_reload: true", "PHASE003"),
            ("vars: {ansible_connection: local}", "daemon_reload: true", "PHASE003"),
            (
                "vars: {ansible_python_interpreter: /tmp/example}",
                "daemon_reload: true",
                "PHASE003",
            ),
            ("vars: {ansible_port: 2222}", "daemon_reload: true", "PHASE003"),
            (
                "vars: [{local_label: demo}, {ansible_port: 2222}]",
                "daemon_reload: true",
                "PHASE003",
            ),
            ("vars: [{ansible_connection: local}]", "daemon_reload: true", "PHASE003"),
            (
                "vars: [{ansible_python_interpreter: /tmp/example}]",
                "daemon_reload: true",
                "PHASE003",
            ),
            ("vars: {ansible_future_setting: demo}", "daemon_reload: true", "PHASE003"),
            ("vars: {local_label: demo}", "daemon_reload: true", None),
            ("vars: [{local_label: demo}, {app_port: 2222}]", "daemon_reload: true", None),
            ("vars: [{services: {}}]", "daemon_reload: true", "DEC002"),
            ("vars: {ansible_host: fixednode}", "daemon_reload: true", "NODE001"),
            ("vars: [{ansible_host: fixednode}]", "daemon_reload: true", "NODE001"),
            ("vars: {nested: {x: '{{ value }}'}}", "daemon_reload: true", "PHASE003"),
            ("gather_facts: '{{ enabled }}'", "daemon_reload: true", "PHASE003"),
            ("fact_path: /tmp/facts", "daemon_reload: true", "PHASE003"),
        ]:
            with self.subTest(attribute=attribute, unit=unit):
                self.pre.write_text(
                    f"- hosts: localhost\n  {attribute}\n  tasks:\n    - ansible.builtin.ping: {{}}\n"
                )
                self.cut.write_text(f"- ansible.builtin.systemd_service: {{{unit}}}\n")
                result = subprocess.run(
                    ["ansibler", "check", str(self.root), "-j"], capture_output=True, text=True
                )
                self.assertEqual(result.returncode, int(rule is not None), result)
                items = json.loads(result.stdout)["diagnostics"]
                self.assertNotIn("DB004", [d["rule"] for d in items])
                if rule:
                    self.assertIn(
                        rule, [d["rule"] for d in items if d["level"] == "error"], items
                    )
                else:
                    self.assertEqual(items, [])

    def test_empty_play_keeps_dynamic_context(self) -> None:
        self.pre.write_text("- hosts: localhost\n  vars_files: ['{{ source }}']\n  tasks: []")
        self.assertIn("PHASE003", self.errors())
