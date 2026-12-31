"""Pinned Ansible Lint boundary. Only imported in the isolated scanner."""

import json
import re
from importlib.metadata import version
from pathlib import PurePosixPath
from typing import Any, cast

from ansible.playbook.block import Block  # type: ignore[import-untyped]
from ansible.playbook.play import Play  # type: ignore[import-untyped]
from ansible.playbook.playbook_include import PlaybookInclude  # type: ignore[import-untyped]
from ansiblelint.config import options
from ansiblelint.constants import LINE_NUMBER_KEY
from ansiblelint.utils import Task as LintTask
from ansiblelint.yaml_utils import FormattedYAML
from ruamel.yaml.composer import Composer, ComposerError
from ruamel.yaml.constructor import DuplicateKeyError
from ruamel.yaml.error import MarkedYAMLError
from ruamel.yaml.events import AliasEvent

from .declaration import Invalid, Release, decode
from .model import Artifact, Context, Diagnostic, Edge, Kind, Modifier, Span, Task
from .pins import PINS

PLAY_IMPORTS = (
    "import_playbook",
    "ansible.builtin.import_playbook",
    "ansible.legacy.import_playbook",
)
BRANCHES = ("block", "rescue", "always")
SECTIONS = ("pre_tasks", "tasks", "post_tasks", "handlers")
IMPORTS = ("import_tasks", "include_tasks", "import_role", "include_role")


def verify_adapter() -> None:
    if not options.skip_action_validation or any(version(k) != v for k, v in PINS.items()):
        raise RuntimeError("incompatible parser configuration")


class RestrictedComposer(Composer):
    """Stop aliases and explicit constructors before building any values."""

    def compose_node(self, parent: Any, index: Any) -> Any:
        event = self.parser.peek_event()
        if isinstance(event, AliasEvent) or getattr(event, "tag", None) is not None:
            raise ComposerError(None, None, "unsupported alias or tag", event.start_mark)
        return super().compose_node(parent, index)


def _load(text: str) -> Any:
    yaml = FormattedYAML(
        config=cast(dict[str, bool | int | str], FormattedYAML.default_config.copy()),
        version=(1, 1),
    )
    yaml.Composer = RestrictedComposer
    yaml.max_depth = 48
    yaml.allow_duplicate_keys = False
    # load() retries composer errors and hides parser errors. Use one stream.
    documents = yaml.load_all(text)
    data = next(documents, None)
    if next(documents, ...) is not ...:
        raise ValueError("multiple documents")
    return data


def _kind(path: str, data: Any) -> Kind:
    p = PurePosixPath(path)
    if path in ("release.yml", "release.yaml"):
        return "declaration"
    if "handlers" in p.parts:
        return "handlers"
    if "tasks" in p.parts:
        return "tasks"
    if "meta" in p.parts:
        return "metadata"
    if any(key in p.parts for key in ("vars", "group_vars", "host_vars", "defaults")):
        return "variables"
    if "inventory" in p.parts or "inventories" in p.parts or p.stem in ("inventory", "hosts"):
        return "inventory"
    if isinstance(data, dict) and p.stem in ("release", "declaration", "ansibler", ".ansibler"):
        return "declaration"
    if isinstance(data, list) and data and isinstance(data[0], dict):
        if not set(data[0]).intersection((*SECTIONS, "hosts", "roles", *PLAY_IMPORTS)):
            return "tasks"
    return "playbook"


def _dynamic(value: str) -> bool:
    return any(marker in value for marker in ("{{", "{%", "{#"))


def _position(path: str, raw: Any, key: str) -> Span:
    line, col = raw.lc.key(key)
    return Span(path, line + 1, col + 1, col + 1 + len(key))


MODIFIERS = frozenset(
    """
    when until retries delay loop loop_control delegate_to delegate_facts local_action
    listen notify tags run_once check_mode changed_when failed_when ignore_errors
    ignore_unreachable any_errors_fatal async poll throttle serial strategy environment
    become become_user become_method become_flags remote_user connection module_defaults
    force_handlers max_fail_percentage timeout become_exe port order
""".split()
)


def _reserved_vars(value: Any) -> bool:
    """Only direct variable bindings, including Ansible's list of mappings."""
    if isinstance(value, list):
        return any(_reserved_vars(item) for item in value)
    return isinstance(value, dict) and any(
        isinstance(key, str) and key.startswith("ansible_") for key in value
    )


def _node_keys(value: Any) -> bool:
    if isinstance(value, list):
        return any(_node_keys(item) for item in value)
    return isinstance(value, dict) and bool(
        set(value)
        & {
            "ansible_host",
            "ansible_hostname",
            "inventory_hostname",
            "inventory_hostname_short",
            "hostvars",
        }
    )


def _policy_keys(value: Any) -> bool:
    if isinstance(value, list):
        return any(_policy_keys(item) for item in value)
    return isinstance(value, dict) and bool(
        set(value)
        & {
            "timers",
            "authority",
            "services",
            "stores",
            "migrations",
            "hooks",
            "entrypoints",
            "read_write_paths",
            "ReadWritePaths",
        }
    )


class _Reader:
    def __init__(self, path: str, diagnostics: list[Diagnostic]) -> None:
        self.path = path
        self.diagnostics = diagnostics
        self.shadow = False
        self.play_context: list[Modifier] = []
        self.tasks: list[Task] = []
        self.edges: list[Edge] = []

    def context(self, raw: Any, inherited: Context, *, play: bool = False) -> Context:
        # Record a modifier once at its declaration, even for bare expressions.
        if _policy_keys(raw.get("vars")):
            self.shadow = True
        local = []
        for key in raw:
            if not isinstance(key, str):
                raise ValueError
            if (
                key in MODIFIERS
                or key in ("vars_files", "vars_prompt", "fact_path")
                or (
                    key == "vars"
                    and (
                        _reserved_vars(raw[key])
                        or _node_keys(raw[key])
                        or _dynamic(str(raw[key]))
                    )
                )
                or (
                    play
                    and key not in (*SECTIONS, "roles", *PLAY_IMPORTS)
                    and _dynamic(str(raw[key]))
                )
                or key.startswith("with_")
                or (key == "hosts" and raw[key] not in ("all", "localhost"))
            ):
                span = _position(self.path, raw, key)
                local.append(Modifier(span, key))
                if key == "check_mode" and str(raw[key]).lower() in ("false", "no", "0", "off"):
                    local.append(Modifier(span, "check_disabled"))
                if (
                    (
                        key in ("hosts", "delegate_to")
                        and raw[key] not in ("all", "localhost")
                        and not _dynamic(str(raw[key]))
                    )
                    or (key == "vars" and _node_keys(raw[key]))
                    or key in ("when", "until", "delegate_to", "hosts")
                    and re.search(
                        r"\b(inventory_hostname(_short)?|ansible_hostname|ansible_host|hostvars)\b",
                        str(raw[key]),
                    )
                ):
                    local.append(Modifier(span, "node_selector"))
                self.diagnostics.append(
                    Diagnostic(
                        span, "TASK003", "execution modifier not evaluated", "unverified"
                    )
                )
        return inherited + tuple(local)

    def reference(self, span: Span, op: str, value: object, context: Context) -> None:
        if not isinstance(value, str) or not value.strip():
            self.diagnostics.append(
                Diagnostic(span, "GRAPH001", "expected a literal reference")
            )
        elif op.startswith("include_") or _dynamic(value):
            self.edges.append(Edge(span, op, None, context))
            self.diagnostics.append(
                Diagnostic(span, "GRAPH002", "dynamic reference", "unverified")
            )
        else:
            self.edges.append(Edge(span, op, value, context))

    def roles(self, values: Any, inherited: Context = ()) -> None:
        if not isinstance(values, list):
            raise ValueError
        for i, role in enumerate(values):
            line, col = cast(Any, values).lc.item(i)
            span = Span(self.path, line + 1, col + 1, col + 2)
            if isinstance(role, dict):
                self.role(
                    span,
                    "role",
                    role.get("role", role.get("name")),
                    role,
                    self.context(role, inherited),
                )
            else:
                self.role(span, "role", role, {}, inherited)

    def role(
        self, span: Span, op: str, name: object, args: dict[str, Any], context: Context
    ) -> None:
        if op == "include_role" or not isinstance(name, str) or _dynamic(name):
            self.reference(span, op, name, context)
            return
        if not name or "/" in name or name in (".", ".."):
            self.diagnostics.append(Diagnostic(span, "PATH001", "unsafe role name"))
            return
        for folder in ("tasks", "handlers", "meta"):
            if folder == "meta" or (folder == "handlers" and "handlers_from" not in args):
                self.edges.append(
                    Edge(span, "optional/" + folder, f"{name}/{folder}/main", context)
                )
                continue
            entry = args.get(folder + "_from", "main")
            if not isinstance(entry, str) or not entry:
                raise ValueError
            self.reference(span, op + "/" + folder, f"{name}/{folder}/{entry}", context)

    def sequence(self, items: Any, section: str, inherited: Context = ()) -> None:
        if not isinstance(items, list):
            raise ValueError
        for raw in items:
            if not isinstance(raw, dict) or not raw or not all(isinstance(k, str) for k in raw):
                raise ValueError
            context = self.context(raw, inherited)
            if section == "handlers":
                context += (Modifier(_position(self.path, raw, next(iter(raw))), "handlers"),)
            if "block" in raw:
                if set(raw).difference(Block.fattributes):
                    self.diagnostics.append(
                        Diagnostic(
                            _position(self.path, raw, "block"),
                            "TASK001",
                            "invalid block attribute or action",
                        )
                    )
                    continue
                for branch in BRANCHES:
                    if branch in raw:
                        branch_context = context
                        if branch != "block":
                            branch_context += (
                                Modifier(_position(self.path, raw, branch), branch),
                            )
                        self.sequence(raw[branch], section + "/" + branch, branch_context)
                continue
            span = _position(self.path, raw, next(iter(raw)))
            try:
                if any(k.startswith("__") for k in raw) or any(k in raw for k in BRANCHES):
                    raise ValueError
                # Normalization merges arguments into the action metadata.
                if any(
                    key in str(raw)
                    for key in (
                        "__ansible_module__",
                        "__ansible_module_original__",
                        "_uses_shell",
                    )
                ):
                    raise ValueError
                task = LintTask({**raw, LINE_NUMBER_KEY: span.line}, filename="input.yml")
                action = dict(task.normalized_task["action"]) if task.error is None else {}
                if task.error is not None:
                    raise ValueError
                original = action.pop("__ansible_module_original__")
                op = action.pop("__ansible_module__")
                key = (
                    original
                    if original in raw
                    else "action"
                    if "action" in raw
                    else "local_action"
                )
                span = _position(self.path, raw, key)
                arguments = json.dumps(action, sort_keys=True, allow_nan=False)
            except Exception:
                # Upstream exceptions may contain complete task values.
                self.diagnostics.append(
                    Diagnostic(span, "TASK001", "invalid or ambiguous action")
                )
                continue
            dynamic = _dynamic(arguments) or _dynamic(original)
            self.tasks.append(Task(span, section, op, original, arguments, dynamic, context))
            if dynamic:
                self.diagnostics.append(
                    Diagnostic(span, "TASK002", "templated action or arguments", "unverified")
                )
            op = op.removeprefix("ansible.legacy.")
            if op in IMPORTS:
                if op.endswith("_role"):
                    self.role(span, op, action.get("name"), action, context)
                else:
                    self.reference(
                        span, op, action.get("file", action.get("_raw_params")), context
                    )

    def read(self, data: Any, kind: Kind) -> None:
        if kind in ("tasks", "handlers"):
            self.sequence(data, kind)
        elif kind == "metadata":
            if not isinstance(data, dict):
                raise ValueError
            self.roles(data.get("dependencies", []))
        elif kind == "playbook":
            if not isinstance(data, list):
                raise ValueError
            for play in data:
                if not isinstance(play, dict):
                    raise ValueError
                context = self.context(play, (), play=True)
                self.play_context.extend(context)
                imports = [k for k in PLAY_IMPORTS if k in play]
                if imports:
                    invalid = [
                        key
                        for key in play
                        if key != imports[0]
                        and (key in PLAY_IMPORTS or key not in PlaybookInclude.fattributes)
                    ]
                    if invalid:
                        for key in invalid:
                            self.diagnostics.append(
                                Diagnostic(
                                    _position(self.path, play, key),
                                    "YAML001",
                                    "invalid import_playbook attribute",
                                )
                            )
                        continue
                    self.reference(
                        _position(self.path, play, imports[0]),
                        "import_playbook",
                        play[imports[0]],
                        context,
                    )
                    continue
                if "hosts" not in play or set(play).difference(Play.fattributes):
                    raise ValueError
                self.roles(play.get("roles", []), context)
                for section in SECTIONS:
                    self.sequence(play.get(section, []), section, context)


def parse(path: str, text: str, diagnostics: list[Diagnostic]) -> Artifact | None:
    reader = _Reader(path, diagnostics)
    start = Span(path, 1, 1, 2)
    if text.lstrip().startswith("$ANSIBLE_VAULT;"):
        if path in ("release.yml", "release.yaml"):
            diagnostics.append(Diagnostic(start, "DEC001", "encrypted declaration"))
        diagnostics.append(Diagnostic(start, "YAML003", "encrypted file skipped", "unverified"))
        return None
    try:
        data = _load(text)
        kind = _kind(path, data)
        reader.read(data, kind)
        declaration: Release | str | None = None
        if kind == "declaration":
            try:
                declaration = decode(data)
            except Invalid as exc:
                declaration = str(exc)
        shadow = reader.shadow or (kind == "variables" and _policy_keys(data))
        return Artifact(
            path,
            kind,
            tuple(reader.tasks),
            tuple(reader.edges),
            declaration,
            shadow,
            tuple(reader.play_context),
        )
    except MarkedYAMLError as exc:
        mark = exc.problem_mark
        if mark:
            start = Span(path, mark.line + 1, mark.column + 1, mark.column + 2)
        if isinstance(exc, DuplicateKeyError):
            diagnostics.append(Diagnostic(start, "YAML002", "duplicate key"))
            return None
    except Exception:
        # Never expose source text in parser failures.
        pass
    diagnostics.append(
        Diagnostic(start, "YAML001", "invalid or unsupported YAML or Ansible structure")
    )
    return None
