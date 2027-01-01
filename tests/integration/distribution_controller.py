"""Run the real standalone bundle with distribution-managed controllers."""

import json
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import TypedDict, cast

ROOT = Path(__file__).resolve().parents[2]
PROFILES = {
    "noble": ("/usr/bin/python3.12", [3, 12], "2.16.", None),
    "bookworm": ("/usr/bin/python3", [3, 11], "2.14.", None),
    "trixie": ("/usr/bin/python3", [3, 13], "2.19.", None),
}


class Observation(TypedDict):
    python: list[int]
    core: str


def observed(executable: str) -> Observation:
    return cast(
        Observation,
        json.loads(
            subprocess.check_output(
                [
                    executable,
                    "-I",
                    "-B",
                    "-c",
                    "import importlib.metadata as m, json, sys; "
                    "print(json.dumps({'python': list(sys.version_info[:2]), "
                    "'core': m.version('ansible-core')}))",
                ],
                text=True,
            )
        ),
    )


def main() -> None:
    # Disposable CI images only, never a real node.
    assert os.getuid() != 0
    (profile,) = sys.argv[1:]
    executable, python, core, reason = PROFILES[profile]
    system = observed(executable)
    print(f"{profile} installed controller: {system}")
    assert system["python"] == python and system["core"].startswith(core), system
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        target = work / "install"
        env = dict(os.environ, ANSIBLER_CONTROLLER_PYTHON=executable)
        for run in range(2):
            completed = subprocess.run(
                [str(ROOT / "deploy.sh"), str(target)],
                cwd=work,
                env=env,
                capture_output=True,
                text=True,
            )
            print(completed.stdout)
            print(completed.stderr)
            assert completed.returncode == 0, completed.stderr
            if reason is None:
                assert "compatible installed environment" in completed.stderr
                assert "using bundled wheels temporarily" not in completed.stderr
            else:
                assert reason in completed.stderr
                assert "using bundled wheels temporarily" in completed.stderr
                assert "ansible-core >= 2.14" in completed.stderr
            if run == 1:
                assert "changed=0" in completed.stdout
        subprocess.run([str(target / "venv/bin/ansibler"), "--version"], check=True)
        assert system == observed(executable)


if __name__ == "__main__":
    main()
