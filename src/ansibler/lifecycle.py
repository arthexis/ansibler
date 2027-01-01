"""Offline lifecycle comparison against independently reviewed controller inputs."""

from dataclasses import dataclass
from enum import StrEnum

from .declaration import PHASES, Release, Socket, Store, Timer
from .effects import Effect, InvalidEffect, Observation, Pin, Resource, describe, reviewed
from .model import Graph
from .policy import check


@dataclass(frozen=True)
class Step:
    hook: str
    pin: Pin
    operation: str
    kind: Resource
    target: str
    effect: Effect


@dataclass(frozen=True)
class Authority:
    """Trusted controller input only. Never derive it from the graph under review."""

    release: Release
    steps: tuple[Step, ...]


class Evidence(StrEnum):
    READBACK = "independent_readback"
    RECOVERY = "recovery_evidence"
    SOCKET_QUIESCENCE = "socket_and_instances_quiescent"


@dataclass(frozen=True)
class Obligations:
    write: Observation
    before: Observation
    after: Observation
    store: Store | None
    timers: tuple[Timer, ...]
    sockets: tuple[Socket, ...] = ()
    outstanding: tuple[Evidence, ...] = (Evidence.READBACK, Evidence.RECOVERY)


@dataclass(frozen=True)
class Analysis:
    policy_graph: Graph
    observations: tuple[Observation, ...]
    pending: tuple[Obligations, ...]


def _obligations(
    release: Release, observations: tuple[Observation, ...]
) -> tuple[Obligations, ...]:
    pending = []
    groups: dict[tuple[Pin, Resource, str], list[Observation]] = {}
    for item in observations:
        key = item.contract.pin, item.contract.resource, item.target
        groups.setdefault(key, []).append(item)
    # A module version cannot substitute another module's baseline or readback.
    for write in observations:
        contract = write.contract
        if contract.effect != Effect.WRITE:
            continue
        scope = groups[contract.pin, contract.resource, write.target]
        if sum(o.contract.effect == Effect.WRITE for o in scope) != 1:
            raise InvalidEffect("LIFE003")
        before = [o for o in scope if o.phase == "pre_cut"]
        after = [o for o in scope if o.phase == "post_cut"]
        if len(before) != 1 or len(after) != 1:
            raise InvalidEffect("LIFE003")
        store = None
        timers: tuple[Timer, ...] = ()
        sockets: tuple[Socket, ...] = ()
        if contract.resource in (Resource.STORE, Resource.BACKUP):
            store = next(s for s in release.stores if s.name == write.target)
            timers = tuple(t for t in release.timers if t.service in store.writers)
            sockets = tuple(s for s in release.sockets if s.service in store.writers)
        outstanding: tuple[Evidence, ...] = (Evidence.READBACK, Evidence.RECOVERY)
        if sockets:
            outstanding += (Evidence.SOCKET_QUIESCENCE,)
        pending.append(
            Obligations(write, before[0], after[0], store, timers, sockets, outstanding)
        )
    return tuple(pending)


def analyze(
    graph: Graph,
    authority: Authority,
    descriptors: dict[Pin, bytes],
    references: dict[str, bytes],
) -> Analysis:
    """Compare every hook in declaration order. Return all independent policy findings."""
    release = authority.release
    # Implicit migration hooks are appended outside phase order by the decoder.
    # A future adapter must establish their position relative to explicit cut tasks.
    phases = [h.phase for h in release.hooks]
    if release.migrations or phases != sorted(phases, key=PHASES.index):
        raise InvalidEffect("LIFE004")
    return _compare(graph, authority, descriptors, references, graph)


def _compare(
    graph: Graph,
    authority: Authority,
    descriptors: dict[Pin, bytes],
    references: dict[str, bytes],
    original: Graph,
) -> Analysis:
    release = authority.release
    declarations = [a.declaration for a in graph.artifacts if a.kind == "declaration"]
    if declarations != [release] or set(references) != {h.path for h in release.hooks}:
        raise InvalidEffect("LIFE001")
    pins = {s.pin for s in authority.steps}
    if not pins or pins != descriptors.keys() or len({p.fqcn for p in pins}) != len(pins):
        raise InvalidEffect("LIFE001")
    catalog = tuple(c for pin, raw in descriptors.items() for c in reviewed(pin, raw))
    steps = []
    observations = []
    for hook in release.hooks:
        for o in describe(graph, hook.path, references[hook.path], catalog):
            c = o.contract
            steps.append(Step(hook.path, c.pin, c.operation, c.resource, o.target, c.effect))
            observations.append(o)
    if tuple(steps) != authority.steps:
        raise InvalidEffect("LIFE002")
    items = tuple(observations)
    return Analysis(check(original), items, _obligations(release, items))
