"""Keep scanner dependencies out of init and ignore repository configuration."""

import json
import os
import subprocess
import sys
from contextlib import redirect_stdout
from dataclasses import asdict
from pathlib import Path
from tempfile import TemporaryDirectory


def check(target: Path, machine: bool, lifecycle: Path | None = None) -> int:
    result = _scan(target, "json" if machine else "text", lifecycle)
    if result.returncode in (0, 1):
        return result.returncode
    print(
        "check failed: verify the target, scan limits and pinned dependencies", file=sys.stderr
    )
    return 2


def _scan(
    target: Path, mode: str, lifecycle: Path | None = None
) -> subprocess.CompletedProcess[bytes]:
    with TemporaryDirectory(dir="/tmp") as work:
        config = Path(work) / "ansible.cfg"
        config.write_text("[defaults]\n")
        result = subprocess.run(
            [
                sys.executable,
                "-I",
                "-B",
                "-m",
                "ansibler.check",
                str(target.absolute()),
                mode,
                *([str(lifecycle)] if lifecycle is not None else []),
            ],
            cwd=work,
            env={
                "HOME": work,
                "TMPDIR": work,
                "PATH": "/usr/bin:/bin",
                "ANSIBLE_CONFIG": str(config),
            },
            stdout=subprocess.PIPE if mode == "lab" else None,
            stdin=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            timeout=60,
            check=False,
        )
    return result


def _guard(event: str, args: tuple[object, ...]) -> None:
    # ansible-core probes int subclasses with a numeric loopback address.
    if event == "socket.getaddrinfo" and args[:2] == ("127.0.0.1", 22):
        return
    if event in {
        "subprocess.Popen",
        "os.system",
        "os.posix_spawn",
        "socket.connect",
        "socket.getaddrinfo",
    }:
        raise PermissionError


def _run() -> int:
    from .catalog import catalog
    from .contracts import validate
    from .policy import check as policy_check

    # Fixed, trusted batch before reading the target. Never relax the parser guard.
    contracts = catalog(Path(sys.argv[3]) if len(sys.argv) > 3 else None, Path(sys.argv[1]))
    sys.addaudithook(_guard)
    # Keep third-party messages, potentially including task values, off stdout.
    with open(os.devnull, "w") as sink, redirect_stdout(sink):
        from .graph import scan

        graph = policy_check(validate(scan(Path(sys.argv[1])), contracts))
    if sys.argv[2] == "lab":
        from .declaration import Release
        from .lab import schedule

        if any(
            d.level == "error" or d.rule not in {"REF002", "DEP004"} for d in graph.diagnostics
        ):
            return 1
        (release,) = [
            a.declaration for a in graph.artifacts if isinstance(a.declaration, Release)
        ]
        print(json.dumps(schedule(release)))
        return 0
    errors = sum(d.level == "error" for d in graph.diagnostics)
    counts = {
        "files": len(graph.artifacts),
        "tasks": sum(len(a.tasks) for a in graph.artifacts),
        "errors": errors,
        "unverified": len(graph.diagnostics) - errors,
    }
    if sys.argv[2] == "json":
        print(
            json.dumps(
                {
                    "version": 1,
                    "summary": counts,
                    "diagnostics": [asdict(d) for d in graph.diagnostics],
                },
                sort_keys=True,
            )
        )
    else:
        for d in graph.diagnostics:
            s = d.span
            path = s.path if s.path.isprintable() else ascii(s.path)
            print(f"{path}:{s.line}:{s.column} {d.level} {d.rule} {d.message}")
        print("  ".join(f"{k}={v}" for k, v in counts.items()))
    return int(errors > 0)


if __name__ == "__main__":
    try:
        raise SystemExit(_run())
    except Exception:
        raise SystemExit(2) from None
