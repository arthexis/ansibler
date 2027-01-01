"""Local socket-family quiescence through a trusted controller adapter.

No subprocess, discovery plugin, filesystem or service manager is selected here.
Callers must already hold a durable fence that blocks new activations and verify
actual effective unit policy. This module does not grant execution authority or
release the fence. The only real adapter is the disposable systemd guest.
"""

import re
from dataclasses import dataclass
from typing import Protocol


class SocketRefused(RuntimeError):
    """Quiescence cannot be established; retain the existing fence."""


def require(condition: bool) -> None:
    if condition is not True:
        raise SocketRefused("socket_quiescence_unverified")


@dataclass(frozen=True)
class SocketSpec:
    name: str
    service: str
    accept: bool

    def validate(self) -> None:
        require(
            all(
                re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", n) is not None
                for n in (self.name, self.service)
            )
            and type(self.accept) is bool
            and (not self.accept or self.name == self.service)
        )

    @property
    def unit(self) -> str:
        return self.name + ".socket"

    def members(self, values: tuple[str, ...]) -> tuple[str, ...]:
        self.validate()
        # systemd escapes instance strings; they remain literal unit names,
        # never shell words or glob patterns. A trusted adapter inventories them.
        pattern = re.escape(self.service) + (
            r"@[a-zA-Z0-9_.:\\-]{1,160}\.service" if self.accept else r"\.service"
        )
        require(
            isinstance(values, tuple)
            and len(values) <= 64
            and all(isinstance(v, str) and re.fullmatch(pattern, v) is not None for v in values)
            and len(set(values)) == len(values)
        )
        return tuple(sorted(values))


class SocketReader(Protocol):
    def fence_intact(self) -> bool: ...
    def policy_matches(self, spec: SocketSpec) -> bool: ...
    def socket_state(self, spec: SocketSpec) -> str: ...
    def members(self, spec: SocketSpec) -> tuple[str, ...]: ...
    def stop(self, unit: str) -> None: ...
    def inactive_empty(self, unit: str) -> bool: ...


@dataclass(frozen=True)
class SocketEvidence:
    spec: SocketSpec
    was_active: bool
    observed_members: tuple[str, ...]


def quiesce(spec: SocketSpec, reader: SocketReader) -> SocketEvidence:
    """Inhibit ingress first, then account for every observed instance.

    The caller retains all durable state and the original service policy.
    This is an evidence result, not a receipt acknowledging publication.
    """
    spec.validate()

    def guard() -> None:
        require(reader.fence_intact() and reader.policy_matches(spec))

    guard()
    state = reader.socket_state(spec)
    require(state in ("active", "inactive"))
    # Include members present before closing ingress and those that arrived
    # before the stop completed. Incomplete observations must raise.
    observed = set(spec.members(reader.members(spec)))
    guard()
    if state == "active":
        reader.stop(spec.unit)
    guard()
    require(reader.socket_state(spec) == "inactive" and reader.inactive_empty(spec.unit))
    observed.update(spec.members(reader.members(spec)))
    require(len(observed) <= 64)
    for member in sorted(observed):
        guard()
        if not reader.inactive_empty(member):
            reader.stop(member)
        require(reader.inactive_empty(member))
    guard()
    # A new member after ingress closed is unexpected and must not be guessed
    # away or stopped under an unauthenticated inventory.
    require(set(spec.members(reader.members(spec))) <= observed)
    require(reader.socket_state(spec) == "inactive" and reader.inactive_empty(spec.unit))
    require(all(reader.inactive_empty(member) for member in observed))
    guard()
    return SocketEvidence(spec, state == "active", tuple(sorted(observed)))
