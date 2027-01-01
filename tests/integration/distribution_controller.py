"""Run the real standalone bundle with a distribution-managed controller."""

import os
import subprocess
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    # The test is run in a disposable Ubuntu Noble image, not a real node.
    assert os.getuid() != 0
    system = subprocess.check_output(
        [
            "/usr/bin/python3.12",
            "-I",
            "-B",
            "-c",
            "import importlib.metadata as m; print(m.version('ansible-core'))",
        ],
        text=True,
    ).strip()
    print(f"Noble installed ansible-core: {system}")
    assert system.startswith("2.16."), system
    with tempfile.TemporaryDirectory() as temporary:
        work = Path(temporary)
        target = work / "install"
        env = dict(os.environ)
        env["ANSIBLER_CONTROLLER_PYTHON"] = "/usr/bin/python3.12"
        for run in range(2):
            completed = subprocess.run(
                [str(ROOT / "deploy.sh"), str(target)],
                cwd=work,
                env=env,
                check=True,
                capture_output=True,
                text=True,
            )
            print(completed.stdout)
            print(completed.stderr)
            assert "Ansible core version incompatible" in completed.stderr
            assert "using bundled wheels temporarily" in completed.stderr
            assert "Required: Python 3.12, ansible-core" in completed.stderr
            if run == 1:
                assert "changed=0" in completed.stdout
        subprocess.run([str(target / "venv/bin/ansibler"), "--version"], check=True)
        after = subprocess.check_output(
            [
                "/usr/bin/python3.12",
                "-I",
                "-B",
                "-c",
                "import importlib.metadata as m; print(m.version('ansible-core'))",
            ],
            text=True,
        ).strip()
        assert system == after


if __name__ == "__main__":
    main()
