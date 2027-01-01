"""Static, controller-bound task projections. No discovery, rendering or dispatch."""

import hashlib
import json
import re
from dataclasses import dataclass, field, replace
from enum import StrEnum

from .declaration import PHASES, Hook, Release
from .effects import Effect, InvalidEffect, Pin, Resource
from .lifecycle import Analysis, Authority, Step, _compare
from .model import Artifact, Graph, Task


class Kind(StrEnum):
    TOKEN = "token"
    COUNT = "count"
    FLAG = "flag"
    DIGEST = "digest"


@dataclass(frozen=True)
class Reference:
    name: str
    value_sha256: str


@dataclass(frozen=True)
class Argument:
    name: str
    kind: Kind
    expected: str | int | bool | Reference = field(repr=False)


@dataclass(frozen=True)
class Binding:
    step: Step
    arguments: tuple[Argument, ...]


@dataclass(frozen=True)
class Package:
    release_sha256: str
    module_sha256: str


@dataclass(frozen=True)
class Policy:
    release: Release
    attempt: str
    packages: tuple[tuple[Pin, Package], ...]
    bindings: tuple[Binding, ...]


@dataclass(frozen=True)
class Source:
    """Independently supplied controller evidence. Never decoded from project files."""

    attempt: str
    revision: str
    step: Step
    argument: str
    reference: str
    value: str | int | bool = field(repr=False)


def _require(ok: bool, rule: str = "BIND001") -> None:
    if not ok:
        raise InvalidEffect(rule)


def _matches(value: object, pattern: str) -> bool:
    return isinstance(value, str) and re.fullmatch(pattern, value) is not None


def _digest(raw: bytes) -> str:
    return hashlib.sha256(raw).hexdigest()


def _literal(kind: Kind, value: object) -> None:
    valid = {
        Kind.TOKEN: _matches(value, r"[a-zA-Z0-9][a-zA-Z0-9_.-]{0,127}"),
        Kind.COUNT: type(value) is int and 0 <= value < 2**63,
        Kind.FLAG: type(value) is bool,
        Kind.DIGEST: _matches(value, "[0-9a-f]{64}"),
    }
    _require(valid.get(kind, False), "BIND002")


def _project(
    task: Task, binding: Binding, policy: Policy, sources: dict[tuple[Step, str], Source]
) -> Task:
    step = binding.step
    _require(not task.templated and not task.context and task.original == step.pin.fqcn)
    args = json.loads(task.arguments_json)
    names = {a.name for a in binding.arguments}
    _require(
        len(names) == len(binding.arguments) and names.isdisjoint({"operation", "resource"})
    )
    _require(set(args) == names | {"operation", "resource"}, "BIND002")
    for arg in binding.arguments:
        _require(_matches(arg.name, "[a-z][a-z0-9_]{0,62}"))
        value = args[arg.name]
        expected = arg.expected
        if isinstance(expected, Reference):
            source = sources.pop((step, arg.name), None)
            if source is None:
                raise InvalidEffect("BIND003")
            _require(
                _matches(expected.name, "[a-z][a-z0-9_]{0,62}")
                and value == {"ref": expected.name}
                and source.reference == expected.name
                and source.attempt == policy.attempt
                and source.revision == policy.release.revision,
                "BIND003",
            )
            _literal(arg.kind, source.value)
            _require(
                _digest(json.dumps(source.value).encode()) == expected.value_sha256, "BIND003"
            )
        else:
            _literal(arg.kind, value)
            _require(type(value) is type(expected) and value == expected, "BIND002")
    return replace(
        task, arguments_json=json.dumps({k: args[k] for k in ("operation", "resource")})
    )


def _order(release: Release, bindings: tuple[Binding, ...]) -> tuple[Hook, ...]:
    migrations = {m.hook: m for m in release.migrations}
    for path, m in migrations.items():
        writes = [b for b in bindings if b.step.hook == path and b.step.effect == Effect.WRITE]
        _require(len(writes) == 1, "BIND004")
        write = writes[0]
        _require(write.step.kind == Resource.STORE and write.step.target == m.store, "BIND004")
        _require(
            Argument("source", Kind.COUNT, m.source) in write.arguments
            and Argument("target", Kind.COUNT, m.target) in write.arguments,
            "BIND004",
        )
    return tuple(
        sorted(release.hooks, key=lambda h: (PHASES.index(h.phase), h.path not in migrations))
    )


def compare_bound(
    graph: Graph,
    policy: Policy,
    artifacts: dict[Pin, tuple[bytes, bytes]],
    descriptors: dict[Pin, bytes],
    references: dict[str, bytes],
    evidence: tuple[Source, ...],
) -> Analysis:
    """Compare direct tasks using externally reviewed policy and offline bytes only."""
    _require(_matches(policy.attempt, "[a-z0-9][a-z0-9_-]{0,63}"))
    _require(
        [a.declaration for a in graph.artifacts if a.kind == "declaration"] == [policy.release]
    )
    pins = dict(policy.packages)
    _require(
        len(pins) == len(policy.packages)
        and pins.keys() == artifacts.keys() == descriptors.keys()
    )
    collections: dict[str, tuple[str, str]] = {}
    for pin, (release_bytes, module_bytes) in artifacts.items():
        identity = (pin.version, pins[pin].release_sha256)
        _require(collections.setdefault(pin.fqcn.rpartition(".")[0], identity) == identity)
        _require(
            bool(release_bytes and module_bytes)
            and Package(_digest(release_bytes), _digest(module_bytes)) == pins[pin]
        )
    sources = {(s.step, s.argument): s for s in evidence}
    _require(len(sources) == len(evidence), "BIND003")
    hooks = _order(policy.release, policy.bindings)
    release = replace(policy.release, hooks=hooks)
    projected: list[Artifact] = []
    paths = {h.path for h in hooks}
    for a in graph.artifacts:
        if a.kind == "declaration":
            a = replace(a, declaration=release)
        elif a.path in paths:
            bindings = [b for b in policy.bindings if b.step.hook == a.path]
            _require(len(bindings) == len(a.tasks))
            tasks = tuple(
                _project(t, b, policy, sources) for t, b in zip(a.tasks, bindings, strict=True)
            )
            a = replace(a, tasks=tasks)
        projected.append(a)
    _require(not sources, "BIND003")
    authority = Authority(release, tuple(b.step for b in policy.bindings))
    return _compare(
        replace(graph, artifacts=tuple(projected)), authority, descriptors, references, graph
    )
