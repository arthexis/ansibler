import json
import shutil
from unittest.mock import patch

from ansibler.declaration import Release
from ansibler.graph import scan
from ansibler.policy import check
from tests.policy_fixture import PolicyFixture


class PolicyTests(PolicyFixture):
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
            with self.subTest(action=action):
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

    def test_empty_play_keeps_dynamic_context(self) -> None:
        self.pre.write_text("- hosts: localhost\n  vars_files: ['{{ source }}']\n  tasks: []")
        self.assertIn("PHASE003", self.errors())

    def test_shared_task_decoded_once_across_three_phases(self) -> None:
        for hook in (self.pre, self.root / "hooks/health.yml"):
            hook.write_text("- ansible.builtin.import_tasks: switch.yml")
        graph = scan(self.root)
        with patch("ansibler.policy.json.loads", wraps=json.loads) as decode:
            result = check(graph)
        self.assertEqual(decode.call_count, sum(len(a.tasks) for a in graph.artifacts))
        writes = [d.span.path for d in result.diagnostics if d.rule == "PHASE001"]
        self.assertEqual(writes, ["hooks/switch.yml"])

    def test_direct_bindings_only(self) -> None:
        for value, expected in [
            ("{local: {ansible_host: demo, services: {}}}", set()),
            (
                "[{local: demo}, {ansible_host: demo, services: {}}]",
                {"NODE001", "PHASE003", "DEC002"},
            ),
        ]:
            with self.subTest(value=value):
                self.pre.write_text(f"- hosts: localhost\n  vars: {value}\n  tasks: []")
                self.assertEqual(self.errors(), expected)

    def test_unreachable_task_still_checks_arguments(self) -> None:
        (self.root / "unused.yml").write_text("- ansible.builtin.copy: {src: a, content: b}")
        self.assertEqual(self.errors(), {"ARG001", "SCOPE002"})
