"""Synthetic data only, with no installed plugin or command execution."""

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from ansibler.effects import Condition, Effect, InvalidEffect, Pin, describe, reviewed
from ansibler.graph import scan
from ansibler.model import Graph
from ansibler.policy import check

ROOT = Path(__file__).resolve().parents[1] / "fixtures/effects"
RAW = (ROOT / "collection.json").read_bytes()
REFS = (ROOT / "references.json").read_bytes()
TASKS = (ROOT / "direct.yml").read_text()
PIN = Pin(
    "example.lab.store",
    "1.2.0",
    "edc5825b9423e42ab761331cf3eae1e3db707fdcdfd648483612352107cada5f",
)
HOOK = "hooks/direct.yml"


class EffectTests(unittest.TestCase):
    def graph(self, text: str = TASKS, version: int = 2, phase: str = "cut") -> Graph:
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / "hooks").mkdir()
            (root / HOOK).write_text(text)
            data = dict(
                version=version,
                provider="lab",
                revision="one",
                services={"api": {"needs": []}},
                stores={
                    "ledger": {"owner": "api", "writers": ["api"]},
                    "other": {"owner": "api", "writers": ["api"]},
                },
                migrations={},
                entrypoints=[],
                hooks={
                    name: [HOOK] if phase == name else []
                    for name in ("pre_cut", "cut", "post_cut")
                },
            )
            if version == 2:
                data.update(
                    authority={"profile": "lab", "paths": {"ledger": "db", "other": "second"}},
                    timers={"tick": {"service": "api"}},
                )
            (root / "release.yml").write_text(json.dumps(data))
            return scan(root)

    def test_descriptions_never_grant_phase_approval(self) -> None:
        for version in (1, 2):
            with (
                self.subTest(version=version),
                patch("subprocess.Popen", side_effect=AssertionError),
            ):
                graph = self.graph(version=version)
                before = check(graph)
                observations = describe(graph, HOOK, REFS, reviewed(PIN, RAW))
                self.assertEqual(
                    [x.contract.effect for x in observations], [Effect.OBSERVE, Effect.WRITE]
                )
                self.assertEqual(
                    observations[1].contract.requires,
                    (Condition.FENCED, Condition.QUIESCED, Condition.BACKUP),
                )
                self.assertEqual(observations[1].span.line, 4)
                self.assertEqual(check(graph), before)
                self.assertIn("PHASE002", {d.rule for d in before.diagnostics})

    def test_pins_and_duplicate_keys(self) -> None:
        for raw, pin in [
            (RAW + b" ", PIN),
            (RAW, replace(PIN, version="1.2.1")),
            (RAW, replace(PIN, fqcn="x.y.z")),
        ]:
            with self.assertRaisesRegex(InvalidEffect, "EFFECT002"):
                reviewed(pin, raw)
        for raw in (
            b'{"schema":1,"schema":1}',
            RAW.replace(b'"schema": 1', b'"schema": true'),
            b"{}",
            b"x" * 65537,
        ):
            with self.assertRaises(InvalidEffect):
                reviewed(replace(PIN, sha256=hashlib.sha256(raw).hexdigest()), raw)

    def test_closed_descriptor(self) -> None:
        for field, value in [
            ("name", "inspect"),
            ("effect", "shell"),
            ("resource", "other"),
            ("phases", ["pre_cut"]),
            ("phases", ["cut", "cut"]),
            ("requires", ["fenced"]),
            ("requires", ["unknown"]),
            ("after", ["absent"]),
            ("after", ["update"]),
            ("script", "private-value"),
        ]:
            with self.subTest(field=field, value=value):
                doc = json.loads(RAW)
                doc["operations"][1][field] = value
                raw = json.dumps(doc).encode()
                with self.assertRaises(InvalidEffect) as err:
                    reviewed(replace(PIN, sha256=hashlib.sha256(raw).hexdigest()), raw)
                self.assertNotIn("private-value", str(err.exception))

    def test_references_cannot_supply_contracts(self) -> None:
        graph = self.graph()
        catalog = reviewed(PIN, RAW)
        for bad in ((), catalog + catalog, catalog[:1]):
            with self.assertRaisesRegex(InvalidEffect, "EFFECT003"):
                describe(graph, HOOK, REFS, bad)
        for field, value in [
            ("operation", "inspect"),
            ("operation", "absent"),
            ("version", "latest"),
            ("sha256", "a" * 64),
            ("effect", "observe"),
            ("fqcn", "store"),
        ]:
            with self.subTest(field=field):
                doc = json.loads(REFS)
                doc["references"][1][field] = value
                with self.assertRaises(InvalidEffect):
                    describe(graph, HOOK, json.dumps(doc).encode(), catalog)

    def test_task_context_and_dependencies(self) -> None:
        catalog = reviewed(PIN, RAW)
        for text in (
            TASKS.replace("operation: inspect", ""),
            TASKS.replace("inspect", "missing"),
            TASKS.replace("example.lab.store", "store"),
            TASKS.replace("ledger", "api"),
            TASKS.replace("ledger", "other", 1),
            TASKS.replace("operation: inspect", "operation: true"),
            TASKS + TASKS,
            TASKS + "  when: enabled\n",
            TASKS.replace("ledger", '\'{{ lookup("pipe", "private-value") }}\''),
        ):
            with self.subTest(text=text), patch("subprocess.Popen", side_effect=AssertionError):
                graph = self.graph(text)
                with self.assertRaises(InvalidEffect) as err:
                    describe(graph, HOOK, REFS, catalog)
                self.assertNotIn("private-value", str(err.exception))
                if "when:" in text:
                    self.assertIn("PHASE003", {d.rule for d in check(graph).diagnostics})
        for phase in ("pre_cut", "post_cut"):
            with self.assertRaisesRegex(InvalidEffect, "EFFECT004"):
                describe(self.graph(phase=phase), HOOK, REFS, catalog)

    def test_typed_resource_namespaces(self) -> None:
        for kind, name in (("timer", "tick"), ("service", "api")):
            data = json.loads(RAW)
            for op in data["operations"]:
                op["resource"] = kind
            raw = json.dumps(data).encode()
            pin = replace(PIN, sha256=hashlib.sha256(raw).hexdigest())
            refs = REFS.replace(PIN.sha256.encode(), pin.sha256.encode())
            catalog = reviewed(pin, raw)
            graph = self.graph(TASKS.replace("ledger", name))
            observed = describe(graph, HOOK, refs, catalog)
            self.assertEqual(observed[0].target, name)
            with self.assertRaisesRegex(InvalidEffect, "EFFECT005"):
                describe(self.graph(), HOOK, refs, catalog)
            if kind == "timer":
                with self.assertRaisesRegex(InvalidEffect, "EFFECT005"):
                    describe(
                        self.graph(TASKS.replace("ledger", name), version=1),
                        HOOK,
                        refs,
                        catalog,
                    )

    def test_no_effects_from_imported_or_shadowed_context(self) -> None:
        from ansibler.model import Edge, Span

        graph = self.graph()
        first, *rest = graph.artifacts
        for change in (
            replace(first, shadow_policy=True),
            replace(
                first, edges=(Edge(Span("caller.yml", 1, 1, 2), "import_tasks", HOOK, ()),)
            ),
        ):
            with self.assertRaisesRegex(InvalidEffect, "EFFECT004"):
                describe(
                    replace(graph, artifacts=(change, *rest)), HOOK, REFS, reviewed(PIN, RAW)
                )
