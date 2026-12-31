"""One-shot offline decision for the A4a single-package controller."""

import json
import os
import re
from dataclasses import asdict
from typing import Protocol

from ansibler.local import Measurement, inspect_local

from .lifecycle import _record, _sync, binding, require
from .publication import Reader, Release, digest, directory, entry, gate, measure, put
from .sqlite_cut import Cut


class Console(Reader, Protocol):
    def restore_previous(self, cut: Cut, release: Release) -> bool:
        """Replace only a pristine pre-activation DB and verify replacement and writers."""
        ...


def verify(cut: Cut, reader: Reader, release: Release) -> str:
    """Use separately retained controller authority, never derive it from the selector."""
    old = cut.plan.active
    target = release.requested
    require(old != target and target == release.admitted)
    require(cut.admission == binding(cut.plan, cut.attempt) + " " + ",".join(cut.running))
    gate(cut, reader, release)
    root = cut.fence.parent / "packages"
    directory(root)
    reservation = cut.fence / "consumed"
    directory(reservation)
    require(set(os.listdir(root)) == {"baseline", "live", "pair"})
    require(
        set(os.listdir(reservation)) == {"intent.json", "publication.json", "published_fenced"}
    )
    directory(reservation / "published_fenced")
    directory(root / "baseline")
    directory(root / "baseline/current")
    require(digest(entry(root / "baseline/current/run.py")) == old)
    intent = dict(asdict(release), previous=old, cut=cut.admission)
    require(entry(reservation / "intent.json") == json.dumps(intent, sort_keys=True).encode())
    result = inspect_local(
        "apply", target, release.admitted, lambda: measure(root, "pair", old), backend_exit=0
    )
    require(result.get("accepted") is True)
    expected = json.dumps(dict(intent=intent, readback=result), sort_keys=True).encode()
    require(entry(reservation / "publication.json") == expected)
    _sync(root)
    _sync(reservation)
    gate(cut, reader, release)
    return digest(expected)


def reconcile(
    cut: Cut, reader: Console, release: Release, operation: str, attempt: str, approval: str
) -> str:
    """Return the remeasured revision eligible for one scoped lease. Never replay."""
    require(operation in ("recover", "rollback") and attempt == cut.attempt)
    require(approval != attempt and bool(re.fullmatch("[0-9a-f]{32}", approval)))
    decision = cut.fence / "decision"
    require(not os.path.lexists(decision))
    proof = verify(cut, reader, release)
    decision.mkdir(mode=0o700)
    _sync(cut.fence)
    put(decision / "pending", f"{operation} {attempt} {approval} {proof}".encode())
    require(verify(cut, reader, release) == proof)
    root = cut.fence.parent / "packages"
    if operation == "rollback":
        # A3 restore is responsible for the exclusive store lock, exact committed
        # image, clean sidecars, backup and post-restore checks under the fence.
        require(reader.restore_previous(cut, release))
        require(measure(root, "pair", cut.plan.active).active == release.requested)
        (root / "back").symlink_to("baseline")
        os.replace(root / "back", root / "live")
        _sync(root)
        revision = cut.plan.active
        observed = measure(root, "baseline")
    else:
        revision = release.requested
        observed = measure(root, "pair", cut.plan.active)
    require(observed == Measurement(revision, revision, True))
    put(decision / "verified", revision.encode())
    _record(cut.fence, "restart " + approval)
    return revision
