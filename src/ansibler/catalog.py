"""Acquire trusted documentation before any project data reaches the scanner."""

from __future__ import annotations

import json
import subprocess
import sys
from collections.abc import Mapping
from dataclasses import dataclass, replace
from functools import lru_cache
from importlib.metadata import distribution, version
from pathlib import Path
from tempfile import TemporaryDirectory
from types import MappingProxyType
from typing import Any

from .pins import PINS

COLLECTION = "ansible.builtin"
# Only closed option sets. Open-ended actions such as set_fact stay unverified.
MODULES = tuple(
    sorted(
        """
    assert command copy debug fail fetch file find get_url group import_role
    import_tasks include_role include_tasks iptables lineinfile ping pip raw
    script service shell stat systemd_service template uri user wait_for
""".split()
    )
)


@dataclass(frozen=True)
class Option:
    name: str
    kind: str | None
    required: bool
    aliases: tuple[str, ...]
    choices: tuple[object, ...]
    elements: str | None
    children: tuple[Option, ...]


type Catalog = Mapping[str, tuple[Option, ...]]


def _options(data: dict[str, Any]) -> tuple[Option, ...]:
    return tuple(
        Option(
            name,
            item.get("type"),
            item.get("required", False),
            tuple(item.get("aliases", ())),
            tuple(item.get("choices", ())),
            item.get("elements"),
            _options(item.get("suboptions", {})),
        )
        for name, item in sorted(data.items())
    )


def _query(names: tuple[str, ...]) -> dict[str, Any]:
    with TemporaryDirectory(dir="/tmp") as directory:
        root = Path(directory)
        config = root / "ansible.cfg"
        config.write_text("[defaults]\n")
        empty = root / "empty"
        empty.mkdir()
        output = subprocess.check_output(
            [sys.executable, "-I", "-B", "-m", "ansible.cli.doc", "--json", *names],
            cwd=root,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=20,
            env={
                "HOME": directory,
                "TMPDIR": directory,
                "PATH": "/usr/bin:/bin",
                "ANSIBLE_CONFIG": str(config),
                "ANSIBLE_COLLECTIONS_PATH": str(empty),
                "ANSIBLE_COLLECTIONS_SCAN_SYS_PATH": "false",
                "ANSIBLE_LIBRARY": str(empty),
                "ANSIBLE_ACTION_PLUGINS": str(empty),
            },
        )
    result = json.loads(output)
    if not isinstance(result, dict) or set(result) != set(names):
        raise ValueError("incomplete documentation")
    return result


@lru_cache(maxsize=2)
def _batch(core_version: str, collection: str, modules: tuple[str, ...]) -> Catalog:
    # The builtin collection ships inside ansible-core and shares its version.
    if (core_version, collection, modules) != (PINS["ansible-core"], COLLECTION, MODULES):
        raise ValueError("unapproved catalog")
    names = tuple(f"{collection}.{module}" for module in modules)
    response = _query(names)
    base = Path(str(distribution("ansible-core").locate_file("ansible/modules"))).resolve()
    result = {}
    for name, module in zip(names, modules, strict=True):
        doc = response[name]["doc"]
        if (
            doc["collection"] != collection
            or doc["module"] != module
            or Path(doc["filename"]).resolve() != base / f"{module}.py"
        ):
            raise ValueError("unexpected documentation source")
        options = _options(doc["options"])
        if name == "ansible.builtin.debug":
            # Pinned core 2.21.7's trusted debug action uses a raw msg
            # argument, although its documentation reports str. A diagnostic
            # message can preserve an ordinary YAML mapping or sequence.
            # Do not generalize to other raw arguments or module effects.
            options = tuple(
                replace(option, kind="debug_message") if option.name == "msg" else option
                for option in options
            )
        if name == "ansible.builtin.include_tasks":
            # Pinned TaskInclude.check_options requires a dict for apply,
            # despite ansible-doc reporting str. This validates shape only;
            # inherited task keywords and their effects remain unverified.
            options = tuple(
                replace(option, kind="task_keyword_mapping")
                if option.name == "apply"
                else option
                for option in options
            )
        result[name] = options
    return MappingProxyType(result)


def catalog(lifecycle: Path | None = None, project: Path | None = None) -> Catalog:
    builtin = _batch(version("ansible-core"), COLLECTION, MODULES)
    if lifecycle is None:
        return builtin
    if project is None:
        raise ValueError("missing scan target")
    from .lifecycle_catalog import FQCN, documentation

    options = _options(documentation(lifecycle, project)["options"])
    return MappingProxyType({**builtin, FQCN: options})
