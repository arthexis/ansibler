"""Generate derived packaging, parser and CI pins from the runtime lock."""

import argparse
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
DIRECT = ("ansible-core", "ansible-lint", "ruamel.yaml", "cryptography")
PARSER = DIRECT[:3]


def generated() -> dict[Path, str]:
    runtime = {}
    for line in (ROOT / "requirements-runtime.txt").read_text().splitlines():
        if not line or line.startswith("#"):
            continue
        match = re.fullmatch(
            r"([A-Za-z0-9_.-]+)==([^\s]+)(?: --hash=sha256:[a-f0-9]{64})+", line
        )
        if not match:
            raise ValueError("Invalid runtime lock entry")
        name, version = match.groups()
        if name in runtime:
            raise ValueError(f"Duplicate runtime pin: {name}")
        runtime[name] = version
    metadata = ROOT / "pyproject.toml"
    dependencies = ", ".join(f'"{name}=={runtime[name]}"' for name in DIRECT)
    project = re.sub(
        r"^dependencies = .*",
        f"dependencies = [{dependencies}]",
        metadata.read_text(),
        flags=re.MULTILINE,
    )
    ci = ROOT / "requirements-ci.txt"
    # Non-runtime test/build tools remain independently pinned.
    tools = {}
    for line in (ROOT / "requirements-ci-tools.txt").read_text().splitlines():
        if line and not line.startswith("#"):
            name, version = line.split("==")
            if name in runtime:
                raise ValueError(f"CI-only tool duplicates runtime pin: {name}")
            tools[name] = version
    build = ", ".join(f'"{name}=={tools[name]}"' for name in ("setuptools", "wheel"))
    project = re.sub(r"^requires = .*", f"requires = [{build}]", project, flags=re.MULTILINE)
    ci_text = (
        "# Generated runtime pins plus independent CI-only tools; see bootstrap/sync_pins.py.\n"
    )
    ci_text += "".join(
        f"{name}=={version}\n"
        for name, version in sorted((runtime | tools).items(), key=lambda pair: pair[0].lower())
    )
    parser = (
        "# Generated from requirements-runtime.txt by bootstrap/sync_pins.py.\n"
        + "PINS = {"
        + ", ".join(f'"{name}": "{runtime[name]}"' for name in PARSER)
        + "}\n"
    )
    return {metadata: project, ci: ci_text, ROOT / "src/ansibler/pins.py": parser}


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true")
    args = parser.parse_args()
    drift = []
    for path, content in generated().items():
        if path.read_text() != content:
            if args.check:
                drift.append(str(path.relative_to(ROOT)))
            else:
                path.write_text(content)
    if drift:
        print("Derived pin drift: " + ", ".join(drift))
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
