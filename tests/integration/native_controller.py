"""Native architecture fixtures: no host deployment, network, or privileged execution."""

import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]


def main() -> None:
    (profile,) = sys.argv[1:]
    assert os.getuid() != 0
    with tempfile.TemporaryDirectory() as directory:
        work = Path(directory)
        target = work / "install"
        env = dict(os.environ, PATH="/usr/bin:/bin")
        env.pop("ANSIBLER_CONTROLLER_PYTHON", None)
        command = [str(ROOT / "deploy.sh"), str(target)]
        if profile == "bookworm":
            assert shutil.which("python3.12", path=env["PATH"]) is None
            unsupported = subprocess.run(command, env=env, capture_output=True, text=True)
            assert unsupported.returncode != 0, unsupported
            assert "No qualified Python interpreter" in unsupported.stderr, unsupported.stderr
            assert not target.exists()
            env["ANSIBLER_CONTROLLER_PYTHON"] = "/usr/local/bin/python3.12"
        for run in range(2):
            result = subprocess.run(
                command, env=env, capture_output=True, text=True, check=True
            )
            print(result.stdout, result.stderr)
            if profile == "bookworm":
                assert "using bundled wheels temporarily" in result.stderr
                assert "isolated offline environment" in result.stderr
            else:
                assert "compatible installed environment" in result.stderr
                assert "using bundled wheels temporarily" not in result.stderr
            if run:
                assert "changed=0" in result.stdout
        subprocess.run([str(target / "venv/bin/ansibler"), "--version"], check=True)


if __name__ == "__main__":
    main()
