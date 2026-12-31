"""Trusted fixture for a throwaway QEMU guest. Never run on a controller."""

import hashlib
import os
import secrets
import signal
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from ansibler.local import Measurement
from collection.plugins.module_utils.lifecycle import (
    Plan,
    Refused,
    Topology,
    binding,
    preview,
    rehearse,
)
from collection.plugins.module_utils.scheduler import Authorization, Calendar, pause, resume
from collection.plugins.module_utils.unit_policy import UnitPolicy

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


def condition(state: Path) -> str:
    return f"[Unit]\nConditionPathExists=|!{state}/fence\nConditionPathExists=|/run/{state.name}.permit\n"


def fragments(state: Path, spec: Topology) -> dict[str, str]:
    result = {}
    for unit in spec.order():
        policy = condition(state)
        name = unit.split(".")[0]
        target = dict(spec.timers)[name] if unit.endswith(".timer") else name
        for dep in dict(spec.services)[target]:
            policy += f"Requires={dep}.service\nAfter={dep}.service\n"
        if unit == TIMER:
            policy += f"[Timer]\nPersistent=false\nOnActiveSec=1s\nAccuracySec=100ms\nUnit={target}.service\n"
        else:
            policy += f"[Service]\nReadWritePaths={ROOT}\nExecStart=/usr/bin/python3 -B {__file__} {unit}\nTimeoutStopSec=5\n"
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


def matches_unit(unit: str, expected: str) -> bool:
    require_guest()
    path = UNITS / unit
    if (
        path.is_symlink()
        or path.stat().st_uid != 0
        or path.stat().st_mode & 0o022
        or path.read_text() != expected
    ):
        return False
    policy = UnitPolicy(path, expected)
    return policy.matches(ctl("show", "--all", "-p", ",".join(policy.expected()), unit))


@contextmanager
def lease(case: str, attempt: str) -> Iterator[None]:
    """A dangling link cannot authorize starts once the controller dies."""
    require_guest()
    expect(
        case
        in {"normal", "unhealthy", "stale", "missing", "deadline", "interrupted", "calendar"}
    )
    fence = ROOT / case / "fence"
    event = "authorized" if case == CAL.name else "restart"
    expect(len(attempt) == 32 and all(c in "0123456789abcdef" for c in attempt))
    expect((fence / "receipt").read_text().splitlines()[-1] == event + " " + attempt)
    # A crash after consumption must never grant a second lease.
    (fence / ("issued-" + attempt)).mkdir(mode=0o700)
    fd = os.open(fence, os.O_DIRECTORY | os.O_NOFOLLOW | os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)
    permit = Path("/run") / (case + ".permit")
    with tempfile.TemporaryDirectory(dir="/run") as tmp:
        token = secrets.token_hex(16)
        (Path(tmp) / token).touch()
        fd = os.open(tmp, os.O_DIRECTORY | os.O_RDONLY)
        try:
            permit.symlink_to(f"/proc/{os.getpid()}/fd/{fd}/{token}")
            try:
                expect(permit.exists())
                yield
            finally:
                permit.unlink()
        finally:
            os.close(fd)


CAL = ROOT / "calendar"
CALENDAR_NAMES = ("fixture-calendar", "fixture-disabled")


def schedule_files(policy: Calendar) -> dict[str, str]:
    policy.validate()
    dates = "".join(
        time.strftime("OnCalendar=%Y-%m-%d %H:%M:%S UTC\n", time.gmtime(window))
        for window in (*policy.windows, policy.windows[-1] + 3600)
    )
    guard = condition(CAL)
    result = {}
    for name in policy.names:
        result[name + ".timer"] = (
            guard
            + "[Timer]\nPersistent=true\nAccuracySec=100ms\n"
            + dates
            + f"Unit={name}.service\n"
        )
        result[name + ".service"] = (
            guard
            + f"[Service]\nReadWritePaths={CAL}\nType=oneshot\nExecStart=/usr/bin/python3 -B {__file__} once {name}\n"
        )
    return result


class CalendarGuest:
    def __init__(self, policy: Calendar) -> None:
        require_guest()
        self.policy = policy

    def matches(self, policy: Calendar) -> bool:
        require_guest()
        return (
            self.policy == policy
            and matches_unit(WRITERS[0], fragments(CAL, SPEC)[WRITERS[0]])
            and all(matches_unit(unit, body) for unit, body in schedule_files(policy).items())
        )

    def identity(self) -> str:
        require_guest()
        return str(CAL.stat().st_ino)

    def daemon(self) -> Measurement:
        require_guest()
        unit = WRITERS[0]
        pid = ctl("show", "-p", "MainPID", "--value", unit)
        reported, digest = (ROOT / (unit + ".revision")).read_text().split()
        before = (ROOT / unit).stat().st_size
        time.sleep(0.6)
        return Measurement(
            hashlib.sha256(PAYLOAD.read_bytes()).hexdigest(),
            digest,
            pid == reported
            and active(unit) == "active"
            and (ROOT / unit).stat().st_size > before,
        )

    def running(self, name: str) -> bool:
        status = active(name + ".timer")
        expect(status in ("active", "inactive"))
        return status == "active"

    def writes(self, name: str) -> int:
        require_guest()
        return len((CAL / name).read_text().splitlines())

    def idle(self, name: str) -> bool:
        require_guest()
        unit = name + ".service"
        group = group_events(unit)
        return active(unit) == "inactive" and (
            not group.exists() or "populated 0" in group.read_text().splitlines()
        )

    def stop(self, name: str) -> None:
        ctl("stop", name + ".timer")

    def enable_previous(self, names: tuple[str, ...], attempt: str) -> None:
        require_guest()
        with lease(CAL.name, attempt):
            with (CAL / "authorized").open("x") as stream:
                stream.write(attempt)
                stream.flush()
                os.fsync(stream.fileno())
            for name in names:
                ctl("start", name + ".timer")
            for _ in range(60):
                if all(self.writes(n) > 0 and self.idle(n) for n in names):
                    break
                time.sleep(0.25)
            time.sleep(1)

    def succeeded(self, name: str, attempt: str) -> bool:
        require_guest()
        unit = name + ".service"
        return (
            (CAL / name).read_text() == attempt + "\n"
            and ctl("show", "-p", "Result", "--value", unit) == "success"
            and ctl("show", "-p", "ExecMainStatus", "--value", unit) == "0"
        )


def calendar_case() -> None:
    require_guest()
    CAL.mkdir()
    PAYLOAD.write_bytes(CURRENT)
    install(CAL)
    ctl("start", WRITERS[0])
    first = int(time.time()) + 55
    policy = Calendar(CALENDAR_NAMES, first, REV, True, (first + 3, first + 6))
    for name in policy.names:
        (CAL / name).touch()
    for unit, body in schedule_files(policy).items():
        (UNITS / unit).write_text(body)
    ctl("daemon-reload")
    timer = policy.names[0] + ".timer"
    ctl("start", timer)
    expect(ctl("show", "-p", "Persistent", "--value", timer) == "yes")
    expect(ctl("show", "-p", "Type", "--value", policy.names[0] + ".service") == "oneshot")
    reader = CalendarGuest(policy)
    hold = CAL / "hold"
    hold.touch()
    ctl("--no-block", "start", policy.names[0] + ".service")
    for _ in range(100):
        if (CAL / "started").exists():
            break
        time.sleep(0.1)
    expect((CAL / "started").exists())
    try:
        pause(policy, reader, CAL, A)
    except Refused:
        expect(not (CAL / "fence").exists() and reader.running(policy.names[0]))
        expect(not reader.idle(policy.names[0]))
    else:
        raise RuntimeError
    hold.unlink()
    for _ in range(30):
        if reader.idle(policy.names[0]):
            break
        time.sleep(0.2)
    expect((CAL / "drained").exists() and reader.idle(policy.names[0]))
    record(CAL, "active job blocked then drained")
    snap = pause(policy, reader, CAL, A)
    expect(snap.running == policy.names[:1] and snap.counts == (0, 0))
    expect(time.time() < policy.window)
    base = time.time() - time.monotonic()
    try:
        for shift in (120, -120):
            require_guest()
            time.clock_settime(time.CLOCK_REALTIME, base + time.monotonic() + shift)
            try:
                resume(snap, Authorization(snap.digest(), B, REV), reader, CAL)
            except Refused:
                expect(not (CAL / "fence" / B).exists())
            else:
                raise RuntimeError
    finally:
        require_guest()
        time.clock_settime(time.CLOCK_REALTIME, base + time.monotonic())
    record(CAL, "clock forward backward blocked")
    time.sleep(max(0, policy.windows[-1] + 7 - time.time()))
    snap.check_clock()
    receipt = CAL / "fence" / "receipt"
    before = receipt.read_bytes()
    try:
        require_guest()
        time.clock_settime(time.CLOCK_REALTIME, time.time() - 4)
        now = time.time()
        expect(now > policy.windows[-1])
        expect(now - time.monotonic() - snap.offset < -2.0)
        try:
            resume(snap, Authorization(snap.digest(), B, REV), reader, CAL)
        except Refused:
            expect(not (CAL / "fence" / B).exists() and receipt.read_bytes() == before)
            expect(all(reader.writes(n) == 0 and not reader.running(n) for n in policy.names))
        else:
            raise RuntimeError
    finally:
        require_guest()
        time.clock_settime(time.CLOCK_REALTIME, base + time.monotonic())
    snap.check_clock()
    record(CAL, "post-window negative drift blocked unused zero")
    ctl("start", policy.names[0] + ".service")
    expect(all(reader.writes(n) == 0 for n in policy.names))
    record(CAL, "three windows zero")
    PAYLOAD.write_bytes(b"stale")
    expect(
        resume(snap, Authorization(snap.digest(), B, REV), reader, CAL) == "revision_mismatch"
    )
    expect(all(reader.writes(n) == 0 and not reader.running(n) for n in policy.names))
    record(CAL, "stale zero")
    PAYLOAD.write_bytes(CURRENT)
    fresh = Authorization(snap.digest(), "c" * 32, REV)
    expect(resume(snap, fresh, reader, CAL) == "verified")
    expect(reader.running(policy.names[0]) and not reader.running(policy.names[1]))
    expect((CAL / "fence" / "complete").is_dir())
    record(CAL, "catchup one inactive zero")
    ctl("stop", timer, WRITERS[0])


class Guest:
    def __init__(self, state: Path) -> None:
        require_guest()
        self.state = state

    def policy_matches(self, spec: Topology) -> bool:
        require_guest()
        if spec != SPEC:
            return False
        for unit, expected in fragments(self.state, spec).items():
            if not matches_unit(unit, expected):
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
    def restart(self, order: tuple[str, ...], attempt: str) -> Iterator[int]:
        require_guest()
        expect(order == SPEC.order())
        case = self.state.name
        with lease(case, attempt):
            if case == "interrupted":
                os.kill(os.getpid(), signal.SIGKILL)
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
        if unit == "once":
            name = sys.argv[2]
            expect(name in CALENDAR_NAMES)
            if (CAL / "hold").exists():
                (CAL / "started").touch()
                for _ in range(450):
                    if not (CAL / "hold").exists():
                        (CAL / "drained").touch()
                        return
                    time.sleep(0.1)
                raise TimeoutError
            with (CAL / name).open("a") as output:
                output.write(
                    (CAL / "authorized").read_text() + "\n"
                    if (CAL / "authorized").exists()
                    else "unauthorized\n"
                )
                output.flush()
                os.fsync(output.fileno())
            return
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
        expect((state / "fence" / ("issued-" + A)).is_dir())
        receipt = (state / "fence" / "receipt").read_text()
        expect(
            receipt.splitlines()
            == [
                binding(Plan(SPEC, REV, REV, REV, REV, str(ROOT.stat().st_ino)), A),
                "cut",
                "quiesced",
                "restart " + A,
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
        expect(not Path("/run/interrupted.permit").is_symlink())
        expect(
            [(CAL / name).read_text().splitlines() for name in CALENDAR_NAMES]
            == [["c" * 32], []]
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
    calendar_case()
    child = os.fork()
    if child == 0:
        exercise("interrupted", "incomplete")
        raise RuntimeError
    expect(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == -signal.SIGKILL)
    permit = Path("/run/interrupted.permit")
    expect(permit.is_symlink() and not permit.exists())
    ctl("start", *WRITERS, TIMER)
    stopped()
    record(ROOT, "dead permit blocked")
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
