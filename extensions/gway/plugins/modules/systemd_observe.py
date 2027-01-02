#!/usr/bin/python
"""Read an explicitly named local service's bounded systemd state."""

from __future__ import annotations

import re
import subprocess
from typing import Any

DOCUMENTATION = """
module: systemd_observe
short_description: Read the effective state of explicit local services
description:
  - Uses systemctl show only, never changes a unit or authorizes an operation.
  - Requires exact service identities and a complete result for each.
  - The observation is instantaneous; callers must retain their existing
    rechecks, health checks, and writer fences.
version_added: '0.3.2'
author: Ansibler contributors
options:
  units:
    type: list
    elements: str
    required: true
    description: Explicit service unit names, no patterns or discovery.
attributes:
  check_mode:
    support: full
"""

EXAMPLES = """
- name: Observe product-owned units
  ansibler.gway.systemd_observe:
    units: [example.service, example-worker.service]
  register: observed
"""

RETURN = """
observed:
  description: Complete effective state keyed by exact unit identity.
  type: dict
  returned: success
"""

FIELDS = ("Id", "LoadState", "ActiveState", "SubState", "Type", "UnitFileState", "MainPID")
UNIT = re.compile(r"[A-Za-z0-9][A-Za-z0-9_.-]{0,127}\.service", re.ASCII)


def requested(units: list[str]) -> tuple[str, ...]:
    if not 1 <= len(units) <= 16 or len(set(units)) != len(units):
        raise ValueError("invalid unit list")
    if not all(UNIT.fullmatch(unit) for unit in units):
        raise ValueError("invalid service name")
    return tuple(units)


def parse_observation(raw: str, units: tuple[str, ...]) -> dict[str, dict[str, str]]:
    if len(raw) > 16384:
        raise ValueError("oversized observation")
    result: dict[str, dict[str, str]] = {}
    for block in raw.strip("\n").split("\n\n"):
        values: dict[str, str] = {}
        for line in block.splitlines():
            key, separator, value = line.partition("=")
            if not separator or key not in FIELDS or key in values or len(value) > 256:
                raise ValueError("invalid property response")
            values[key] = value
        if set(values) != set(FIELDS):
            raise ValueError("incomplete property response")
        identity = values["Id"]
        if identity not in units or identity in result:
            raise ValueError("unexpected service identity")
        if not values["LoadState"] or not values["ActiveState"]:
            raise ValueError("missing effective state")
        if not values["MainPID"].isascii() or not values["MainPID"].isdigit():
            raise ValueError("invalid process identity")
        result[identity] = values
    if set(result) != set(units):
        raise ValueError("missing service")
    return result


def observe(units: list[str]) -> dict[str, dict[str, str]]:
    names = requested(units)
    result = subprocess.run(
        [
            "/usr/bin/systemctl",
            "show",
            "--all",
            "--no-pager",
            "--property=" + ",".join(FIELDS),
            "--",
            *names,
        ],
        text=True,
        capture_output=True,
        check=True,
        timeout=10,
    )
    return parse_observation(result.stdout, names)


def main() -> None:
    from ansible.module_utils.basic import AnsibleModule  # type: ignore[import-untyped]

    module = AnsibleModule(
        argument_spec={"units": {"type": "list", "elements": "str", "required": True}},
        supports_check_mode=True,
    )
    try:
        result: dict[str, Any] = {"changed": False, "observed": observe(module.params["units"])}
    except (OSError, ValueError, subprocess.SubprocessError, UnicodeError):
        module.fail_json(
            changed=False, msg="Local systemd observation unavailable or incomplete"
        )
        return
    module.exit_json(**result)


if __name__ == "__main__":
    main()
