"""Controller-side, single-entry publication inside an existing SQLite cut."""

import hashlib
import json
import os
import stat
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Protocol

from ansibler.local import Measurement, inspect_local

from .lifecycle import _sync, require
from .sqlite_cut import Cut, Observer


@dataclass(frozen=True)
class Release:
    requested: str
    admitted: str
    migration_receipt: str
    manifest: str


class Reader(Observer, Protocol):
    def compatible(self, cut: Cut, release: Release) -> bool:
        """Authenticate the new manifest and both schema/package pairs."""
        ...


def digest(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def entry(path: Path) -> bytes:
    info = path.lstat()
    require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1)
    require(info.st_uid == os.geteuid() and not info.st_mode & 0o022)
    require(0 < info.st_size <= 1048576)
    return path.read_bytes()


def directory(path: Path) -> None:
    info = path.lstat()
    require(stat.S_ISDIR(info.st_mode) and info.st_uid == os.geteuid())
    require(stat.S_IMODE(info.st_mode) == 0o700)


def put(path: Path, data: bytes) -> None:
    with path.open("xb") as stream:
        stream.write(data)
        stream.flush()
        os.fsync(stream.fileno())
    _sync(path.parent)


def gate(cut: Cut, reader: Reader, release: Release) -> None:
    cut.check(reader)
    require(reader.compatible(cut, release))
    require(reader.confirm(cut, release.migration_receipt))
    cut.check(reader)


def measure(root: Path, selector: str, previous: str | None = None) -> Measurement:
    require(os.readlink(root / "live") == selector)
    generation = root / selector
    directory(generation)
    current = generation / "current"
    directory(current)
    require(set(os.listdir(current)) == {"run.py"})
    expected = {"current"}
    if previous is not None:
        expected.add("previous")
        old = generation / "previous"
        directory(old)
        require(set(os.listdir(old)) == {"run.py"})
        require(digest(entry(root / "live/previous/run.py")) == previous)
    require(set(os.listdir(generation)) == expected)
    installed = digest(entry(current / "run.py"))
    active = digest(entry(root / "live/current/run.py"))
    return Measurement(installed, active, True)


def publish(cut: Cut, reader: Reader, release: Release, payload: bytes) -> str:
    """Trusted adapter only. Failure requires inspection with both fences held."""
    root = cut.fence.parent / "packages"
    directory(root)
    old = cut.plan.active
    target = release.requested
    require(target != old and digest(payload) == target)
    require(set(os.listdir(root)) == {"baseline", "live"})
    require(measure(root, "baseline") == Measurement(old, old, True))
    admission = inspect_local(
        "plan", target, release.admitted, lambda: measure(root, "baseline")
    )
    require(admission.get("accepted") is True)
    gate(cut, reader, release)
    # The probe and publication share this exclusive, one-use reservation.
    reservation = cut.fence / "consumed"
    reservation.mkdir(mode=0o700)
    _sync(cut.fence)
    intent = dict(asdict(release), previous=old, cut=cut.admission)
    put(reservation / "intent.json", json.dumps(intent, sort_keys=True).encode())
    pair = root / "pair"
    pair.mkdir(mode=0o700)
    baseline = entry(root / "baseline/current/run.py")
    for name, data in (("current", payload), ("previous", baseline)):
        folder = pair / name
        folder.mkdir(mode=0o700)
        put(folder / "run.py", data)
        require(entry(folder / "run.py") == data)
    _sync(pair)
    (root / "next").symlink_to("pair")
    _sync(root)
    gate(cut, reader, release)
    require(measure(root, "baseline") == Measurement(old, old, True))
    os.replace(root / "next", root / "live")
    _sync(root)
    result = inspect_local(
        "apply", target, release.admitted, lambda: measure(root, "pair", old), backend_exit=0
    )
    require(result.get("accepted") is True)
    gate(cut, reader, release)
    record = json.dumps(dict(intent=intent, readback=result), sort_keys=True).encode()
    put(reservation / "publication.json", record)
    require(entry(reservation / "publication.json") == record)
    (reservation / "published_fenced").mkdir(mode=0o700)
    _sync(reservation)
    return digest(record)
