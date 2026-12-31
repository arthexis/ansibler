"""Controller-side, one-use cut for cooperative lab stores. No host backend."""

import os
import re
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Protocol

from .lifecycle import Plan, StopReader, _quiet, _record, _sync, binding, require


class Observer(StopReader, Protocol):
    def active(self, unit: str) -> bool: ...
    def confirm(self, cut: "Cut", receipt: str) -> bool: ...


@dataclass(frozen=True)
class Cut:
    plan: Plan
    fence: Path
    held: os.stat_result
    attempt: str
    running: tuple[str, ...]
    counters: tuple[int, ...]
    admission: str

    def check(self, reader: Observer) -> None:
        require(os.path.samestat(self.held, self.fence.lstat()))
        require((self.fence / "receipt").read_text() == self.admission + "\nquiesced\n")
        require(_quiet(self.plan, reader) == self.counters)

    def permit_probe(self, reader: Observer, approval: str, receipt: str) -> tuple[str, ...]:
        # Only the trusted caller can approve a read-only rehearsal.
        self.check(reader)
        require(approval != self.attempt and re.fullmatch("[a-f0-9]{32}", approval) is not None)
        require(re.fullmatch("[a-f0-9]{64}", receipt) is not None)
        require(reader.confirm(self, receipt) is True)
        self.check(reader)
        (self.fence / "consumed").mkdir(mode=0o700)
        _sync(self.fence)
        _record(self.fence, "verified " + receipt)
        _record(self.fence, "restart " + approval)
        return self.running


def seal(state: Path, plan: Plan, reader: Observer, attempt: str) -> Cut:
    require(
        state.resolve(strict=True) == state
        and state.stat().st_uid == os.geteuid()
        and not state.stat().st_mode & 0o022
    )
    require(plan.requested == plan.admitted == plan.installed == plan.active)
    require(re.fullmatch("[a-f0-9]{64}", plan.requested) is not None)
    require(reader.policy_matches(plan.spec) and plan.store == reader.identity())
    order = plan.spec.order()
    states = tuple(reader.active(unit) for unit in order)
    require(all(type(value) is bool for value in states))
    running = tuple(unit for unit, on in zip(order, states, strict=True) if on)
    admission = binding(plan, attempt) + " " + ",".join(running)
    fence = state / "fence"
    fence.mkdir(mode=0o700)
    held = fence.lstat()
    _sync(state)
    _sync(state.parent)
    _record(fence, admission)
    for unit in reversed(order):
        reader.stop(unit)
        require(reader.inactive_empty(unit))
    counters = _quiet(plan, reader)
    time.sleep(1.5)
    _record(fence, "quiesced")
    cut = Cut(plan, fence, held, attempt, running, counters, admission)
    cut.check(reader)
    return cut
