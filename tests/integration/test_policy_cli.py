"""Exercise the installed CLI and its isolated parser process."""

import json
import shutil
import subprocess

from tests.policy_fixture import FIXTURE, PolicyFixture

NEGATIVE = FIXTURE.parent / "unsafe-preflight.yml"


class InstalledPolicyTests(PolicyFixture):
    def invoke(self, expected: int) -> subprocess.CompletedProcess[str]:
        result = subprocess.run(
            ["ansibler", "check", str(self.root), "-j"], capture_output=True, text=True
        )
        self.assertEqual(result.returncode, expected, result)
        return result

    def test_installed_preflight(self) -> None:
        shutil.copy(NEGATIVE, self.pre)
        result = self.invoke(1)
        diagnostics = json.loads(result.stdout)["diagnostics"]
        self.assertEqual(
            [d["span"]["line"] for d in diagnostics if d["rule"] == "PHASE005"], [3, 6]
        )
        self.assertTrue(
            {"MOD001", "PHASE001", "PHASE002", "PHASE003"} <= {d["rule"] for d in diagnostics}
        )
        self.assertEqual(result.stdout, self.invoke(1).stdout)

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
                result = self.invoke(int(rule is not None))
                items = json.loads(result.stdout)["diagnostics"]
                self.assertNotIn("DB004", [d["rule"] for d in items])
                if rule:
                    self.assertIn(
                        rule, [d["rule"] for d in items if d["level"] == "error"], items
                    )
                else:
                    self.assertEqual(items, [])
