"""Internal coalesced calendar rehearsal. Callers own protected state and local policy."""

import fcntl
import hashlib
import json
import os
import re
import time
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from ansibler.local import Measurement, inspect_local

from .lifecycle import _record, _sync, require


@dataclass(frozen=True)
class Calendar:
    names: tuple[str, ...]
    window: int
    revision: str
    catch_up: bool
    additional: tuple[int, ...] = ()

    @property
    def windows(self) -> tuple[int, ...]:
        return (self.window, *self.additional)

    def validate(self) -> None:
        require(0 < len(self.names) <= 16 and len(set(self.names)) == len(self.names))
        require(
            all(re.fullmatch("[a-z][a-z0-9_-]{0,62}", name) is not None for name in self.names)
        )
        require(type(self.window) is int and self.window > 0 and self.catch_up is True)
        require(len(self.windows) <= 16 and all(type(w) is int for w in self.windows))
        require(tuple(sorted(set(self.windows))) == self.windows)
        require(re.fullmatch("[a-f0-9]{64}", self.revision) is not None)


@dataclass(frozen=True)
class Snapshot:
    policy: Calendar
    attempt: str
    running: tuple[str, ...]
    counts: tuple[int, ...]
    store: str
    offset: float

    def check_clock(self) -> None:
        now = time.time()
        require(now > self.policy.windows[-1])
        require(abs(now - time.monotonic() - self.offset) < 2.0)

    def digest(self) -> str:
        return hashlib.sha256(json.dumps(asdict(self), sort_keys=True).encode()).hexdigest()


@dataclass(frozen=True)
class Authorization:
    snapshot: str
    attempt: str
    revision: str


class Scheduler(Protocol):
    def matches(self, policy: Calendar) -> bool: ...
    def identity(self) -> str: ...
    def daemon(self) -> Measurement: ...
    def running(self, name: str) -> bool: ...
    def writes(self, name: str) -> int: ...
    def idle(self, name: str) -> bool: ...
    def stop(self, name: str) -> None: ...
    def enable_previous(self, names: tuple[str, ...], attempt: str) -> None: ...
    def succeeded(self, name: str, attempt: str) -> bool: ...


def _sample(policy: Calendar, reader: Scheduler) -> tuple[tuple[str, ...], tuple[int, ...]]:
    require(reader.matches(policy))
    active = []
    counts = []
    for name in policy.names:
        running = reader.running(name)
        count = reader.writes(name)
        require(
            type(running) is bool and type(count) is int and count >= 0 and reader.idle(name)
        )
        if running:
            active.append(name)
        counts.append(count)
    return tuple(active), tuple(counts)


def _daemon(policy: Calendar, reader: Scheduler) -> str:
    # Pure observation: no backend operation or synthetic exit status.
    result = inspect_local("plan", policy.revision, policy.revision, reader.daemon)
    if result["state"] == "unknown":
        return "unknown"
    if result.get("installed") != policy.revision or result.get("active") != policy.revision:
        return "revision_mismatch"
    return "verified" if result["accepted"] is True else "unhealthy"


def _root(path: Path) -> None:
    require(path.resolve(strict=True) == path and path.is_dir())
    info = path.stat()
    require(info.st_uid == os.geteuid() and info.st_mode & 0o022 == 0)


def pause(policy: Calendar, reader: Scheduler, state: Path, attempt: str) -> Snapshot:
    policy.validate()
    _root(state)
    require(time.time() < policy.window)
    offset = time.time() - time.monotonic()
    require(re.fullmatch("[a-f0-9]{32}", attempt) is not None)
    require(_daemon(policy, reader) == "verified")
    running, counts = _sample(policy, reader)
    snap = Snapshot(policy, attempt, running, counts, reader.identity(), offset)
    require(0 < len(snap.store) <= 256)
    fence = state / "fence"
    fence.mkdir(mode=0o700)
    _sync(state)
    _sync(state.parent)
    _record(fence, f"cut {attempt} {snap.digest()}")
    for name in running:
        reader.stop(name)
    require(_sample(policy, reader) == ((), counts))
    require(time.time() < policy.window)
    _record(fence, "paused")
    (fence / "ready").mkdir()
    return snap


def resume(snap: Snapshot, approval: Authorization, reader: Scheduler, state: Path) -> str:
    """The trusted controller supplies a fresh, snapshot-specific approval."""
    snap.policy.validate()
    _root(state)
    fence = state / "fence"
    _root(fence)
    fd = os.open(fence, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        return _resume(snap, approval, reader, fence)
    finally:
        os.close(fd)


def _resume(snap: Snapshot, approval: Authorization, reader: Scheduler, fence: Path) -> str:
    snap.check_clock()
    _root(fence / "ready")
    require(approval.snapshot == snap.digest() and approval.revision == snap.policy.revision)
    require(
        re.fullmatch("[a-f0-9]{32}", approval.attempt) is not None
        and approval.attempt != snap.attempt
    )
    require(not (fence / "restoring").exists() and not (fence / "complete").exists())
    with (fence / "receipt").open(encoding="ascii") as stream:
        raw = stream.read(1025)
    require(len(raw) <= 1024 and raw.endswith("\n"))
    receipt = raw.splitlines()
    require(receipt[:2] == [f"cut {snap.attempt} {snap.digest()}", "paused"])
    require(len(receipt) < 10 and len(receipt) % 2 == 0)
    used = set()
    for index in range(2, len(receipt), 2):
        require(re.fullmatch("verify [a-f0-9]{32}", receipt[index]) is not None)
        prior = receipt[index].split()[1]
        require(prior != snap.attempt and prior not in used)
        _root(fence / prior)
        used.add(prior)
        require(receipt[index + 1] in ("revision_mismatch", "unknown", "unhealthy"))
    require(set(os.listdir(fence)) == used | {"ready", "receipt"})
    (fence / approval.attempt).mkdir()
    _record(fence, "verify " + approval.attempt)
    outcome = _daemon(snap.policy, reader)
    if outcome != "verified":
        _record(fence, outcome)
        return outcome
    require(
        reader.identity() == snap.store and _sample(snap.policy, reader) == ((), snap.counts)
    )
    snap.check_clock()
    (fence / "restoring").mkdir()
    _record(fence, "authorized " + approval.attempt)
    snap.check_clock()
    if snap.running:
        reader.enable_previous(snap.running, approval.attempt)
    running, counts = _sample(snap.policy, reader)
    require(reader.identity() == snap.store and running == snap.running)
    for name, before, after in zip(snap.policy.names, snap.counts, counts, strict=True):
        require(after == before + int(name in running))
        if name in running:
            require(reader.succeeded(name, approval.attempt))
    require(_daemon(snap.policy, reader) == "verified")
    require(
        reader.identity() == snap.store and _sample(snap.policy, reader) == (running, counts)
    )
    snap.check_clock()
    _record(fence, "observed " + approval.attempt)
    (fence / "complete").mkdir()
    return "verified"
