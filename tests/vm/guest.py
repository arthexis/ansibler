"""Trusted fixture for a throwaway QEMU guest. Never run on a controller."""

import hashlib
import os
import signal
import subprocess
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ansibler.local import Measurement
from collection.plugins.module_utils.lifecycle import Plan, Topology, binding, preview, rehearse

ROOT = Path("/var/lib/ansibler-test")
UNITS = Path("/etc/systemd/system")
BOOT = Path("/proc/sys/kernel/random/boot_id")
PAYLOAD = ROOT / "artifact"
CURRENT = b"fixture release B"
REV = hashlib.sha256(CURRENT).hexdigest()
# The image builder supplies this fixed writer DAG. The timer starts the second writer.
SPEC = Topology(
    (("fixture-base", ()), ("fixture-job", ("fixture-base",))),
    (("fixture-job", "fixture-job"),),
    ("fixture-base", "fixture-job"),
)
WRITERS = tuple(n + ".service" for n in SPEC.writers)
TIMER = SPEC.order()[-1]
A = "a" * 32
B = "b" * 32


def require_guest() -> None:
    """Fail closed at adapter boundaries even when used as a library."""
    try:
        if (
            "ansibler.disposable=1" in Path("/proc/cmdline").read_text().split()
            and Path("/sys/class/dmi/id/sys_vendor").read_text().strip() == "QEMU"
        ):
            return
    except (OSError, UnicodeError):
        pass
    raise PermissionError("requires disposable QEMU fixture")


def ctl(*args: str) -> str:
    require_guest()
    return subprocess.check_output(["/usr/bin/systemctl", *args], text=True, timeout=30).strip()


def expect(ok: bool) -> None:
    if not ok:
        raise RuntimeError("guest invariant failed")


def record(state: Path, event: str) -> None:
    require_guest()
    with (state / "receipt").open("a") as output:
        output.write(event + "\n")
        output.flush()
        os.fsync(output.fileno())
    fd = os.open(state, os.O_DIRECTORY | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    print("ANSIBLER_VM", state.name, event, flush=True)


def active(unit: str) -> str:
    return ctl("show", "-p", "ActiveState", "--value", unit)


def fragments(state: Path, spec: Topology) -> dict[str, str]:
    result = {}
    for unit in spec.order():
        policy = f"[Unit]\nConditionPathExists=|!{state}/fence\nConditionPathExists=|/run/{state.name}.permit\n"
        name = unit.split(".")[0]
        target = dict(spec.timers)[name] if unit.endswith(".timer") else name
        for dep in dict(spec.services)[target]:
            policy += f"Requires={dep}.service\nAfter={dep}.service\n"
        if unit == TIMER:
            policy += f"[Timer]\nOnActiveSec=1s\nAccuracySec=100ms\nUnit={target}.service\n"
        else:
            policy += f"[Service]\nExecStart=/usr/bin/python3 -B {__file__} {unit}\nTimeoutStopSec=5\n"
            if state.name == "deadline" and unit == WRITERS[-1]:
                policy += "TimeoutStopSec=1\nExecStop=/usr/bin/sleep 10\n"
        result[unit] = policy
    return result


def install(state: Path) -> None:
    require_guest()
    for unit, policy in fragments(state, SPEC).items():
        (UNITS / unit).write_text(policy)
    ctl("daemon-reload")
    for unit in (*WRITERS, TIMER):
        expect(ctl("show", "-p", "FragmentPath", "--value", unit) == str(UNITS / unit))
        expect(not ctl("show", "-p", "DropInPaths", "--value", unit))


def counters() -> list[int]:
    require_guest()
    return [(ROOT / u).stat().st_size for u in WRITERS]


def start() -> None:
    require_guest()
    before = counters()
    ctl("start", WRITERS[0])
    ctl("start", TIMER)
    for _ in range(50):
        if all(x > y for x, y in zip(counters(), before, strict=True)):
            return
        time.sleep(0.2)
    raise TimeoutError


def read() -> Measurement:
    require_guest()
    before = counters()
    time.sleep(0.6)
    healthy = all(x > y for x, y in zip(counters(), before, strict=True))
    seen = set()
    for unit in WRITERS:
        pid = int(ctl("show", "-p", "MainPID", "--value", unit))
        if pid:
            reported, digest = (ROOT / (unit + ".revision")).read_text().split()
            expect(reported == str(pid))
            seen.add(digest)
        else:
            healthy = False
    return Measurement(
        hashlib.sha256(PAYLOAD.read_bytes()).hexdigest(),
        seen.pop() if len(seen) == 1 else None,
        healthy and active(TIMER) == "active",
    )


def group_events(unit: str) -> Path:
    return Path("/sys/fs/cgroup/system.slice") / unit / "cgroup.events"


def stopped() -> None:
    require_guest()
    before = counters()
    expect(Path("/sys/fs/cgroup/cgroup.controllers").is_file())
    for unit in (TIMER, *WRITERS):
        expect(active(unit) == "inactive")
        group = group_events(unit)
        expect(not group.exists() or "populated 0" in group.read_text().splitlines())
    time.sleep(1.5)
    expect(before == counters())


class Guest:
    def __init__(self, state: Path) -> None:
        require_guest()
        self.state = state

    def policy_matches(self, spec: Topology) -> bool:
        require_guest()
        if spec != SPEC:
            return False
        for unit, expected in fragments(self.state, spec).items():
            path = UNITS / unit
            if (
                path.is_symlink()
                or path.stat().st_uid != 0
                or path.stat().st_mode & 0o022
                or path.read_text() != expected
            ):
                return False
            data = ctl(
                "show",
                "--all",
                "-p",
                "FragmentPath,DropInPaths,NeedDaemonReload,LoadState",
                unit,
            )
            attrs = dict(line.split("=", 1) for line in data.splitlines() if "=" in line)
            if (
                attrs.get("FragmentPath") != str(path)
                or attrs.get("DropInPaths") != ""
                or attrs.get("NeedDaemonReload") != "no"
                or attrs.get("LoadState") != "loaded"
            ):
                return False
        return True

    def read(self) -> Measurement:
        require_guest()
        return read()

    def identity(self) -> str:
        require_guest()
        return str(ROOT.stat().st_ino)

    def counter(self, writer: str) -> int:
        require_guest()
        return (ROOT / (writer + ".service")).stat().st_size

    def stop(self, unit: str) -> None:
        ctl("stop", unit)

    def inactive_empty(self, unit: str) -> bool:
        group = group_events(unit)
        return active(unit) == "inactive" and (
            not group.exists() or "populated 0" in group.read_text().splitlines()
        )

    @contextmanager
    def restart(self, order: tuple[str, ...]) -> Iterator[int]:
        require_guest()
        expect(order == SPEC.order())
        case = self.state.name
        if case == "interrupted":
            os.kill(os.getpid(), signal.SIGKILL)
        permit = Path("/run") / (case + ".permit")
        permit.touch(exist_ok=False)
        try:
            if case == "stale":
                PAYLOAD.write_bytes(b"fixture release A")
            start()
            if case == "unhealthy":
                ctl("stop", WRITERS[-1])
            if case == "missing":
                (ROOT / (WRITERS[-1] + ".revision")).unlink()
            yield 0
        finally:
            permit.unlink()
            ctl("stop", TIMER, *reversed(WRITERS))


def exercise(case: str, expected: str) -> None:
    require_guest()
    state = ROOT / case
    state.mkdir()
    PAYLOAD.write_bytes(CURRENT)
    install(state)
    start()
    for unit in WRITERS:
        expect("populated 1" in group_events(unit).read_text().splitlines())
        expect(ctl("show", "-p", "ControlGroup", "--value", unit) == f"/system.slice/{unit}")
    reader = Guest(state)
    plan = preview(SPEC, REV, REV, reader)
    result = rehearse(plan, reader, state, A)
    expect(result == expected)
    expect((state / "fence" / "complete").exists() == (expected == "verified"))
    if case == "deadline":
        expect(ctl("show", "-p", "Result", "--value", WRITERS[-1]) == "timeout")
        expect(active(WRITERS[-1]) == "failed")
        record(state, "stop_timeout")
        ctl("stop", WRITERS[0])
        ctl("reset-failed", WRITERS[-1])
    stopped()
    record(state, result)


def main() -> None:
    require_guest()
    import sys

    if len(sys.argv) > 1:
        unit = sys.argv[1]
        expect(unit in WRITERS)
        (ROOT / (unit + ".revision")).write_text(
            f"{os.getpid()} {hashlib.sha256(PAYLOAD.read_bytes()).hexdigest()}"
        )
        with (ROOT / unit).open("ab", buffering=0) as counter:
            while True:
                counter.write(b"x")
                time.sleep(0.1)
    if ROOT.exists():
        state = ROOT / "interrupted"
        receipt = (state / "fence" / "receipt").read_text()
        expect(
            receipt.splitlines()
            == [
                binding(Plan(SPEC, REV, REV, REV, REV, str(ROOT.stat().st_ino)), A),
                "cut",
                "quiesced",
            ]
        )
        expect(BOOT.read_text().strip() != (ROOT / "boot").read_text())
        for attempt in (B, A):
            try:
                rehearse(
                    Plan(SPEC, REV, REV, REV, REV, str(ROOT.stat().st_ino)),
                    Guest(state),
                    state,
                    attempt,
                )
            except FileExistsError:
                record(state, "blocked " + attempt[0].upper())
            else:
                raise RuntimeError
        ctl("start", *WRITERS, TIMER)
        stopped()
        expect(
            (ROOT / "deadline" / "receipt").read_text().endswith("stop_timeout\nincomplete\n")
        )
        record(state, "PASS")
        print("ANSIBLER_VM PASS", flush=True)
        ctl("--no-block", "poweroff")
        return
    ROOT.mkdir()
    for unit in WRITERS:
        (ROOT / unit).touch()
    (ROOT / "boot").write_text(BOOT.read_text().strip())
    exercise("normal", "verified")
    exercise("stale", "revision_mismatch")
    exercise("missing", "unknown")
    exercise("unhealthy", "unhealthy")
    exercise("deadline", "incomplete")
    child = os.fork()
    if child == 0:
        exercise("interrupted", "incomplete")
        raise RuntimeError
    expect(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == -signal.SIGKILL)
    stopped()
    record(ROOT, "reboot")
    os.sync()
    ctl("--no-block", "reboot")


if __name__ == "__main__":
    require_guest()
    try:
        main()
    except Exception:
        import traceback

        traceback.print_exc()
        if len(__import__("sys").argv) == 1:
            ctl("--no-block", "poweroff")
        raise
