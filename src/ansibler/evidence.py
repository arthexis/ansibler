"""Offline revision evidence gate. The trusted controller supplies pins and context."""

import json
import re
from dataclasses import dataclass
from typing import Any

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


@dataclass(frozen=True)
class Request:
    gate: str
    attempt: str
    challenge: str
    manifest: str
    requested: str
    authority_key: str
    observer_key: str


def require(condition: bool) -> None:
    if not condition:
        raise ValueError


def exact(data: Any, fields: str) -> dict[str, Any]:
    if not isinstance(data, dict) or set(data) != set(fields.split()):
        raise ValueError
    return data


def unique(items: list[tuple[str, Any]]) -> dict[str, Any]:
    result = dict(items)
    require(len(items) == len(result))
    return result


def hex_value(value: object, size: int = 64) -> str:
    if not isinstance(value, str) or not re.fullmatch(f"[0-9a-f]{{{size}}}", value):
        raise ValueError
    return value


def authenticated(
    record: object, key: str, kind: str, fields: str, request: Request
) -> dict[str, Any]:
    envelope = exact(record, "payload signature")
    body = exact(envelope["payload"], "attempt manifest " + fields)
    wire = json.dumps(body, sort_keys=True, separators=(",", ":")).encode()
    Ed25519PublicKey.from_public_bytes(bytes.fromhex(hex_value(key))).verify(
        bytes.fromhex(hex_value(envelope["signature"], 128)),
        b"ansibler-v1/" + kind.encode() + b"\0" + wire,
    )
    require(body["attempt"] == request.attempt and body["manifest"] == request.manifest)
    return body


def evaluate(request: Request, data: bytes) -> dict[str, object]:
    result: dict[str, object] = dict(
        version=1, gate=request.gate, accepted=False, state="unknown", phase="admission"
    )
    try:
        require(len(data) <= 16384 and request.authority_key != request.observer_key)
        require(request.gate in {"plan", "apply", "status"})
        for value in (request.challenge, request.manifest, request.requested):
            hex_value(value)
        result.update(attempt=hex_value(request.attempt, 32), requested=request.requested)
        bundle = exact(
            json.loads(data.decode("utf-8"), object_pairs_hook=unique), "admission readback"
        )
        admission = authenticated(
            bundle["admission"], request.authority_key, "admission", "admitted", request
        )
        admitted = hex_value(admission["admitted"])
        result.update(admitted=admitted)
        if admitted != request.requested:
            result.update(state="admission_mismatch")
            if request.gate != "plan":
                return result
        result.update(phase="readback")
        observation = authenticated(
            bundle["readback"],
            request.observer_key,
            "readback",
            "challenge gate phase installed active healthy backend_exit",
            request,
        )
        require(
            observation["challenge"] == request.challenge
            and observation["gate"] == request.gate
        )
        return _decide(request.gate, request.requested, admitted, observation, result)
    except (InvalidSignature, ValueError, RecursionError):
        pass
    return result


def _decide(
    gate: str,
    requested: str,
    admitted: str,
    observation: dict[str, Any],
    result: dict[str, object],
) -> dict[str, object]:
    """Only called after transport authentication or trusted in-process measurement."""
    try:
        for digest in (requested, admitted):
            hex_value(digest)
        require(gate in {"plan", "apply", "status"})
        result.update(requested=requested, admitted=admitted)
        if requested != admitted:
            result.update(state="admission_mismatch")
        phase = observation["phase"]
        require(phase in ("admission", "staging", "activation", "verification"))
        result.update(phase=phase)
        installed = hex_value(observation["installed"])
        active = hex_value(observation["active"])
        result.update(installed=installed, active=active)
        healthy = observation["healthy"]
        code = observation["backend_exit"]
        require(type(healthy) is bool)
        require(
            (gate == "plan" and code is None)
            or (gate != "plan" and type(code) is int and 0 <= code <= 255)
        )
        if gate == "plan":
            require(phase == "admission")
            if admitted != requested:
                return result
            if installed != active:
                result.update(state="baseline_mismatch")
            elif not healthy:
                result.update(state="unhealthy")
            else:
                result.update(accepted=True, state="admitted")
        elif admitted != requested:
            return result
        elif phase != "verification":
            result.update(state="incomplete")
        else:
            if code != 0:
                result.update(state="backend_failed")
            elif installed != admitted or active != admitted:
                result.update(state="revision_mismatch")
            elif not healthy:
                result.update(state="unhealthy")
            else:
                result.update(accepted=True, state="verified")
    except ValueError:
        pass
    return result
