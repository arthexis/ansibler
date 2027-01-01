"""Exercise a built wheel through the real local playbook and installed command."""

import json
import os
import shutil
import subprocess
import sys
from importlib.metadata import requires
from pathlib import Path
from tempfile import TemporaryDirectory

from packaging.requirements import Requirement
from packaging.utils import canonicalize_name

ROOT = Path(__file__).resolve().parents[2]


def snapshot(tree: Path) -> dict[Path, tuple[bytes, int, int]]:
    result = {}
    for path in [tree, *tree.rglob("*")]:
        info = path.lstat()
        assert not path.is_symlink()
        result[path.relative_to(tree)] = (
            path.read_bytes() if path.is_file() else b"",
            info.st_ino,
            info.st_mtime_ns,
        )
    return result


def install_command(source: Path, wheel: Path, target: Path) -> list[str]:
    target.mkdir(mode=0o700)
    return [
        "ansible-playbook",
        "-i",
        "localhost,",
        str(source / "ansible/install.yml"),
        "-e",
        json.dumps(
            {
                "ansibler_target": str(target),
                "ansibler_wheel": str(wheel),
                "ansibler_wheelhouse": str(ROOT / "wheelhouse"),
            }
        ),
    ]


def local_core_only(bundle: Path, work: Path) -> Path:
    """A separately administered controller does not need the Ansibler product."""
    lock = bundle / "wheelhouse/requirements-runtime.txt"
    pins: dict[str, str] = {
        canonicalize_name(line.split("==", 1)[0]): line
        for line in lock.read_text().splitlines()
        if line and not line.startswith("#")
    }
    pending = [Requirement("ansible-core")]
    seen: set[str] = set()
    while pending:
        item = pending.pop()
        if item.marker is not None and not item.marker.evaluate({"extra": ""}):
            continue
        name = canonicalize_name(item.name)
        if name not in seen:
            seen.add(name)
            pending.extend(Requirement(value) for value in requires(item.name) or ())
    core_lock = work / "local-core.requirements"
    core_lock.write_text("\n".join(pins[name] for name in sorted(seen)) + "\n")
    local = work / "local-core"
    subprocess.run([sys.executable, "-I", "-m", "venv", str(local)], check=True)
    executable = local / "bin/python"
    subprocess.run(
        [
            str(executable),
            "-I",
            "-m",
            "pip",
            "install",
            "--isolated",
            "--no-index",
            "--only-binary=:all:",
            "--require-hashes",
            "--find-links",
            str(bundle / "wheelhouse"),
            "-r",
            str(core_lock),
        ],
        check=True,
    )
    subprocess.run(
        [
            str(executable),
            "-I",
            "-B",
            "-c",
            "import importlib.util as u; assert u.find_spec('ansibler') is None; "
            "assert u.find_spec('ansiblelint') is None",
        ],
        check=True,
    )
    return executable


def verify_self_deploy(wheel: Path, work: Path, target: Path) -> None:
    # An exported deployment bundle is sufficient: it has no Git checkout or
    # source build environment. Only the base Python (no installed CLI) is exposed.
    bundle = work / "bundle"
    bundle.mkdir()
    shutil.copy2(ROOT / "deploy.sh", bundle)
    shutil.copytree(ROOT / "bootstrap", bundle / "bootstrap")
    shutil.copytree(ROOT / "ansible", bundle / "ansible")
    shutil.copytree(ROOT / "wheelhouse", bundle / "wheelhouse")
    (bundle / "dist").mkdir()
    shutil.copy2(wheel, bundle / "dist")
    tools = work / "tools"
    tools.mkdir()
    (tools / "python3.12").symlink_to(Path(sys.executable).resolve())
    journal = work / "journal-warnings"
    logger = tools / "logger"
    logger.write_text('#!/bin/sh\nprintf "%s\\n" "$*" >> "$ANSIBLER_TEST_JOURNAL"\n')
    logger.chmod(0o700)
    env = dict(os.environ, PATH=f"{tools}:/usr/bin:/bin")
    env.pop("ANSIBLER_CONTROLLER_PYTHON", None)
    env["ANSIBLER_TEST_JOURNAL"] = str(journal)
    assert shutil.which("ansibler", path=env["PATH"]) is None
    assert shutil.which("ansible-playbook", path=env["PATH"]) is None
    command = [str(bundle / "deploy.sh"), str(target)]
    subprocess.run(command, env=env, cwd=work, check=True)
    again = subprocess.run(
        command, env=env, cwd=work, check=True, capture_output=True, text=True
    )
    assert "changed=0" in again.stdout, again.stdout
    assert "isolated offline environment" in again.stderr, again.stderr
    warnings = journal.read_text().splitlines()
    assert len(warnings) == 2 and all("user.warning -t ansibler" in row for row in warnings)
    assert all("bundled wheels temporarily" in row for row in warnings)
    assert all(
        "Ansible core missing" in row and "Required: Python 3.11/3.12/3.13, ansible-core" in row
        for row in warnings
    )
    compatible = dict(env, ANSIBLER_CONTROLLER_PYTHON=sys.executable)
    reused = subprocess.run(
        command, env=compatible, cwd=work, check=True, capture_output=True, text=True
    )
    assert "compatible installed environment" in reused.stderr, reused.stderr
    assert "changed=0" in reused.stdout, reused.stdout
    assert journal.read_text().splitlines() == warnings
    controller = local_core_only(bundle, work)
    local = subprocess.run(
        command,
        env=dict(env, ANSIBLER_CONTROLLER_PYTHON=str(controller)),
        cwd=work,
        check=True,
        capture_output=True,
        text=True,
    )
    assert "compatible installed environment" in local.stderr, local.stderr
    assert "changed=0" in local.stdout, local.stdout
    assert journal.read_text().splitlines() == warnings
    subprocess.run([str(target / "venv/bin/ansibler"), "--version"], cwd=work, check=True)


def verify(wheel: Path, work: Path) -> None:
    target = work / "private"
    play = install_command(ROOT, wheel, target)
    # Reject a redirected venv even inside a private directory.
    link = target / "venv"
    link.symlink_to(work / "outside")
    rejected = subprocess.run(play, cwd=work, capture_output=True, text=True)
    assert rejected.returncode != 0 and "ansibler_environment.stat.isdir" in rejected.stdout, (
        rejected
    )
    assert not (work / "outside").exists()
    link.unlink()
    verify_self_deploy(wheel, work, target)

    first = work / "first"
    verify_generation(target, first)
    # One bounded second generation, using the playbook emitted by the first CLI.
    second_target = work / "second-private"
    subprocess.run(install_command(first, wheel, second_target), cwd=work, check=True)
    second = work / "second"
    verify_generation(second_target, second)
    verify_scan(second_target, work)
    verify_customizations(second_target, second)


def verify_scan(target: Path, work: Path) -> None:
    cli = str(target / "venv/bin/ansibler")
    source = ROOT / "ansible"
    before = snapshot(source)
    command = [cli, "check", str(source), "--json"]
    output = subprocess.check_output(command, cwd=work)
    assert subprocess.check_output(command, cwd=work) == output
    assert json.loads(output)["summary"] == {
        "files": 1,
        "tasks": 8,
        "errors": 0,
        "unverified": 12,
    }
    rules = [item["rule"] for item in json.loads(output)["diagnostics"]]
    assert rules.count("TASK003") == 7 and rules.count("TASK002") == 5
    assert snapshot(source) == before

    broken = shutil.copytree(source, work / "invalid")
    play = broken / "install.yml"
    line = len(play.read_text().splitlines()) + 1
    with play.open("a") as stream:
        stream.write("    - ansible.builtin.import_tasks: missing.yml\n")
        stream.write("    - ansible.builtin.stat: {path: /tmp, follow: invalid}\n")
    before = snapshot(broken)
    invalid = subprocess.run([cli, "check", str(broken), "-j"], cwd=work, capture_output=True)
    assert invalid.returncode == 1, invalid
    errors = [d for d in json.loads(invalid.stdout)["diagnostics"] if d["level"] == "error"]
    assert [e["rule"] for e in errors] == ["GRAPH003", "MOD004"], errors
    assert errors[1]["span"] == {
        "path": "install.yml",
        "line": line + 1,
        "column": 7,
        "end_column": 27,
    }
    assert errors[0]["span"] == {
        "path": "install.yml",
        "line": line,
        "column": 7,
        "end_column": 35,
    }
    assert snapshot(broken) == before


def verify_generation(target: Path, project: Path) -> None:
    work = project.parent
    cli = str(target / "venv/bin/ansibler")
    subprocess.run([cli, "--version"], cwd=work, check=True)
    project.mkdir()
    write = [cli, "init", str(project), "--write", "--json"]
    subprocess.run(write, cwd=work, check=True)
    before = snapshot(project)
    expected = snapshot(ROOT / "ansible")
    assert {p: v[0] for p, v in before.items() if p != Path(".")} == {
        Path("ansible") / p: v[0] for p, v in expected.items()
    }
    for _ in range(2):
        result = subprocess.check_output(write, cwd=work, text=True)
        assert [item["status"] for item in json.loads(result)["files"]] == ["matching"] * 2
        assert snapshot(project) == before
    subprocess.run([cli, "init", str(ROOT), "--check"], check=True, cwd=work)
    subprocess.run(
        ["ansible-playbook", "-i", "localhost,", "--syntax-check", "ansible/install.yml"],
        check=True,
        cwd=project,
    )


def verify_customizations(target: Path, project: Path) -> None:
    managed = project / "ansible"
    (managed / "custom.yml").write_text("---\nlocal_option: true\n")
    hooks = managed / "hooks"
    hooks.mkdir()
    (hooks / "notes.md").write_text("Keep these local instructions.\n")
    write = [str(target / "venv/bin/ansibler"), "init", "--write", "--json"]
    customized = snapshot(project)
    result = subprocess.check_output(write, cwd=project, text=True)
    assert [item["status"] for item in json.loads(result)["files"]] == ["matching"] * 2
    assert snapshot(project) == customized

    # A missing earlier output must not be recreated before the conflict is detected.
    (managed / "README.md").unlink()
    with (managed / "install.yml").open("a") as playbook:
        playbook.write("# Local customization\n")
    conflicted = snapshot(project)
    rejected = subprocess.run(write, cwd=project, capture_output=True, text=True)
    assert rejected.returncode == 1, rejected
    assert {item["path"]: item["rule_id"] for item in json.loads(rejected.stdout)["files"]} == {
        "ansible/README.md": "INIT001",
        "ansible/install.yml": "INIT002",
    }
    assert snapshot(project) == conflicted


if __name__ == "__main__":
    (artifact,) = sys.argv[1:]
    with TemporaryDirectory() as temp:
        verify(Path(artifact).resolve(strict=True), Path(temp))
