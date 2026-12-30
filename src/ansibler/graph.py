"""Bounded discovery and linking, independent of the Ansible Lint API."""

import os
import posixpath
import stat
from dataclasses import replace
from pathlib import Path

from . import adapter
from .model import Artifact, Diagnostic, Edge, Graph, Span

MAX_BYTES = 256 * 1024
MAX_TOTAL = 4 * 1024 * 1024
MAX_FILES = 512
SUFFIXES = (".yml", ".yaml")


def _sources(root: Path, issues: list[Diagnostic]) -> dict[str, Artifact]:
    artifacts: dict[str, Artifact] = {}
    total = entries = count = 0

    def fail(error: OSError) -> None:
        raise error

    for directory, dirs, names, fd in os.fwalk(root, onerror=fail):
        base = Path(directory).relative_to(root)
        dirs.sort()
        entries += len(dirs) + len(names)
        if entries > 4096 or len(base.parts) > 32:
            raise ValueError
        for name in sorted([*dirs, *names]):
            path = (base / name).as_posix()
            span = Span(path, 1, 1, 2)
            info = os.stat(name, dir_fd=fd, follow_symlinks=False)
            if stat.S_ISLNK(info.st_mode):
                issues.append(Diagnostic(span, "PATH001", "symlinks are unsupported"))
                continue
            if name in dirs or not name.endswith(SUFFIXES):
                continue
            count += 1
            if count > MAX_FILES:
                raise ValueError
            if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                issues.append(Diagnostic(span, "PATH001", "expected a private regular file"))
                continue
            with os.fdopen(
                os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=fd), "rb"
            ) as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise ValueError
                raw = stream.read(MAX_BYTES + 1)
            total += len(raw)
            if total > MAX_TOTAL:
                raise ValueError
            if len(raw) > MAX_BYTES:
                issues.append(Diagnostic(span, "LIMIT001", "file exceeds scan budget"))
                continue
            artifact = adapter.parse(path, raw.decode("utf-8-sig"), issues)
            if artifact:
                artifacts[path] = artifact
    return artifacts


def _link(edge: Edge, files: dict[str, Artifact], issues: list[Diagnostic]) -> list[Edge]:
    value = edge.target
    if value is None:
        return [edge]
    origin = posixpath.dirname(edge.span.path)
    if "/" in edge.operation:
        role, folder, entry = (
            value.partition("/")[0],
            edge.operation.split("/")[1],
            value.split("/", 2)[2],
        )
        if (
            role in ("", ".", "..")
            or ".." in value.split("/")
            or value.split("/")[1] != folder
            or entry.startswith("/")
        ):
            issues.append(Diagnostic(edge.span, "PATH001", "unsafe role reference"))
            return []
        candidates = [f"roles/{role}/{folder}/{entry}"]
        if not entry.endswith(SUFFIXES):
            candidates = [candidates[0] + ext for ext in SUFFIXES]
        found = [candidate for candidate in candidates if candidate in files]
        if len(found) > 1:
            issues.append(Diagnostic(edge.span, "GRAPH005", "ambiguous role entry point"))
            return []
        if not found and edge.operation.startswith("optional/"):
            return []
        target = found[0] if found else candidates[0]
    else:
        target = posixpath.normpath(posixpath.join(origin, value))
    if target.startswith(("/", "../")) or target == ".." or "\\" in value:
        issues.append(Diagnostic(edge.span, "PATH001", "reference escapes scan root"))
        return []
    if target not in files:
        issues.append(Diagnostic(edge.span, "GRAPH003", "missing or invalid static target"))
        return [replace(edge, target=target)]
    expected = (
        "playbook"
        if edge.operation == "import_playbook"
        else "metadata"
        if edge.operation.endswith("/meta")
        else "handlers"
        if edge.operation.endswith("/handlers")
        else "tasks"
    )
    if files[target].kind != expected and not (
        expected == "tasks" and files[target].kind == "handlers"
    ):
        issues.append(Diagnostic(edge.span, "GRAPH006", "incompatible import target"))
    return [replace(edge, target=target)]


def scan(root: Path) -> Graph:
    adapter.verify_adapter()
    if ".." in root.parts or any(p.is_symlink() for p in [root, *root.parents]):
        raise ValueError
    if (root / "ansible").is_symlink():
        raise ValueError
    if (root / "ansible").is_dir():
        root = root / "ansible"
    issues: list[Diagnostic] = []
    files = _sources(root, issues)
    if not files and not issues:
        issues.append(Diagnostic(Span(".", 1, 1, 2), "GRAPH000", "no YAML found"))
    linked = {
        p: replace(a, edges=tuple(ref for e in a.edges for ref in _link(e, files, issues)))
        for p, a in sorted(files.items())
    }
    active: set[str] = set()
    done: set[str] = set()

    def visit(path: str) -> None:
        active.add(path)
        for edge in linked[path].edges:
            if edge.target in active:
                issues.append(Diagnostic(edge.span, "GRAPH004", "static import cycle"))
            elif edge.target is not None and edge.target in linked and edge.target not in done:
                visit(edge.target)
        active.remove(path)
        done.add(path)

    for path in linked:
        if path not in done:
            visit(path)
    return Graph(tuple(linked.values()), tuple(sorted(issues)))
