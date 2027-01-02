"""Check only documented literal evidence. Never emit input keys or values."""

import json
from dataclasses import replace
from typing import Any

from .catalog import Catalog, Option
from .model import Diagnostic, Graph, Task


def _template(value: object) -> bool:
    return isinstance(value, str) and any(token in value for token in ("{{", "{%", "{#"))


def _type_issue(kind: str | None, value: object) -> str | None:
    if _template(value):
        return None  # TASK002 already records the unresolved argument.
    if kind == "debug_message":
        return None  # Catalog assigns this only to trusted builtin debug.msg.
    if kind == "task_keyword_mapping":
        return "MOD007" if isinstance(value, dict) else "MOD004"
    if kind in (None, "raw") or value is None:
        return "MOD007"
    if kind == "list":
        if isinstance(value, list):
            return None
        return "MOD007" if isinstance(value, str) else "MOD004"
    if kind == "dict":
        return None if isinstance(value, dict) else "MOD004"
    if isinstance(value, (dict, list)):
        return "MOD004"
    if kind in ("str", "path"):
        return None if isinstance(value, str) else "MOD007"
    if kind == "bool":
        if type(value) is bool:
            return None
        return (
            "MOD007"
            if str(value).lower()
            in {"yes", "no", "true", "false", "0", "1", "on", "off", "y", "n", "t", "f"}
            else "MOD004"
        )
    if kind in ("int", "float"):
        if type(value) is int or (kind == "float" and type(value) is float):
            return None
        if isinstance(value, str):
            try:
                int(value) if kind == "int" else float(value)
            except ValueError:
                return "MOD004"
    return "MOD007"


MESSAGES = {
    "MOD001": "action identity or contract outside vetted catalog",
    "MOD002": "undocumented option",
    "MOD003": "required option missing",
    "MOD004": "incompatible literal type",
    "MOD005": "literal outside documented choices",
    "MOD006": "duplicate option or alias",
    "MOD007": "type, defaults or argument expansion unverified",
    "MOD008": "expected one nonempty command form",
}


class _Validator:
    def __init__(self, task: Task, inherited_defaults: bool) -> None:
        self.inherited_defaults = inherited_defaults
        self.task = task
        self.issues: set[Diagnostic] = set()

    def report(self, rule: str, field: str = "") -> None:
        # Only field names from the trusted documentation may reach a diagnostic.
        message = MESSAGES[rule] + (f" ({field})" if field else "")
        self.issues.add(
            Diagnostic(
                self.task.span,
                rule,
                message,
                "unverified" if rule in {"MOD001", "MOD007"} else "error",
            )
        )

    def value(self, option: Option, value: Any, field: str) -> None:
        if _template(value):
            return
        if field == "argv" and not isinstance(value, list):
            self.report("MOD004", field)
            return
        issue = _type_issue(option.kind, value)
        if issue:
            self.report(issue, field)
            return
        if option.choices and value not in option.choices:
            self.report("MOD005", field)
        for item in value if isinstance(value, list) else [value]:
            if option.elements:
                issue = _type_issue(option.elements, item)
                if issue:
                    self.report(issue, field)
                    continue
            if option.children and isinstance(item, dict):
                self.mapping(option.children, item, field + ".")

    def mapping(
        self, options: tuple[Option, ...], args: dict[str, Any], prefix: str = ""
    ) -> None:
        lookup = {k: o for o in options for k in (o.name, *o.aliases)}
        seen = set()
        unresolved = False
        for key, value in args.items():
            if _template(key) or (
                key in ("_variable_params", "_raw_params") and _template(value)
            ):
                unresolved = True
                self.report("MOD007")
                continue
            if key in ("free_form", "free-form"):
                self.report("MOD002")
                continue
            if key == "_raw_params":
                key = "free_form" if "free_form" in lookup else "free-form"
            option = lookup.get(key)
            if not option:
                self.report("MOD002")
                continue
            field = prefix + option.name
            if option.name in seen:
                self.report("MOD006", field)
            seen.add(option.name)
            if key in ("free_form", "free-form"):
                option = replace(option, kind="str")
            self.value(option, value, field)

        defaults = not prefix and (
            self.inherited_defaults
            or any(m.keyword == "module_defaults" for m in self.task.context)
        )
        for option in options:
            if option.required and option.name not in seen:
                self.report(
                    "MOD007" if unresolved or defaults else "MOD003", prefix + option.name
                )
        if not prefix and self.task.original == "ansible.builtin.command":
            if "free_form" in args or "free-form" in args:
                return
            forms = [args[k] for k in ("cmd", "argv", "_raw_params") if k in args]
            if not forms and (unresolved or defaults):
                self.report("MOD007")
            elif (
                len(forms) != 1
                or not forms[0]
                or (isinstance(forms[0], str) and not forms[0].strip())
            ):
                self.report("MOD008")


def _possible_defaults(graph: Graph) -> set[str]:
    """A caller may supply required arguments through a chain of static imports."""
    docs = {a.path: a for a in graph.artifacts}
    pending = [
        e.target
        for a in graph.artifacts
        for e in a.edges
        if e.target and any(m.keyword == "module_defaults" for m in e.context)
    ]
    reached: set[str] = set()
    while pending:
        path = pending.pop()
        if path in reached or path not in docs:
            continue
        reached.add(path)
        pending.extend(e.target for e in docs[path].edges if e.target)
    return reached


def validate(graph: Graph, catalog: Catalog) -> Graph:
    defaults = _possible_defaults(graph)
    issues = list(graph.diagnostics)
    for artifact in graph.artifacts:
        for task in artifact.tasks:
            validator = _Validator(task, artifact.path in defaults)
            options = catalog.get(task.original)
            if options is None:
                validator.report("MOD001")
            else:
                validator.mapping(options, json.loads(task.arguments_json))
            issues.extend(validator.issues)
    return replace(graph, diagnostics=tuple(sorted(issues)))
