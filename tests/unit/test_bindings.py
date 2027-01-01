"""Synthetic controller policy, independent inputs and inert package bytes."""

import hashlib
import json
import tempfile
import unittest
from dataclasses import asdict, replace
from pathlib import Path
from unittest.mock import patch

from ansibler.bindings import (
    Argument,
    Binding,
    Kind,
    Package,
    Policy,
    Reference,
    Source,
    compare_bound,
)
from ansibler.declaration import decode
from ansibler.effects import Effect, InvalidEffect, Pin, Resource
from ansibler.graph import scan
from ansibler.lifecycle import Analysis, Step
from ansibler.model import Graph
from ansibler.policy import check


def digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


RAW = (Path(__file__).parents[1] / "fixtures/effects/collection.json").read_bytes()
SECOND = RAW.replace(b"example.lab.store", b"example.lab.catalog")
DB = Pin("example.lab.store", "1.2.0", digest(RAW))
CAT = Pin("example.lab.catalog", "1.2.0", digest(SECOND))
DESCRIPTORS = {DB: RAW, CAT: SECOND}
FILES = {DB: (b"release", b"db"), CAT: (b"release", b"catalog")}
PRE, MIG, CUT, POST = (
    "hooks/pre.yml",
    "migrations/two/ledger/main.yml",
    "hooks/change.yml",
    "hooks/post.yml",
)
DATA = dict(
    version=2,
    provider="sample",
    revision="two",
    services={"worker": {"needs": []}},
    stores={k: {"owner": "worker", "writers": ["worker"]} for k in ("ledger", "other")},
    timers={},
    authority={"profile": "lab", "paths": {"ledger": "local", "other": "second"}},
    migrations={
        "ledger": {
            "source": 11,
            "target": 14,
            "gates": ["fence", "quiesce", "backup", "verify", "rollback_ready"],
        }
    },
    hooks={"pre_cut": [PRE], "cut": [CUT], "post_cut": [POST]},
    entrypoints=[],
)
BACKUP = "d" * 64


def observe(path: str, pin: Pin) -> Binding:
    return Binding(Step(path, pin, "inspect", Resource.STORE, "ledger", Effect.OBSERVE), ())


def write(path: str, pin: Pin, *args: Argument) -> Binding:
    return Binding(Step(path, pin, "update", Resource.STORE, "ledger", Effect.WRITE), args)


UPGRADE = write(
    MIG,
    DB,
    Argument("source", Kind.COUNT, 11),
    Argument("target", Kind.COUNT, 14),
    Argument("backup", Kind.DIGEST, Reference("snapshot", digest(json.dumps(BACKUP).encode()))),
)
REGISTER = write(
    CUT,
    CAT,
    Argument("generation", Kind.COUNT, 1),
    Argument("intent", Kind.TOKEN, "present"),
    Argument("enabled", Kind.FLAG, True),
)
POLICY = Policy(
    decode(DATA),
    "run_1",
    tuple((p, Package(digest(r), digest(m))) for p, (r, m) in FILES.items()),
    (
        observe(PRE, DB),
        observe(PRE, CAT),
        observe(MIG, DB),
        UPGRADE,
        observe(CUT, CAT),
        REGISTER,
        observe(POST, DB),
        observe(POST, CAT),
    ),
)
SOURCE = Source("run_1", "two", UPGRADE.step, "backup", "snapshot", BACKUP)


def refs(*pairs: tuple[Pin, str]) -> bytes:
    return json.dumps(
        {"schema": 1, "references": [dict(asdict(p), operation=n) for p, n in pairs]}
    ).encode()


READ = refs((DB, "inspect"), (CAT, "inspect"))
REFS = {
    PRE: READ,
    POST: READ,
    MIG: refs((DB, "inspect"), (DB, "update")),
    CUT: refs((CAT, "inspect"), (CAT, "update")),
}

BASE = """- example.lab.store: {operation: inspect, resource: ledger}
- example.lab.catalog: {operation: inspect, resource: ledger}
"""
CHANGE = """- example.lab.catalog: {operation: inspect, resource: ledger}
- example.lab.catalog:
    operation: update
    resource: ledger
    generation: 1
    intent: present
    enabled: true
"""
MIGRATE = """- example.lab.store: {operation: inspect, resource: ledger}
- example.lab.store:
    operation: update
    resource: ledger
    source: 11
    target: 14
    backup: {ref: snapshot}
"""


def scan_fixture(change: str = CHANGE, migration: str = MIGRATE, post: str = BASE) -> Graph:
    with tempfile.TemporaryDirectory() as tmp:
        root = Path(tmp)
        (root / "release.yml").write_text(json.dumps(DATA))
        for name, text in ((PRE, BASE), (MIG, migration), (CUT, change), (POST, post)):
            (root / name).parent.mkdir(parents=True, exist_ok=True)
            (root / name).write_text(text)
        return scan(root)


def run_bound(
    graph: Graph, policy: Policy = POLICY, sources: tuple[Source, ...] = (SOURCE,)
) -> Analysis:
    return compare_bound(graph, policy, FILES, DESCRIPTORS, REFS, sources)


class BoundTests(unittest.TestCase):
    def test_effective_order_and_original_diagnostics(self) -> None:
        with patch("subprocess.Popen", side_effect=AssertionError):
            graph = scan_fixture()
            result = run_bound(graph)
        self.assertEqual(
            [o.span.path for o in result.observations],
            [PRE, PRE, MIG, MIG, CUT, CUT, POST, POST],
        )
        self.assertEqual([o.write.contract.pin for o in result.pending], [DB, CAT])
        self.assertTrue(
            all(o.after.span.path == POST and o.outstanding for o in result.pending)
        )
        self.assertEqual(result.policy_graph, check(graph))
        self.assertIn("PHASE002", {d.rule for d in result.policy_graph.diagnostics})
        self.assertNotIn(BACKUP, repr(result))

    def test_no_coercion_or_arguments_outside_contract(self) -> None:
        for key, value in (
            ("generation: 1", "generation: true"),
            ("generation: 1", "generation: '1'"),
            ("enabled: true", "enabled: 1"),
            ("intent: present", "intent: absent"),
            ("intent: present", ""),
            ("enabled: true", "argv: [anything]"),
            ("example.lab.catalog", "ansible.builtin.command"),
        ):
            with self.subTest(value=value), self.assertRaises(InvalidEffect):
                run_bound(scan_fixture(change=CHANGE.replace(key, value)))

    def test_stale_or_unbound_evidence(self) -> None:
        graph = scan_fixture()
        for sources in (
            (),
            (SOURCE, SOURCE),
            (replace(SOURCE, attempt="old"),),
            (replace(SOURCE, revision="one"),),
            (replace(SOURCE, value="b" * 64),),
            (replace(SOURCE, step=REGISTER.step),),
        ):
            with self.assertRaisesRegex(InvalidEffect, "BIND003"):
                run_bound(graph, sources=sources)
        for value in ("{ref: other}", BACKUP, "{ref: snapshot, arbitrary: true}"):
            with self.assertRaises(InvalidEffect):
                run_bound(scan_fixture(migration=MIGRATE.replace("{ref: snapshot}", value)))

    def test_package_and_descriptor_bytes(self) -> None:
        graph = scan_fixture()
        for files in (
            {**FILES, DB: (b"changed", b"db")},
            {**FILES, CAT: (b"release", b"changed")},
        ):
            with self.assertRaisesRegex(InvalidEffect, "BIND001"):
                compare_bound(graph, POLICY, files, DESCRIPTORS, REFS, (SOURCE,))
        with self.assertRaisesRegex(InvalidEffect, "EFFECT002"):
            compare_bound(
                graph, POLICY, FILES, {**DESCRIPTORS, DB: RAW + b" "}, REFS, (SOURCE,)
            )

    def test_migration_pair_and_order(self) -> None:
        graph = scan_fixture()
        steps = POLICY.bindings
        with self.assertRaisesRegex(InvalidEffect, "LIFE002"):
            run_bound(
                graph, replace(POLICY, bindings=steps[:2] + steps[4:6] + steps[2:4] + steps[6:])
            )
        bad = replace(
            UPGRADE, arguments=(Argument("source", Kind.COUNT, 10), *UPGRADE.arguments[1:])
        )
        with self.assertRaisesRegex(InvalidEffect, "BIND004"):
            run_bound(
                scan_fixture(migration=MIGRATE.replace("11", "10")),
                replace(POLICY, bindings=steps[:3] + (bad,) + steps[4:]),
            )

    def test_wrong_scope_and_missing_readback(self) -> None:
        for post in (BASE.splitlines()[0], BASE.replace("ledger", "other"), CHANGE):
            with self.assertRaises(InvalidEffect):
                run_bound(scan_fixture(post=post))

    def test_unresolved_context(self) -> None:
        for change in (
            CHANGE + "  when: enabled\n",
            CHANGE.replace("generation: 1", "generation: '{{ value }}'"),
        ):
            graph = scan_fixture(change=change)
            before = check(graph)
            with self.assertRaises(InvalidEffect):
                run_bound(graph)
            self.assertEqual(check(graph), before)
        self.assertIn(
            "PHASE003",
            {
                d.rule
                for d in check(scan_fixture(change=CHANGE + "  when: enabled\n")).diagnostics
            },
        )

    def test_even_matching_bindings_cannot_move_a_write_to_post_cut(self) -> None:
        late = replace(REGISTER, step=replace(REGISTER.step, hook=POST))
        policy = replace(POLICY, bindings=(*POLICY.bindings[:-2], observe(POST, CAT), late))
        refs = {**REFS, POST: REFS[CUT]}
        with self.assertRaisesRegex(InvalidEffect, "EFFECT004"):
            compare_bound(
                scan_fixture(post=CHANGE), policy, FILES, DESCRIPTORS, refs, (SOURCE,)
            )
