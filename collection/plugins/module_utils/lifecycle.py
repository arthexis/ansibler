"""Controller-only orchestration for disposable same-revision rehearsals."""

import hashlib
import json
import os
import re
import subprocess
import time
from contextlib import AbstractContextManager
from dataclasses import asdict, dataclass
from graphlib import TopologicalSorter
from pathlib import Path
from typing import Protocol

from ansibler.local import Measurement, inspect_local


class Refused(RuntimeError):
    """No transition is authorized."""


def require(ok: bool) -> None:
    if ok is not True:
        raise Refused


@dataclass(frozen=True)
class Topology:
    services: tuple[tuple[str, tuple[str, ...]], ...]
    timers: tuple[tuple[str, str], ...]
    writers: tuple[str, ...]

    def order(self) -> tuple[str, ...]:
        deps = dict(self.services)
        timers = dict(self.timers)
        require(0 < len(deps) == len(self.services) and len(timers) == len(self.timers))
        require(len(deps) + len(timers) <= 32)
        for name in (*deps, *timers):
            require(re.fullmatch("[a-z][a-z0-9_-]{0,62}", name) is not None)
        require(all(set(group) <= deps.keys() for group in deps.values()))
        require(
            0 < len(set(self.writers)) == len(self.writers) and set(self.writers) <= deps.keys()
        )
        require(set(timers.values()) <= deps.keys())
        ordered = tuple(TopologicalSorter(deps).static_order())
        return tuple(n + ".service" for n in ordered) + tuple(n + ".timer" for n in timers)


class StopReader(Protocol):
    def policy_matches(self, spec: Topology) -> bool: ...
    def identity(self) -> str: ...
    def stop(self, unit: str) -> None: ...
    def inactive_empty(self, unit: str) -> bool: ...
    def counter(self, writer: str) -> int: ...


class Reader(StopReader, Protocol):
    def read(self) -> Measurement: ...
    def restart(self, order: tuple[str, ...], attempt: str) -> AbstractContextManager[int]: ...


@dataclass(frozen=True)
class Plan:
    spec: Topology
    requested: str
    admitted: str
    installed: str
    active: str
    store: str


def preview(spec: Topology, requested: str, admitted: str, reader: Reader) -> Plan:
    spec.order()
    require(reader.policy_matches(spec))
    baseline = inspect_local("plan", requested, admitted, reader.read)
    require(baseline["accepted"] is True and baseline["active"] == requested)
    identity = reader.identity()
    require(bool(identity) and len(identity) <= 256)
    return Plan(
        spec, requested, admitted, str(baseline["installed"]), str(baseline["active"]), identity
    )


def binding(plan: Plan, attempt: str) -> str:
    require(re.fullmatch("[a-f0-9]{32}", attempt) is not None)
    digest = hashlib.sha256(json.dumps(asdict(plan), sort_keys=True).encode()).hexdigest()
    return f"admitted {attempt} {digest} {plan.requested}"


def _sync(path: Path) -> None:
    fd = os.open(path, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def _record(fence: Path, event: str) -> None:
    with (fence / "receipt").open("a", encoding="ascii") as stream:
        stream.write(event + "\n")
        stream.flush()
        os.fsync(stream.fileno())
    _sync(fence)


def _quiet(plan: Plan, reader: StopReader) -> tuple[int, ...]:
    require(reader.policy_matches(plan.spec) and reader.identity() == plan.store)
    for unit in plan.spec.order():
        require(reader.inactive_empty(unit))
    counters = tuple(reader.counter(n) for n in plan.spec.writers)
    require(all(type(n) is int and n >= 0 for n in counters))
    return counters


def rehearse(plan: Plan, reader: Reader, state: Path, attempt: str) -> str:
    """One-shot trusted controller state. No provider hooks or activation."""
    require(re.fullmatch("[a-f0-9]{32}", attempt) is not None)
    require(state.resolve(strict=True) == state and state.is_dir())
    info = state.stat()
    require(info.st_uid == os.geteuid() and info.st_mode & 0o022 == 0)
    fence = state / "fence"
    if fence.exists():
        raise FileExistsError
    require(preview(plan.spec, plan.requested, plan.admitted, reader) == plan)
    admission = binding(plan, attempt)
    fence.mkdir(mode=0o700)
    _sync(state)
    _sync(state.parent)
    _record(fence, admission)
    held = fence.lstat()

    events = [admission]

    def record(event: str) -> None:
        _record(fence, event)
        events.append(event)

    def check_fence() -> None:
        require(os.path.samestat(held, fence.lstat()))
        with (fence / "receipt").open(encoding="ascii") as stream:
            require(stream.read(1024) == "\n".join(events) + "\n")

    order = plan.spec.order()
    try:
        record("cut")
        for unit in reversed(order):
            check_fence()
            reader.stop(unit)
            require(reader.inactive_empty(unit))
        before = _quiet(plan, reader)
        time.sleep(1.5)
        require(_quiet(plan, reader) == before)
        record("quiesced")
        check_fence()
        record("restart " + attempt)
        check_fence()
        with reader.restart(order, attempt) as code:
            record("post_cut")
            require(reader.policy_matches(plan.spec) and reader.identity() == plan.store)
            result = inspect_local(
                "apply", plan.requested, plan.admitted, reader.read, backend_exit=code
            )
            outcome = str(result["state"])
            require((outcome == "verified") == result["accepted"])
        check_fence()
        _quiet(plan, reader)
    except (Refused, OSError, ValueError, subprocess.SubprocessError):
        if os.path.samestat(held, fence.lstat()):
            _record(fence, "incomplete")
        return "incomplete"
    _record(fence, outcome if outcome != "verified" else "stop_observed")
    if outcome == "verified":
        (fence / "complete").mkdir()
    return outcome
