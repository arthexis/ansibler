"""A fixed, versioned set of resources. No input is rendered as code."""

import errno
import os
import re
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Literal

from .declaration import PHASES

TEMPLATE = "v1"
CONSUMER = "consumer-v1"
NAMES = ("README.md", "install.yml")
DIRECTORY = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW


@dataclass(frozen=True)
class Entry:
    path: str
    status: Literal["missing", "matching", "conflict", "created"]


def _directory(stack: ExitStack, name: str, parent: int | None = None) -> int:
    fd = os.open(name, DIRECTORY, dir_fd=parent)
    stack.callback(os.close, fd)
    return fd


def _status(parent: int, path: str, expected: bytes) -> Entry:
    name = Path(path).name
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return Entry(path, "missing")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(expected):
        return Entry(path, "conflict")
    if path == "deploy.sh" and stat.S_IMODE(info.st_mode) != 0o755:
        return Entry(path, "conflict")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        if os.path.samestat(info, os.fstat(fd)) and stream.read(len(expected) + 1) == expected:
            return Entry(path, "matching")
    return Entry(path, "conflict")


def _resources(provider: str | None) -> dict[str, bytes]:
    templates = files("ansibler").joinpath("templates")
    if provider is None:
        return {
            f"ansible/{name}": templates.joinpath(TEMPLATE, name).read_bytes() for name in NAMES
        }
    if not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", provider):
        raise ValueError("invalid provider identifier")
    folder = templates.joinpath(CONSUMER)
    content = {
        "deploy.sh": folder.joinpath("deploy.sh").read_bytes(),
        "ansible/migrations/README.md": folder.joinpath("migrations.md").read_bytes(),
    }
    for name in ("README.md", "release.yml"):
        content[f"ansible/{name}"] = (
            folder.joinpath(name).read_bytes().replace(b"@provider@", provider.encode("ascii"))
        )
    for phase in PHASES:
        hook = f"ansible/hooks/{phase}"
        content[f"{hook}/main.yml"] = folder.joinpath("main.yml").read_bytes()
        content[f"{hook}/tasks/main.yml"] = folder.joinpath("tasks.yml").read_bytes()
    return content


def _parent(stack: ExitStack, root: int, path: str, *, create: bool) -> int:
    for part in Path(path).parts[:-1]:
        try:
            root = _directory(stack, part, root)
        except FileNotFoundError:
            if not create:
                raise
            os.mkdir(part, mode=0o755, dir_fd=root)
            root = _directory(stack, part, root)
    return root


def scaffold(target: Path, *, write: bool, provider: str | None = None) -> list[Entry]:
    """Preflight the entire tree before creating even a directory."""
    content = _resources(provider)
    with ExitStack() as stack:
        root = _directory(stack, "/" if target.is_absolute() else ".")
        for part in target.parts:
            if part == "..":
                raise ValueError("Use a target without '..' components")
            if part != target.anchor:
                root = _directory(stack, part, root)
        entries = []
        for path, data in content.items():
            try:
                parent = _parent(stack, root, path, create=False)
                entries.append(_status(parent, path, data))
            except FileNotFoundError:
                entries.append(Entry(path, "missing"))
            except OSError as exc:
                if exc.errno not in (errno.ELOOP, errno.ENOTDIR):
                    raise
                entries.append(Entry(path, "conflict"))
        if any(e.status == "conflict" for e in entries):
            return entries
        if provider is not None:
            # A second root declaration would make the release ambiguous.
            try:
                parent = _directory(stack, "ansible", root)
                os.stat("release.yaml", dir_fd=parent, follow_symlinks=False)
            except FileNotFoundError:
                pass
            else:
                return [*entries, Entry("ansible/release.yaml", "conflict")]
        if not write:
            return entries
        for i, entry in enumerate(entries):
            if entry.status == "missing":
                path = entry.path
                parent = _parent(stack, root, path, create=True)
                fd = os.open(
                    Path(path).name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=parent
                )
                with os.fdopen(fd, "wb") as stream:
                    stream.write(content[path])
                    if path == "deploy.sh":
                        stream.flush()
                        os.fchmod(fd, 0o755)
                entries[i] = Entry(path, "created")
        return entries
