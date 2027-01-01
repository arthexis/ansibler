"""Static phase reachability. A documented argument never proves an effect."""

import json
import re
from collections.abc import Callable, Iterator
from dataclasses import replace

from .declaration import Phase, Release
from .model import Diagnostic, Edge, Graph, Span, Task

RULES = {
    "DEC001": "invalid release declaration or unsupported field",
    "DEC002": "duplicate resource, policy source or hook",
    "DEP003": "timer needs a declared service",
    "DEP005": "socket needs a declared service and a supported activation mapping",
    "REF001": "authority path references must match declared stores",
    "DEP001": "missing service dependency",
    "DEP002": "cyclic service dependency",
    "DB001": "store needs a declared owner and known writers",
    "DB002": "migration requires a known store and increasing versions",
    "DB003": "missing or unordered recovery gates",
    "SCOPE001": "missing, unsafe or incompatible hook path",
    "SCOPE002": "executable file outside declared hooks",
    "PATH002": "consumer entrypoint requires a stable alias and executable",
    "NODE001": "node selection belongs in authority data",
    "PHASE001": "potential mutation outside cut",
    "PHASE002": "unverified effect or dynamic reference blocks phase approval",
    "PHASE003": "execution context unresolved, including possible check mode override",
    "PHASE004": "migration reachable outside its declared cut entry",
    "SCOPE003": "write target outside declared service or staging scope",
    "PHASE005": "check_mode disabled, global check cannot establish safety",
    "SCOPE004": "only system manager units and daemon reload are supported",
    "ARG001": "copy cannot combine src and content",
    "ARG002": "systemd_service state requires a unit name",
}
READ = {
    "ansible.builtin.stat",
    "ansible.builtin.debug",
    "ansible.builtin.ping",
}
WRITE = {
    "ansible.builtin." + n
    for n in "copy file template pip apt service systemd_service user group lineinfile get_url fetch iptables".split()
}
IMPORT = {"ansible.builtin.import_tasks", "ansible.builtin.import_role"}

KNOWN_EFFECTS = READ | IMPORT | {"ansible.builtin.systemd_service", "ansible.builtin.copy"}


def check(graph: Graph) -> Graph:
    issues = set(graph.diagnostics)

    def report(span: Span, rule: str) -> None:
        issues.add(Diagnostic(span, rule, RULES[rule]))

    release = None
    reached: dict[str, set[Phase]] = {}
    declarations = [a for a in graph.artifacts if a.kind == "declaration"]
    if declarations:
        for artifact in graph.artifacts:
            if artifact.shadow_policy:
                report(Span(artifact.path, 1, 1, 2), "DEC002")
        doc = declarations[0]
        span = Span(doc.path, 1, 1, 2)
        if len(declarations) != 1 or doc.path not in {"release.yml", "release.yaml"}:
            report(span, "DEC002")
        elif isinstance(doc.declaration, Release):
            release = doc.declaration
            issues.update(_runtime_checks(release, span))
            reached = _phases(graph, release, span, report)
        else:
            report(span, doc.declaration or "DEC001")
    services = {service.name for service in release.services} if release else set()
    for artifact in graph.artifacts:
        phases = reached.get(artifact.path, set())
        for task in artifact.tasks:
            for rule in _task_rules(task, release, phases, services):
                report(task.span, rule)
    return replace(graph, diagnostics=tuple(sorted(issues)))


def _runtime_checks(release: Release, origin: Span) -> Iterator[Diagnostic]:
    if release.authority:
        yield Diagnostic(
            origin,
            "REF002",
            "authority profile and paths require runtime verification",
            "unverified",
        )
    if release.timers:
        yield Diagnostic(
            origin,
            "DEP004",
            "timer state and writer quiescence require runtime verification",
            "unverified",
        )
    if release.sockets:
        yield Diagnostic(
            origin,
            "DEP006",
            "socket state, active template instances and writer quiescence require runtime verification",
            "unverified",
        )
    if release.migrations:
        yield Diagnostic(
            origin, "DB004", "migration gates require runtime evidence", "unverified"
        )


def _phases(
    graph: Graph, release: Release, origin: Span, report: Callable[[Span, str], None]
) -> dict[str, set[Phase]]:
    """Propagate each phase through static edges, including shared imports."""
    docs = {a.path: a for a in graph.artifacts}
    reached: dict[str, set[Phase]] = {}
    pending = [(h.path, h.phase) for h in release.hooks]
    for hook in release.hooks:
        if hook.path not in docs or docs[hook.path].kind not in ("tasks", "playbook"):
            report(origin, "SCOPE001")
    while pending:
        path, phase = pending.pop()
        if path not in docs:
            continue
        phases = reached.setdefault(path, set())
        if phase in phases:
            continue
        phases.add(phase)
        artifact = docs[path]
        if path.startswith("migrations/") and (
            phase != "cut" or not any(path == m.hook for m in release.migrations)
        ):
            report(origin, "PHASE004")
        nodes: tuple[Edge | Task, ...] = (*artifact.edges, *artifact.tasks)
        modifiers = set(artifact.play_context)
        for node in nodes:
            modifiers.update(node.context)
        for mod in modifiers:
            rule = {"node_selector": "NODE001", "check_disabled": "PHASE005"}.get(
                mod.keyword, "PHASE003"
            )
            report(mod.span, rule)
        for edge in artifact.edges:
            if edge.target is None:
                report(edge.span, "PHASE002")
            else:
                pending.append((edge.target, phase))
    for a in graph.artifacts:
        if a.kind in ("playbook", "tasks", "handlers", "metadata") and a.path not in reached:
            report(Span(a.path, 1, 1, 2), "SCOPE002")
    return reached


def _task_rules(
    task: Task, release: Release | None, phases: set[Phase], services: set[str]
) -> Iterator[str]:
    """Arguments apply globally. Effects apply to reachable tasks in every phase."""
    args = json.loads(task.arguments_json)
    if task.original == "ansible.builtin.copy" and {"src", "content"} <= args.keys():
        yield "ARG001"
    if (
        task.original == "ansible.builtin.systemd_service"
        and "state" in args
        and not any(args.get(k) for k in ("name", "service", "unit"))
    ):
        if not any(m.keyword == "module_defaults" for m in task.context) and not task.templated:
            yield "ARG002"
    if not phases or release is None:
        return
    if task.original == "ansible.builtin.systemd_service":
        if args.get("scope", "system") != "system" or any(
            args.get(k, False) is not False for k in ("daemon_reexec", "daemon-reexec")
        ):
            yield "SCOPE004"
        names = [args[k] for k in ("name", "service", "unit") if k in args]
        if any(
            not isinstance(n, str) or n.removesuffix(".service") not in services for n in names
        ):
            yield "SCOPE003"
    if task.original == "ansible.builtin.copy":
        dest = args.get("dest")
        if not isinstance(dest, str) or not re.fullmatch(
            rf"/srv/{release.provider}/staging/[a-zA-Z0-9_-]+", dest
        ):
            yield "SCOPE003"
        if "content" not in args or "validate" in args:
            yield "PHASE002"
    if task.original == "ansible.builtin.debug" and "var" in args:
        yield "PHASE002"
    if task.original in WRITE and phases != {"cut"}:
        yield "PHASE001"
    if task.templated or task.original not in KNOWN_EFFECTS:
        yield "PHASE002"
