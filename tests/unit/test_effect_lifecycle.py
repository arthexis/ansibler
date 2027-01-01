"""Controller policy and consumer inputs stay separate in the synthetic lifecycle."""

import hashlib
import json
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from ansibler.declaration import decode
from ansibler.effects import Effect, InvalidEffect, Pin, Resource
from ansibler.graph import scan
from ansibler.lifecycle import Authority, Evidence, Step, analyze
from ansibler.model import Graph
from ansibler.policy import check

ROOT = Path(__file__).resolve().parents[1] / "fixtures/effects"
PIN = Pin(
    "example.lab.store",
    "1.2.0",
    "edc5825b9423e42ab761331cf3eae1e3db707fdcdfd648483612352107cada5f",
)
RAW = (ROOT / "collection.json").read_bytes()
REFS = (ROOT / "references.json").read_bytes()
OBSERVE = json.dumps({"schema": 1, "references": json.loads(REFS)["references"][:1]}).encode()
PRE, CUT, POST = "hooks/before.yml", "hooks/change.yml", "hooks/after.yml"
SELECTION = {PRE: OBSERVE, CUT: REFS, POST: OBSERVE}
TASKS = (ROOT / "direct.yml").read_text()
INSPECT = "".join(TASKS.splitlines(keepends=True)[:3])


def fixture(
    version: int = 2, post: str = INSPECT, target: str = "ledger", implicit: bool = False
) -> tuple[Authority, Graph]:
    data = dict(
        version=version,
        provider="sample",
        revision="two",
        services={"worker": {"needs": []}, "api": {"needs": ["worker"]}},
        stores={
            "ledger": {"owner": "api", "writers": ["worker"]},
            "second": {"owner": "api", "writers": ["worker"]},
        },
        migrations={},
        entrypoints=[],
        hooks={"pre_cut": [PRE], "cut": [CUT], "post_cut": [POST]},
    )
    if implicit:
        data.update(
            migrations={
                "ledger": {
                    "source": 1,
                    "target": 2,
                    "gates": ["fence", "quiesce", "backup", "verify", "rollback_ready"],
                }
            },
            hooks={"pre_cut": [PRE], "cut": [], "post_cut": [POST]},
        )
    if version >= 2:
        data.update(
            authority={"profile": "lab", "paths": {"ledger": "db", "second": "other"}},
            timers={"tick": {"service": "worker"}, "unused": {"service": "api"}},
        )
    if version == 3:
        data.update(
            sockets={
                "worker": {"service": "worker", "accept": True},
                "api": {"service": "api", "accept": False},
            }
        )
    baseline = Step(PRE, PIN, "inspect", Resource.STORE, "ledger", Effect.OBSERVE)
    authority = Authority(
        decode(data),
        (
            baseline,
            replace(baseline, hook=CUT),
            replace(baseline, hook=CUT, operation="update", effect=Effect.WRITE),
            replace(baseline, hook=POST),
        ),
    )
    cut = CUT
    if implicit:
        cut = authority.release.migrations[0].hook
        pre, inspect, update, after = authority.steps
        authority = replace(
            authority, steps=(pre, after, replace(inspect, hook=cut), replace(update, hook=cut))
        )
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "hooks").mkdir()
        (root / cut).parent.mkdir(parents=True, exist_ok=True)
        (root / "release.yml").write_text(json.dumps(data))
        for path, text in ((PRE, INSPECT), (cut, TASKS), (POST, post)):
            (root / path).write_text(text.replace("ledger", target))
        return authority, scan(root)


class LifecycleTests(unittest.TestCase):
    def test_policy_and_outstanding_evidence(self) -> None:
        for version in (1, 2, 3):
            with (
                self.subTest(version=version),
                patch("subprocess.Popen", side_effect=AssertionError),
            ):
                authority, graph = fixture(version)
                result = analyze(graph, authority, {PIN: RAW}, SELECTION)
                self.assertEqual(result.policy_graph, check(graph))
                self.assertIn("PHASE002", {d.rule for d in result.policy_graph.diagnostics})
                (item,) = result.pending
                self.assertEqual(item.store, authority.release.stores[0])
                self.assertEqual(
                    [t.name for t in item.timers], ["tick"] if version >= 2 else []
                )
                self.assertEqual(
                    [s.name for s in item.sockets], ["worker"] if version == 3 else []
                )
                expected = (Evidence.READBACK, Evidence.RECOVERY)
                self.assertEqual(
                    item.outstanding,
                    (*expected, Evidence.SOCKET_QUIESCENCE) if version == 3 else expected,
                )
                if version == 3:
                    self.assertIn("DEP006", {d.rule for d in result.policy_graph.diagnostics})
                self.assertEqual(
                    (item.before.phase, item.write.phase, item.after.phase),
                    ("pre_cut", "cut", "post_cut"),
                )

    def test_release_and_reference_coverage(self) -> None:
        authority, graph = fixture()
        other = replace(authority, release=replace(authority.release, revision="other"))
        for policy, refs in (
            (other, SELECTION),
            (authority, {CUT: REFS}),
            (authority, {**SELECTION, "extra": REFS}),
        ):
            with self.assertRaisesRegex(InvalidEffect, "LIFE001"):
                analyze(graph, policy, {PIN: RAW}, refs)

    def test_descriptor_and_step_binding(self) -> None:
        authority, graph = fixture()
        with self.assertRaisesRegex(InvalidEffect, "EFFECT002"):
            analyze(graph, authority, {PIN: RAW + b" "}, SELECTION)
        with self.assertRaisesRegex(InvalidEffect, "LIFE002"):
            analyze(
                graph, replace(authority, steps=authority.steps[::-1]), {PIN: RAW}, SELECTION
            )

    def test_readback_must_match_even_if_selected(self) -> None:
        authority, graph = fixture(post=INSPECT.replace("ledger", "second"))
        with self.assertRaisesRegex(InvalidEffect, "LIFE002"):
            analyze(graph, authority, {PIN: RAW}, SELECTION)
        steps = (*authority.steps[:-1], replace(authority.steps[-1], target="second"))
        with self.assertRaisesRegex(InvalidEffect, "LIFE003"):
            analyze(graph, replace(authority, steps=steps), {PIN: RAW}, SELECTION)

    def test_dynamic_context_never_proves_readback(self) -> None:
        authority, graph = fixture(post=INSPECT + "  when: enabled\n")
        before = check(graph)
        with self.assertRaisesRegex(InvalidEffect, "EFFECT004"):
            analyze(graph, authority, {PIN: RAW}, SELECTION)
        self.assertIn("PHASE003", {d.rule for d in before.diagnostics})
        self.assertEqual(check(graph), before)

    def test_service_and_timer_scopes(self) -> None:
        for kind, target in ((Resource.SERVICE, "worker"), (Resource.TIMER, "tick")):
            with self.subTest(kind=kind):
                descriptor = json.loads(RAW)
                for op in descriptor["operations"]:
                    op["resource"] = kind.value
                raw = json.dumps(descriptor).encode()
                pin = replace(PIN, sha256=hashlib.sha256(raw).hexdigest())
                refs = {
                    k: v.replace(PIN.sha256.encode(), pin.sha256.encode())
                    for k, v in SELECTION.items()
                }
                authority, graph = fixture(target=target)
                steps = tuple(
                    replace(s, pin=pin, kind=kind, target=target) for s in authority.steps
                )
                policy = replace(authority, steps=steps)
                result = analyze(graph, policy, {pin: raw}, refs)
                self.assertEqual(result.pending[0].write.target, target)
                self.assertIsNone(result.pending[0].store)
                with self.assertRaisesRegex(InvalidEffect, "EFFECT005"):
                    analyze(fixture()[1], policy, {pin: raw}, refs)

    def test_backup_resolves_store_and_socket_obligations(self) -> None:
        descriptor = json.loads(RAW)
        for op in descriptor["operations"]:
            op["resource"] = "backup"
            if op["effect"] == "write":
                op["requires"] = ["fenced", "quiesced"]
        raw = json.dumps(descriptor).encode()
        pin = replace(PIN, sha256=hashlib.sha256(raw).hexdigest())
        refs = {
            k: v.replace(PIN.sha256.encode(), pin.sha256.encode()) for k, v in SELECTION.items()
        }
        authority, graph = fixture(version=3)
        policy = replace(
            authority,
            steps=tuple(replace(s, pin=pin, kind=Resource.BACKUP) for s in authority.steps),
        )
        result = analyze(graph, policy, {pin: raw}, refs)
        item = result.pending[0]
        self.assertEqual(item.store, authority.release.stores[0])
        self.assertEqual([t.name for t in item.timers], ["tick"])
        self.assertEqual([s.name for s in item.sockets], ["worker"])
        self.assertIn(Evidence.SOCKET_QUIESCENCE, item.outstanding)

    def test_implicit_cut_after_readback_is_unsupported(self) -> None:
        for version in (1, 2):
            with self.subTest(version=version):
                authority, graph = fixture(version=version, implicit=True)
                release = authority.release
                self.assertEqual(
                    [h.phase for h in release.hooks], ["pre_cut", "post_cut", "cut"]
                )
                refs = {PRE: OBSERVE, POST: OBSERVE, release.migrations[0].hook: REFS}
                before = check(graph)
                with self.assertRaisesRegex(InvalidEffect, "LIFE004"):
                    analyze(graph, authority, {PIN: RAW}, refs)
                self.assertEqual(check(graph), before)
