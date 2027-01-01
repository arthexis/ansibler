"""Closed versioned release declaration. No interpolation or external references."""

import re
from dataclasses import dataclass
from graphlib import CycleError, TopologicalSorter
from typing import Any, Literal

type Phase = Literal["pre_cut", "cut", "post_cut"]
PHASES: tuple[Phase, ...] = ("pre_cut", "cut", "post_cut")


@dataclass(frozen=True)
class Service:
    name: str
    needs: tuple[str, ...]


@dataclass(frozen=True)
class Store:
    name: str
    owner: str
    writers: tuple[str, ...]


@dataclass(frozen=True)
class Migration:
    store: str
    source: int
    target: int
    hook: str


@dataclass(frozen=True)
class Hook:
    phase: Phase
    path: str


@dataclass(frozen=True)
class Timer:
    name: str
    service: str


@dataclass(frozen=True)
class Socket:
    name: str
    service: str
    accept: bool


@dataclass(frozen=True)
class Authority:
    profile: str
    paths: tuple[tuple[str, str], ...]


@dataclass(frozen=True)
class Release:
    version: int
    authority: Authority | None
    timers: tuple[Timer, ...]
    sockets: tuple[Socket, ...]
    provider: str
    revision: str
    services: tuple[Service, ...]
    stores: tuple[Store, ...]
    migrations: tuple[Migration, ...]
    hooks: tuple[Hook, ...]
    entrypoints: tuple[str, ...]


class Invalid(ValueError):
    pass


def require(condition: bool, rule: str = "DEC001") -> None:
    if not condition:
        raise Invalid(rule)


def record(value: Any, fields: str) -> None:
    require(isinstance(value, dict) and set(value) == set(fields.split()))


def identifier(value: Any) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-z][a-z0-9_-]{0,62}", value):
        raise Invalid("DEC001")
    return value


def strings(value: Any) -> tuple[str, ...]:
    require(isinstance(value, list) and all(isinstance(x, str) for x in value))
    require(len(value) == len(set(value)), "DEC002")
    return tuple(value)


def resources(value: Any) -> dict[str, Any]:
    if not isinstance(value, dict) or len(value) > 256:
        raise Invalid("DEC001")
    return {identifier(k): v for k, v in value.items()}


def decode(data: Any) -> Release:
    require(
        isinstance(data, dict)
        and type(data.get("version")) is int
        and data["version"] in (1, 2, 3)
    )
    version = data["version"]
    fields = "version provider revision services stores migrations hooks entrypoints"
    record(
        data,
        fields
        + (" authority timers" if version >= 2 else "")
        + (" sockets" if version == 3 else ""),
    )
    provider = identifier(data["provider"])
    revision = data["revision"]
    require(
        isinstance(revision, str)
        and bool(re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}", revision))
    )
    services = []
    raw = resources(data["services"])
    for name, item in raw.items():
        record(item, "needs")
        needs = strings(item["needs"])
        require(set(needs) <= raw.keys(), "DEP001")
        services.append(Service(name, needs))
    try:
        tuple(TopologicalSorter({s.name: s.needs for s in services}).static_order())
    except CycleError:
        raise Invalid("DEP002") from None
    stores = []
    databases = resources(data["stores"])
    for name, item in databases.items():
        record(item, "owner writers")
        owner = identifier(item["owner"])
        writers = strings(item["writers"])
        require(owner in raw and bool(writers) and set(writers) <= raw.keys(), "DB001")
        stores.append(Store(name, owner, writers))
    authority = None
    timers = []
    sockets = []
    if version >= 2:
        refs = data["authority"]
        record(refs, "profile paths")
        paths = resources(refs["paths"])
        require(set(paths) == set(databases), "REF001")
        authority = Authority(
            identifier(refs["profile"]), tuple((k, identifier(v)) for k, v in paths.items())
        )
        for timer, definition in resources(data["timers"]).items():
            record(definition, "service")
            service = identifier(definition["service"])
            require(service in raw, "DEP003")
            timers.append(Timer(timer, service))
    if version == 3:
        for socket, definition in resources(data["sockets"]).items():
            record(definition, "service accept")
            service = identifier(definition["service"])
            accept = definition["accept"]
            require(service in raw and type(accept) is bool, "DEP005")
            # Accept=yes represents the default systemd template family, e.g.
            # drive.socket -> drive@*.service, not a literal live member.
            # Alternate unit-name mappings must be modeled separately.
            require(not accept or socket == service, "DEP005")
            sockets.append(Socket(socket, service, accept))
    migrations = []
    for name, item in resources(data["migrations"]).items():
        record(item, "source target gates")
        start, end = item["source"], item["target"]
        require(
            name in databases and type(start) is int and type(end) is int and 0 <= start < end,
            "DB002",
        )
        require(
            item["gates"] == ["fence", "quiesce", "backup", "verify", "rollback_ready"], "DB003"
        )
        migrations.append(Migration(name, start, end, f"migrations/{revision}/{name}/main.yml"))
    hooks = []
    record(data["hooks"], " ".join(PHASES))
    for phase in PHASES:
        for path in strings(data["hooks"][phase]):
            require(
                bool(re.fullmatch(r"hooks/(?:[a-z0-9_-]+/)*[a-z0-9_-]+[.]ya?ml", path)),
                "SCOPE001",
            )
            hooks.append(Hook(phase, path))
    require(len({h.path for h in hooks}) == len(hooks), "DEC002")
    hooks.extend(Hook("cut", m.hook) for m in migrations)
    require(bool(hooks))
    entries = strings(data["entrypoints"])
    for entry in entries:
        require(
            bool(re.fullmatch(r"(current|previous)/(?:bin/[a-z][a-z_-]*|run[.]py)", entry))
            and (entry.endswith("/run.py") or revision not in entry.split("/")[-1])
            and not re.search(r"(?:^|[-_/])[a-f]{7,}(?:[-_]|$)", entry),
            "PATH002",
        )
    return Release(
        version,
        authority,
        tuple(timers),
        tuple(sockets),
        provider,
        revision,
        tuple(services),
        tuple(stores),
        tuple(migrations),
        tuple(hooks),
        entries,
    )
