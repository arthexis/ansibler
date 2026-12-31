"""Trusted fixture for a throwaway QEMU guest. Never run on a controller."""

import hashlib
import os
import signal
import subprocess
import time
from pathlib import Path

from ansibler.local import Measurement, inspect_local

ROOT = Path("/var/lib/ansibler-test")
UNITS = Path("/etc/systemd/system")
BOOT = Path("/proc/sys/kernel/random/boot_id")
REV = hashlib.sha256(Path(__file__).read_bytes()).hexdigest()
# The image builder supplies this fixed writer DAG. The timer starts the second writer.
WRITERS = ("fixture-base.service", "fixture-job.service")
TIMER = "fixture-job.timer"


def ctl(*args: str) -> str:
    return subprocess.check_output(["/usr/bin/systemctl", *args], text=True, timeout=30).strip()


def expect(ok: bool) -> None:
    if not ok:
        raise RuntimeError("guest invariant failed")


def record(state: Path, event: str) -> None:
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


def install(state: Path) -> None:
    for i, unit in enumerate((*WRITERS, TIMER)):
        policy = f"[Unit]\nConditionPathExists=|!{state}/fence\nConditionPathExists=|/run/{state.name}.permit\n"
        if i:
            policy += f"Requires={WRITERS[0]}\nAfter={WRITERS[0]}\n"
        if unit == TIMER:
            policy += f"[Timer]\nOnActiveSec=1s\nAccuracySec=100ms\nUnit={WRITERS[-1]}\n"
        else:
            policy += f"[Service]\nExecStart=/usr/bin/python3 -B {__file__} {unit}\nTimeoutStopSec=5\n"
            if state.name == "deadline" and unit == WRITERS[-1]:
                policy += "TimeoutStopSec=1\nExecStop=/usr/bin/sleep 10\n"
        (UNITS / unit).write_text(policy)
    ctl("daemon-reload")
    for unit in (*WRITERS, TIMER):
        expect(ctl("show", "-p", "FragmentPath", "--value", unit) == str(UNITS / unit))
        expect(not ctl("show", "-p", "DropInPaths", "--value", unit))


def counters() -> list[int]:
    return [(ROOT / u).stat().st_size for u in WRITERS]


def start() -> None:
    before = counters()
    ctl("start", WRITERS[0])
    ctl("start", TIMER)
    for _ in range(50):
        if all(x > y for x, y in zip(counters(), before, strict=True)):
            return
        time.sleep(0.2)
    raise TimeoutError


def read() -> Measurement:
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
        hashlib.sha256(Path(__file__).read_bytes()).hexdigest(),
        seen.pop() if len(seen) == 1 else None,
        healthy and active(TIMER) == "active",
    )


def group_events(unit: str) -> Path:
    return Path("/sys/fs/cgroup/system.slice") / unit / "cgroup.events"


def stopped() -> None:
    before = counters()
    expect(Path("/sys/fs/cgroup/cgroup.controllers").is_file())
    for unit in (TIMER, *WRITERS):
        expect(active(unit) == "inactive")
        group = group_events(unit)
        expect(not group.exists() or "populated 0" in group.read_text().splitlines())
    time.sleep(1.5)
    expect(before == counters())


def admit(state: Path, attempt: str) -> None:
    (state / "fence").mkdir()
    record(state, f"admitted {attempt} {REV} {ROOT.stat().st_ino} {BOOT.read_text().strip()}")
    parent = os.open(ROOT, os.O_RDONLY | os.O_DIRECTORY)
    try:
        os.fsync(parent)
    finally:
        os.close(parent)


def exercise(case: str) -> None:
    state = ROOT / case
    state.mkdir()
    install(state)
    start()
    expect(inspect_local("plan", REV, REV, read)["accepted"] is True)
    for unit in WRITERS:
        expect("populated 1" in group_events(unit).read_text().splitlines())
        expect(ctl("show", "-p", "ControlGroup", "--value", unit) == f"/system.slice/{unit}")
    admit(state, "A")
    record(state, "cut")
    ctl("stop", TIMER)
    for unit in reversed(WRITERS):
        try:
            ctl("stop", unit)
        except subprocess.CalledProcessError:
            if case != "deadline" or unit != WRITERS[-1]:
                raise
        if case == "deadline" and unit == WRITERS[-1]:
            expect(ctl("show", "-p", "Result", "--value", unit) == "timeout")
            expect(active(unit) == "failed")
            record(state, "stop_timeout")
            # Discard this case. Only test cleanup can reset the failed unit.
            ctl("stop", WRITERS[0])
            ctl("reset-failed", unit)
            stopped()
            return
    stopped()
    record(state, "quiesced")
    if case == "interrupted":
        os.kill(os.getpid(), signal.SIGKILL)
        raise RuntimeError
    permit = Path("/run") / (case + ".permit")
    permit.touch()
    try:
        start()
        record(state, "post_cut")
        if case == "unhealthy":
            ctl("stop", WRITERS[-1])
        verdict = inspect_local("apply", REV, REV, read, backend_exit=0)
        expect(verdict["accepted"] is (case == "normal"))
        expect(verdict["state"] == ("verified" if case == "normal" else "unhealthy"))
        record(state, str(verdict["state"]))
    finally:
        permit.unlink()
        ctl("stop", TIMER, *reversed(WRITERS))
    stopped()


def main() -> None:
    import sys

    if len(sys.argv) > 1:
        unit = sys.argv[1]
        expect(unit in WRITERS)
        (ROOT / (unit + ".revision")).write_text(f"{os.getpid()} {REV}")
        with (ROOT / unit).open("ab", buffering=0) as counter:
            while True:
                counter.write(b"x")
                time.sleep(0.1)
    if ROOT.exists():
        state = ROOT / "interrupted"
        receipt = (state / "receipt").read_text()
        expect(receipt.startswith(f"admitted A {REV} {ROOT.stat().st_ino} "))
        expect(receipt.endswith("quiesced\n") and BOOT.read_text().strip() not in receipt)
        for attempt in ("B", "A"):
            try:
                admit(state, attempt)
            except FileExistsError:
                record(state, "blocked " + attempt)
            else:
                raise RuntimeError
        ctl("start", *WRITERS, TIMER)
        stopped()
        expect((ROOT / "deadline" / "receipt").read_text().endswith("stop_timeout\n"))
        record(state, "PASS")
        print("ANSIBLER_VM PASS", flush=True)
        ctl("--no-block", "poweroff")
        return
    ROOT.mkdir()
    for unit in WRITERS:
        (ROOT / unit).touch()
    exercise("normal")
    exercise("unhealthy")
    exercise("deadline")
    child = os.fork()
    if child == 0:
        exercise("interrupted")
        raise RuntimeError
    expect(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == -signal.SIGKILL)
    stopped()
    record(ROOT, "reboot")
    os.sync()
    ctl("--no-block", "reboot")


if __name__ == "__main__":
    if (
        "ansibler.disposable=1" not in Path("/proc/cmdline").read_text().split()
        or Path("/sys/class/dmi/id/sys_vendor").read_text().strip() != "QEMU"
    ):
        raise SystemExit("requires disposable QEMU fixture")
    try:
        main()
    except Exception:
        import traceback

        traceback.print_exc()
        if len(__import__("sys").argv) == 1:
            ctl("--no-block", "poweroff")
        raise
