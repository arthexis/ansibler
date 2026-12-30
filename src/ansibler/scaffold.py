"""A fixed, versioned set of resources. No input is rendered as code."""

import errno
import os
import stat
from contextlib import ExitStack
from dataclasses import dataclass
from importlib.resources import files
from pathlib import Path
from typing import Literal

TEMPLATE = "v1"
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


def _status(parent: int, name: str, expected: bytes) -> Entry:
    path = f"ansible/{name}"
    try:
        info = os.stat(name, dir_fd=parent, follow_symlinks=False)
    except FileNotFoundError:
        return Entry(path, "missing")
    if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1 or info.st_size != len(expected):
        return Entry(path, "conflict")
    fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=parent)
    with os.fdopen(fd, "rb") as stream:
        if os.path.samestat(info, os.fstat(fd)) and stream.read(len(expected) + 1) == expected:
            return Entry(path, "matching")
    return Entry(path, "conflict")


def scaffold(target: Path, *, write: bool) -> list[Entry]:
    """Preflight both files, then create missing ones exclusively."""
    template = files("ansibler").joinpath("templates", TEMPLATE)
    content = {name: template.joinpath(name).read_bytes() for name in NAMES}
    with ExitStack() as stack:
        root = _directory(stack, "/" if target.is_absolute() else ".")
        for part in target.parts:
            if part == "..":
                raise ValueError("Use a target without '..' components")
            if part != target.anchor:
                root = _directory(stack, part, root)
        try:
            parent = _directory(stack, "ansible", root)
        except FileNotFoundError:
            if not write:
                return [Entry(f"ansible/{name}", "missing") for name in content]
            os.mkdir("ansible", mode=0o755, dir_fd=root)
            parent = _directory(stack, "ansible", root)
        except OSError as exc:
            if exc.errno in (errno.ELOOP, errno.ENOTDIR):
                return [Entry("ansible", "conflict")]
            raise

        entries = [_status(parent, name, data) for name, data in content.items()]
        if not write or any(entry.status == "conflict" for entry in entries):
            return entries

        for i, entry in enumerate(entries):
            if entry.status == "missing":
                name = NAMES[i]
                fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644, dir_fd=parent)
                with os.fdopen(fd, "wb") as stream:
                    stream.write(content[name])
                entries[i] = Entry(entry.path, "created")
        return entries
