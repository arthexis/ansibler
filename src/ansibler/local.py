"""Internal trusted reader interface. No external payload or CLI adapter."""

from collections.abc import Callable
from dataclasses import asdict, dataclass
from typing import Literal

from .evidence import _decide


@dataclass(frozen=True)
class Measurement:
    installed: str | None
    active: str | None
    healthy: bool


def inspect_local(
    gate: Literal["plan", "apply", "status"],
    requested: str,
    admitted: str,
    read: Callable[[], Measurement],
    *,
    backend_exit: int | None = None,
) -> dict[str, object]:
    """Controller owns the reader and admission. Never infer revision from exit status."""
    result: dict[str, object] = dict(
        version=1, gate=gate, accepted=False, state="unknown", phase="readback"
    )
    try:
        measurement = read()
    except (OSError, ValueError, TimeoutError):
        return result
    observation = dict(
        asdict(measurement),
        phase="admission" if gate == "plan" else "verification",
        backend_exit=backend_exit,
    )
    return _decide(gate, requested, admitted, observation, result)
