"""Exercise a built wheel through the real local playbook and installed command."""

import json
import subprocess
import sys
from pathlib import Path
from tempfile import TemporaryDirectory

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


def verify(wheel: Path, work: Path) -> None:
    target = work / "private"
    target.mkdir(mode=0o700)
    play = [
        "ansible-playbook",
        "-i",
        "localhost,",
        str(ROOT / "ansible/install.yml"),
        "-e",
        json.dumps({"ansibler_target": str(target), "ansibler_wheel": str(wheel)}),
    ]
    # Reject a redirected venv even inside a private directory.
    link = target / "venv"
    link.symlink_to(work / "outside")
    rejected = subprocess.run(play, cwd=work, capture_output=True, text=True)
    assert rejected.returncode != 0 and "ansibler_environment.stat.isdir" in rejected.stdout, (
        rejected
    )
    assert not (work / "outside").exists()
    link.unlink()
    subprocess.run(play, cwd=work, check=True)
    again = subprocess.run(play, cwd=work, check=True, capture_output=True, text=True)
    assert "changed=0" in again.stdout, again.stdout

    cli = str(target / "venv/bin/ansibler")
    subprocess.run([cli, "--version"], cwd=work, check=True)
    project = work / "fresh"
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


if __name__ == "__main__":
    (artifact,) = sys.argv[1:]
    with TemporaryDirectory() as temp:
        verify(Path(artifact).resolve(strict=True), Path(temp))
