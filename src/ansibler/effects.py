"""Static effect descriptions. No plugin discovery, argument validation or authorization."""

import hashlib
import json
import re
from dataclasses import dataclass
from enum import StrEnum
from graphlib import CycleError, TopologicalSorter
from typing import Any

from .declaration import PHASES, Phase, Release
from .model import Graph, Span


class Resource(StrEnum):
    SERVICE = "service"
    STORE = "store"
    BACKUP = "backup"
    TIMER = "timer"


class Effect(StrEnum):
    OBSERVE = "observe"
    WRITE = "write"


class Condition(StrEnum):
    FENCED = "fenced"
    QUIESCED = "quiesced"
    BACKUP = "backup"


@dataclass(frozen=True)
class Pin:
    fqcn: str
    version: str
    sha256: str


@dataclass(frozen=True)
class Contract:
    pin: Pin
    operation: str
    resource: Resource
    effect: Effect
    phases: tuple[Phase, ...]
    requires: tuple[Condition, ...]
    after: tuple[str, ...]


@dataclass(frozen=True)
class Observation:
    span: Span
    contract: Contract
    phase: Phase
    target: str


class InvalidEffect(ValueError):
    """Only fixed error categories cross the data boundary."""


def _require(ok: bool, code: str = "EFFECT001") -> None:
    if not ok:
        raise InvalidEffect(code)


def _object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    _require(len(result) == len(pairs))
    return result


def _record(value: Any, keys: str) -> dict[str, Any]:
    if not isinstance(value, dict) or set(value) != set(keys.split()):
        raise InvalidEffect("EFFECT001")
    return value


def _document(raw: bytes, keys: str) -> dict[str, Any]:
    _require(0 < len(raw) <= 65536)
    try:
        data = json.loads(raw.decode("utf-8"), object_pairs_hook=_object)
    except (ValueError, RecursionError):
        raise InvalidEffect("EFFECT001") from None
    obj = _record(data, "schema " + keys)
    _require(type(obj["schema"]) is int and obj["schema"] == 1)
    return obj


def _items(value: Any) -> list[Any]:
    if not isinstance(value, list) or not 1 <= len(value) <= 64:
        raise InvalidEffect("EFFECT001")
    return value


def _name(value: object) -> str:
    if not isinstance(value, str) or not re.fullmatch("[a-z][a-z0-9_]{0,62}", value):
        raise InvalidEffect("EFFECT001")
    return value


def _names(value: Any) -> tuple[str, ...]:
    _require(isinstance(value, list) and len(value) <= 64)
    names = tuple(_name(v) for v in value)
    _require(len(names) == len(set(names)))
    return names


def _pin(obj: dict[str, Any]) -> Pin:
    pin = Pin(obj["fqcn"], obj["version"], obj["sha256"])
    for value, pattern in (
        (pin.fqcn, r"[a-z][a-z0-9_]{0,62}(?:\.[a-z][a-z0-9_]{0,62}){2}"),
        (pin.version, r"(?:0|[1-9][0-9]{0,8})(?:\.(?:0|[1-9][0-9]{0,8})){2}"),
        (pin.sha256, "[0-9a-f]{64}"),
    ):
        _require(isinstance(value, str) and bool(re.fullmatch(pattern, value)))
    _require(not pin.fqcn.startswith("ansible."))
    return pin


def _contract(pin: Pin, raw: object) -> Contract:
    item = _record(raw, "name resource effect phases requires after")
    phases = _names(item["phases"])
    requires = _names(item["requires"])
    _require(bool(phases) and all(p in PHASES for p in phases))
    try:
        resource = Resource(item["resource"])
        effect = Effect(item["effect"])
        conditions = tuple(Condition(c) for c in requires)
    except (ValueError, TypeError):
        raise InvalidEffect("EFFECT001") from None
    if effect == Effect.WRITE:
        _require(phases == ("cut",) and Condition.FENCED in conditions)
        if resource == Resource.STORE:
            _require({Condition.QUIESCED, Condition.BACKUP} <= set(conditions))
        if resource == Resource.BACKUP:
            _require(Condition.QUIESCED in conditions and Condition.BACKUP not in conditions)
    return Contract(
        pin,
        _name(item["name"]),
        resource,
        effect,
        tuple(p for p in PHASES if p in phases),
        conditions,
        _names(item["after"]),
    )


def reviewed(pin: Pin, raw: bytes) -> tuple[Contract, ...]:
    """Controller only. Supply an independently pinned descriptor, never a project pin."""
    _require(hashlib.sha256(raw).hexdigest() == pin.sha256, "EFFECT002")
    doc = _document(raw, "fqcn version operations")
    _require(_pin({**doc, "sha256": pin.sha256}) == pin, "EFFECT002")
    contracts = tuple(_contract(pin, item) for item in _items(doc["operations"]))
    index = {c.operation: c for c in contracts}
    _require(len(index) == len(contracts), "EFFECT003")
    for c in contracts:
        for prerequisite in c.after:
            parent = index.get(prerequisite)
            _require(
                parent is not None
                and parent.resource == c.resource
                and set(c.phases) <= set(parent.phases),
                "EFFECT006",
            )
    try:
        TopologicalSorter({c.operation: c.after for c in contracts}).prepare()
    except CycleError:
        raise InvalidEffect("EFFECT006") from None
    return contracts


def _selection(raw: bytes, catalog: tuple[Contract, ...]) -> dict[tuple[str, str], Contract]:
    selected: dict[tuple[str, str], Contract] = {}
    pins: dict[str, Pin] = {}
    for ref in _items(_document(raw, "references")["references"]):
        item = _record(ref, "fqcn version sha256 operation")
        pin = _pin(item)
        operation = _name(item["operation"])
        matches = [c for c in catalog if c.pin == pin and c.operation == operation]
        key = pin.fqcn, operation
        _require(
            len(matches) == 1 and key not in selected and pins.setdefault(pin.fqcn, pin) == pin,
            "EFFECT003",
        )
        selected[key] = matches[0]
    return selected


def _targets(release: Release, kind: Resource) -> set[str]:
    if kind in (Resource.STORE, Resource.BACKUP):
        return {s.name for s in release.stores}
    if kind == Resource.SERVICE:
        return {s.name for s in release.services}
    return {t.name for t in release.timers}


def describe(
    graph: Graph, hook: str, selection: bytes, catalog: tuple[Contract, ...]
) -> tuple[Observation, ...]:
    """Describe one direct, literal task hook. Never change graph diagnostics."""
    selected = _selection(selection, catalog)
    declarations = [a for a in graph.artifacts if a.kind == "declaration"]
    _require(len(declarations) == 1, "EFFECT004")
    _require(declarations[0].path in ("release.yml", "release.yaml"), "EFFECT004")
    release = declarations[0].declaration
    if not isinstance(release, Release):
        raise InvalidEffect("EFFECT004")
    phases = [h.phase for h in release.hooks if h.path == hook]
    files = [a for a in graph.artifacts if a.path == hook]
    _require(len(phases) == len(files) == 1, "EFFECT004")
    phase = phases[0]
    artifact = files[0]
    _require(
        artifact.kind == "tasks"
        and bool(artifact.tasks)
        and not artifact.edges
        and not artifact.play_context,
        "EFFECT004",
    )
    _require(
        not any(d.level == "error" for d in graph.diagnostics)
        and not any(a.shadow_policy for a in graph.artifacts)
        and not any(e.target in (None, hook) for a in graph.artifacts for e in a.edges),
        "EFFECT004",
    )
    result = []
    seen: set[tuple[str, str, str]] = set()
    for task in artifact.tasks:
        _require(
            not task.templated and not task.context and task.section == "tasks", "EFFECT004"
        )
        args = _record(
            json.loads(task.arguments_json, object_pairs_hook=_object), "operation resource"
        )
        key = task.original, _name(args["operation"])
        contract = selected.get(key)
        if contract is None:
            raise InvalidEffect("EFFECT003")
        target = args["resource"]
        _require(
            isinstance(target, str) and target in _targets(release, contract.resource),
            "EFFECT005",
        )
        _require(phase in contract.phases, "EFFECT004")
        _require(
            all((task.original, name, target) in seen for name in contract.after), "EFFECT006"
        )
        _require((*key, target) not in seen, "EFFECT003")
        seen.add((*key, target))
        result.append(Observation(task.span, contract, phase, target))
    _require({(fqcn, name) for fqcn, name, _ in seen} == set(selected), "EFFECT003")
    return tuple(result)
