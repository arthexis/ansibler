"""One-shot laboratory rehearsals under a private operator-owned directory."""

import fcntl
import hashlib
import json
import os
import re
import stat
import subprocess
import uuid
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any

from .check import _scan
from .lab import Workers
from .scaffold import DIRECTORY, _resources

STEPS = ("pre_cut", "cut", "quiesced", "post_cut", "healthy", "stop_observed", "complete")


def plan(path: Path, identity: str) -> dict[str, Any]:
    if path.parts[-2:] != ("ansible", "release.yml") or path.resolve(strict=True) != path:
        raise ValueError
    base = path.parent
    hooks = {
        k.removeprefix("ansible/"): v
        for k, v in _resources("lab").items()
        if k.startswith("ansible/hooks/")
    }
    expected = set(hooks) | {"release.yml"}
    digest = hashlib.sha256(json.dumps(["lab-v1", str(path), identity]).encode())
    with TemporaryDirectory(dir="/tmp") as tmp:

        def fail(exc: OSError) -> None:
            raise exc

        count = 0
        for directory, folders, files in os.walk(base, onerror=fail):
            count += len(folders) + len(files)
            if count > 512 or len(Path(directory).relative_to(base).parts) > 12:
                raise ValueError
            for name in folders + files:
                item = Path(directory) / name
                if item.is_symlink() or (
                    name in files
                    and item.suffix.lower() in (".yaml", ".yml")
                    and str(item.relative_to(base)) not in expected
                ):
                    raise ValueError
        for key in sorted(expected):
            src = base / key
            info = src.lstat()
            if (
                not stat.S_ISREG(info.st_mode)
                or info.st_nlink != 1
                or info.st_size > 65536
                or src.resolve(strict=True) != src
            ):
                raise ValueError
            with os.fdopen(
                os.open(src, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK), "rb"
            ) as stream:
                if not os.path.samestat(info, os.fstat(stream.fileno())):
                    raise ValueError
                data = stream.read(65537)
            if len(data) > 65536 or (key in hooks and hooks[key] != data):
                raise ValueError
            digest.update(hashlib.sha256(data).digest())
            dst = Path(tmp) / key
            dst.parent.mkdir(parents=True, exist_ok=True)
            dst.write_bytes(data)
        result = _scan(Path(tmp), "lab")
        if result.returncode:
            raise ValueError
        return dict(json.loads(result.stdout), digest=digest.hexdigest(), phases=list(STEPS))


def report(**fields: object) -> None:
    print(json.dumps(dict(backend="disposable-lab", **fields), sort_keys=True), flush=True)


def mark(fd: int, name: str) -> None:
    os.mkdir(name, 0o700, dir_fd=fd)
    os.fsync(fd)


def status(fd: int, binding: str) -> int:
    names = set(os.listdir(fd))
    if not names:
        report(phase="empty", fenced=False, next_action="plan")
        return 0
    guards = names - set(STEPS)
    if len(guards) != 1 or any(
        not stat.S_ISDIR(os.stat(n, dir_fd=fd, follow_symlinks=False).st_mode) for n in names
    ):
        raise ValueError
    guard = guards.pop()
    match = re.fullmatch(binding + r"-([0-9a-f]{32})-([0-9a-f]{64})", guard)
    steps = names - {guard}
    if not match or steps != set(STEPS[: len(steps)]):
        raise ValueError
    done = "complete" in steps
    report(
        attempt=match[1],
        digest=match[2],
        phase=STEPS[len(steps) - 1] if steps else "admitted",
        fenced=not done,
        next_action="none" if done else "wait_or_inspect_offline",
    )
    return 0 if done else 1


def rehearse(fd: int, binding: str, digest: str, order: list[str]) -> int:
    attempt = uuid.uuid4().hex
    mark(fd, f"{binding}-{attempt}-{digest}")
    workers = Workers()
    try:
        for step in STEPS[:-1]:
            if step in {"pre_cut", "cut", "post_cut"}:
                mark(fd, step)
                report(attempt=attempt, phase=step)
            if step in {"pre_cut", "post_cut"}:
                workers.start(order)
            elif step == "cut":
                workers.verify(order)
                workers.stop(order)
            elif step == "healthy":
                workers.verify(order)
                mark(fd, step)
            elif step == "stop_observed":
                workers.stop(order)
                mark(fd, step)
            else:
                workers.verify([])
                mark(fd, step)
    finally:
        workers.cleanup()
    # Publish only after the stop evidence passed its directory fsync.
    # Loss of this acknowledgement leaves the lab conservatively fenced.
    os.mkdir("complete", 0o700, dir_fd=fd)
    return status(fd, binding)


def deploy(args: list[str]) -> int:
    match args:
        case ["--declaration", source, "--", op, "--lab", target, *extra] if (
            op in {"plan", "status"}
            and not extra
            or op == "apply"
            and len(extra) == 2
            and extra[0] == "--approve"
        ):
            pass
        case _:
            report(
                error="unsupported operation or arguments",
                usage="plan|status --lab DIR or apply --lab DIR --approve DIGEST",
            )
            return 2
    if os.geteuid() == 0:
        report(error="unprivileged_controller_required")
        return 1
    try:
        path, lab = Path(source), Path(target)
        if (
            path.parts[-2:] != ("ansible", "release.yml")
            or not path.is_absolute()
            or lab.resolve(strict=True) != lab
            or lab.is_relative_to(path.parent.parent)
            or path.is_relative_to(lab)
        ):
            raise ValueError
        fd = os.open(lab, DIRECTORY)
        try:
            info = os.fstat(fd)
            if info.st_uid != os.geteuid() or stat.S_IMODE(info.st_mode) != 0o700:
                raise ValueError
            identity = f"{info.st_dev}:{info.st_ino}"
            binding = hashlib.sha256(json.dumps([str(path), identity]).encode()).hexdigest()
            fcntl.flock(fd, (fcntl.LOCK_EX if op == "apply" else fcntl.LOCK_SH) | fcntl.LOCK_NB)
            if op == "status":
                return status(fd, binding)
            if os.listdir(fd):
                report(error="occupied", next_action="status")
                return 1
            candidate = plan(path, identity)
            if op == "plan":
                report(**candidate)
                return 0
            if candidate["digest"] != extra[1]:
                raise ValueError
            return rehearse(fd, binding, extra[1], candidate["start"])
        finally:
            os.close(fd)
    except BlockingIOError:
        report(error="busy", fenced=True, next_action="status")
        return 1
    except (OSError, RuntimeError, ValueError, subprocess.SubprocessError, KeyboardInterrupt):
        report(error="gate_or_execution_failed", next_action="inspect_lab")
        return 1
