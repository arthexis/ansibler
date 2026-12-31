"""Immutable scan results. Arguments stay private to the analyzer."""

from dataclasses import dataclass, field
from typing import Literal

from .declaration import Release

type Kind = Literal[
    "playbook", "tasks", "handlers", "variables", "inventory", "declaration", "metadata"
]
type Level = Literal["error", "unverified"]


@dataclass(frozen=True, order=True)
class Span:
    path: str
    line: int
    column: int
    end_column: int


@dataclass(frozen=True, order=True)
class Diagnostic:
    span: Span
    rule: str
    message: str
    level: Level = "error"


@dataclass(frozen=True)
class Modifier:
    span: Span
    keyword: str


type Context = tuple[Modifier, ...]


@dataclass(frozen=True)
class Task:
    span: Span
    section: str
    action: str
    original: str
    arguments_json: str = field(repr=False)
    templated: bool
    context: Context


@dataclass(frozen=True)
class Edge:
    span: Span
    operation: str
    target: str | None
    context: Context


@dataclass(frozen=True)
class Artifact:
    path: str
    kind: Kind
    tasks: tuple[Task, ...]
    edges: tuple[Edge, ...]
    declaration: Release | str | None = None
    shadow_policy: bool = False
    play_context: Context = ()


@dataclass(frozen=True)
class Graph:
    artifacts: tuple[Artifact, ...]
    diagnostics: tuple[Diagnostic, ...]
