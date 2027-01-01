"""Trusted fixture for a throwaway QEMU guest. Never run on a controller."""

import errno
import fcntl
import hashlib
import json
import os
import secrets
import signal
import socket
import sqlite3
import subprocess
import tempfile
import time
from collections.abc import Iterator
from contextlib import closing, contextmanager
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
from collection.plugins.module_utils.publication import Release, entry, measure, publish, put
from collection.plugins.module_utils.recovery import reconcile
from collection.plugins.module_utils.scheduler import Authorization, Calendar, pause, resume
from collection.plugins.module_utils.socket_fence import SocketSpec, quiesce
from collection.plugins.module_utils.sqlite_cut import Cut, seal
from collection.plugins.module_utils.unit_policy import UnitPolicy
from collection.plugins.modules import sqlite_migrate as sql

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
    return f"[Unit]\nConditionPathExists=|!{state}/fence\nConditionPathExists=|/run/{state.name}.permit/%n\n"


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
def lease(case: str, attempt: str, selected: tuple[str, ...] = ()) -> Iterator[None]:
    """A dangling link cannot authorize starts once the controller dies."""
    require_guest()
    expect(
        case
        in {
            *SQL_CASES,
            "normal",
            "unhealthy",
            "stale",
            "missing",
            "deadline",
            "interrupted",
            "calendar",
        }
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
        grants = Path(tmp) / token
        grants.mkdir()
        if case in SQL_CASES:
            admitted = (fence / "receipt").read_text().splitlines()[0]
            expect(bool(selected) and admitted.endswith(" " + ",".join(selected)))
        elif case != "calendar":
            selected = SPEC.order()
        for unit in selected:
            expect(Path(unit).name == unit and unit.endswith((".service", ".timer")))
            (grants / unit).touch()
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
        with lease(
            CAL.name,
            attempt,
            tuple(n + suffix for n in names for suffix in (".service", ".timer")),
        ):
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


class Stoppable:
    def stop(self, unit: str) -> None:
        ctl("stop", unit)

    def inactive_empty(self, unit: str) -> bool:
        group = group_events(unit)
        return active(unit) == "inactive" and (
            not group.exists() or "populated 0" in group.read_text().splitlines()
        )


class Guest(Stoppable):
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


OLD = b"fixture release A"
PUBLICATIONS = ("dbpublish", "dbback", "dbcrash")
WRITER_LIMIT = 15
SQL_CASES = (*PUBLICATIONS, "dbok", "dbkill", "dbeio", "dbwal", "dbrestore")
OWNER = 65534


def sqlite_units(state: Path, spec: Topology) -> dict[str, str]:
    guard = condition(state)
    store = state / "store"
    service = spec.writers[0] + ".service"
    units = {
        service: guard
        + f"[Service]\nRuntimeMaxSec={WRITER_LIMIT}s\nTimeoutStopSec=2s\nRestart=no\nUser={OWNER}\nGroup={OWNER}\nReadWritePaths={store}\nExecStart=/usr/bin/python3 -B {__file__} sql {state.name}\n"
    }
    for timer, target in spec.timers:
        units[timer + ".timer"] = (
            guard
            + f"[Timer]\nPersistent=false\nOnActiveSec=1s\nAccuracySec=100ms\nUnit={target}.service\n"
        )
    return units


def writer(case: str) -> None:
    require_guest()
    expect(case in SQL_CASES and os.geteuid() == OWNER)
    store = ROOT / case / "store"
    fd = os.open(store, os.O_RDONLY | os.O_DIRECTORY)
    fcntl.flock(fd, fcntl.LOCK_SH)
    db = store / sql.DB
    if case in PUBLICATIONS and (store / "cut").exists():
        revision = sql.digest((store / "selected").read_bytes())
        live = sql.connect(db, "rw")
        number = live.execute("PRAGMA user_version").fetchone()[0]
        expect((revision, number) == ((REV, 3) if case != "dbback" else (sql.digest(OLD), 1)))
        expect(live.execute("SELECT * FROM events").fetchall() == [(42,)])
        expect(live.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",))
        live.execute("PRAGMA synchronous=FULL")
        live.execute("INSERT INTO events VALUES (99)")
        (store / "running").write_text(f"{os.getpid()} {revision}")
        with (store / "written").open("ab") as marker:
            marker.write(b"x")
        (store / "business").touch()
        while True:
            signal.pause()
    (store / "running").write_text(f"{os.getpid()} {sql.digest(PAYLOAD.read_bytes())}")
    if os.path.lexists(store / "cut"):
        with closing(sql.connect(db, "ro")) as conn:
            sql.verify(conn, 3, time.monotonic() + 20)
            expect(conn.execute("SELECT * FROM events").fetchall() == [(42,)])
        (store / "probed").touch()
    elif case == "dbwal":
        # Keep an uncommitted transaction open when systemd terminates us.
        live = sql.connect(db, "rw")
        expect(live.execute("PRAGMA journal_mode=WAL").fetchone() == ("wal",))
        live.execute("INSERT INTO events VALUES (42)")
        (store / "committed").write_text(sql.digest(live.serialize()))
        live.execute("BEGIN IMMEDIATE")
        live.execute("INSERT INTO events VALUES (43)")
        (store / "written").write_bytes(b"x")
    else:
        with closing(sql.connect(db, "rw")) as conn:
            conn.execute("INSERT INTO events VALUES (42)")
        with (store / "written").open("ab") as stream:
            stream.write(b"x")
    while True:
        signal.pause()


def sql_child(state: Path, action: str, pin: str, approval: str = "") -> int:
    require_guest()
    expect(state in tuple(ROOT / c for c in SQL_CASES))
    pid = os.fork()
    if pid:
        return os.waitstatus_to_exitcode(os.waitpid(pid, 0)[1])
    try:
        os.setgroups([])
        os.setgid(OWNER)
        os.setuid(OWNER)
        store = state / "store"
        db = store / sql.DB
        if action == "seed":
            with closing(sqlite3.connect(db)) as conn:
                conn.execute("CREATE TABLE events(id INTEGER)")
                conn.execute("PRAGMA user_version=1")
        elif action == "business":
            with closing(sql.connect(db, "ro")) as check:
                expect(
                    check.execute("SELECT * FROM events ORDER BY id").fetchall()
                    == [(42,), (99,)]
                )
        elif action == "confirm":
            chain = sql.contract(store, pin, A)
            fence = store / "cut"
            receipt = fence / "migration.json"
            if sql.digest(receipt.read_bytes()) != approval:
                os._exit(2)
            expect(chain.revision == REV and chain.source == 1 and chain.target == 3)
            expected = sql.digest(db.read_bytes())
            backup, checksum = sql.verified_restore(store, chain, pin, A, expected)
            sql.identity(db)
            sql.inspect_image(db, chain.target, expected, chain, A, pin)
            sql.inspect_image(backup, chain.source, checksum, chain, A, pin)
        elif action == "restore":
            outcome = sql.Preparation().run(
                str(store), pin, A, "restore_backup", False, approval
            )
            expect(outcome["state"] == "restored_fenced")
            with closing(sql.connect(db, "ro")) as conn:
                sql.verify(conn, 1, time.monotonic() + 20)
                expect(conn.execute("SELECT * FROM events").fetchall() == [(42,)])
                expect(
                    conn.execute(
                        "SELECT name FROM sqlite_schema WHERE name='ansibler_history'"
                    ).fetchall()
                    == []
                )
        elif action == "recover":
            result = sql.Preparation().run(str(store), pin, A, "recover_clone", False, approval)
            expect(result["state"] == "clone_verified")
            candidate = store / "cut/recovery/stage/store.sqlite"
            with closing(sql.connect(candidate, "ro&immutable=1")) as conn:
                expect(conn.execute("SELECT * FROM events").fetchall() == [(42,)])
        else:
            expect(action == "migrate")
            # Force dirty pages onto disk before killing this tiny transaction.
            # Only the disposable child changes its own connection cache.
            original_connect = sql.connect

            def limited(path: Path, mode: str) -> sqlite3.Connection:
                conn = original_connect(path, mode)
                if state.name == "dbkill" and path == db and mode == "rw":
                    conn.execute("PRAGMA cache_size=1")
                return conn

            sql.connect = limited
            original = sql.write

            def interrupt(path: Path, data: dict[str, object]) -> None:
                original(path, data)
                if state.name == "dbkill" and path.name == "commit_pending.json":
                    os.kill(os.getpid(), signal.SIGKILL)

            sql.write = interrupt
            real_sync = os.fsync

            def fault(fd: int) -> None:
                if state.name == "dbeio" and (store / "cut/migration_ack").exists():
                    raise OSError(errno.EIO, "fixture")
                real_sync(fd)

            setattr(os, "fsync", fault)
            try:
                outcome = sql.Preparation().run(str(store), pin, A, "migrate", False)
            except OSError as error:
                if error.errno == errno.EIO and (store / "cut/migration_ack").exists():
                    os._exit(23)
                raise
            expect(outcome["state"] == "migrated_fenced")
        os._exit(0)
    except BaseException:
        import traceback

        traceback.print_exc()
        os._exit(1)


class Database(Stoppable):
    def __init__(self, state: Path) -> None:
        require_guest()
        self.state = state
        expect(state in tuple(ROOT / c for c in SQL_CASES))
        name = state.name
        self.spec = Topology(((name, ()),), ((name, name), (name + "-idle", name)), (name,))
        self.store = state / "store"
        self.db = self.store / sql.DB
        self.pin = ""
        self.success = False

    def active(self, unit: str) -> bool:
        status = active(unit)
        expect(status in ("inactive", "active"))
        return status == "active"

    def identity(self) -> str:
        require_guest()
        info = self.db.stat()
        return f"{info.st_dev}-{info.st_ino}-{self.pin}"

    def counter(self, writer: str) -> int:
        require_guest()
        return (self.store / "written").stat().st_size

    def policy_matches(self, spec: Topology) -> bool:
        require_guest()
        return spec == self.spec and all(
            matches_unit(k, v) for k, v in sqlite_units(self.state, spec).items()
        )

    def compatible(self, cut: Cut, release: Release) -> bool:
        require_guest()
        return (
            self.state.name in PUBLICATIONS
            and cut.plan.active == sql.digest(OLD)
            and release.manifest == self.pin
            and release.requested == release.admitted == REV
        )

    def restore_previous(self, cut: Cut, release: Release) -> bool:
        require_guest()
        expect(self.state.name in PUBLICATIONS)
        expect(not (cut.fence / ("issued-" + B)).exists())
        recover_case(self, sql.digest(self.db.read_bytes()), release.migration_receipt)
        return (
            (self.store / "cut/recovery/ack").is_dir()
            and self.db.read_bytes()
            == (self.store / "backups" / A / "backup.sqlite").read_bytes()
            and self.policy_matches(self.spec)
            and all(self.inactive_empty(u) for u in self.spec.order())
            and self.counter("") == cut.counters[0]
        )

    def confirm(self, cut: Cut, receipt: str) -> bool:
        require_guest()
        return (
            self.success
            and cut.attempt == A
            and cut.plan.requested
            == sql.digest(OLD if self.state.name in PUBLICATIONS else PAYLOAD.read_bytes())
            and sql_child(self.state, "confirm", self.pin, receipt) == 0
        )


def await_file(path: Path) -> None:
    require_guest()
    for _ in range(120):
        if path.exists():
            return
        time.sleep(0.2)
    raise TimeoutError


def recover_case(reader: Database, baseline: str, receipt: str | None = None) -> None:
    require_guest()
    store, state = reader.store, reader.state
    info = reader.db.stat()
    ticket = dict(
        operation="restore_backup" if receipt else "recover_clone",
        manifest_sha256=reader.pin,
        attempt=A,
        revision=REV,
        device=info.st_dev,
        inode=info.st_ino,
        expected_sha256=baseline,
        version=3 if receipt else 1,
        phase="pre_activation",
        writes="none",
        effects="none",
        confirmed_receipt=receipt,
    )
    raw = json.dumps(ticket).encode()
    ticket_path = store / "recovery.json"
    ticket_path.write_bytes(raw)
    os.chown(ticket_path, OWNER, OWNER)
    expect(
        sql_child(state, "restore" if receipt else "recover", reader.pin, sql.digest(raw)) == 0
    )


def sql_case(case: str) -> None:
    require_guest()
    reader = Database(ROOT / case)
    store = reader.store
    state = reader.state
    original = OLD if case in PUBLICATIONS else CURRENT
    PAYLOAD.write_bytes(original)
    state.mkdir(mode=0o755)
    store.mkdir(mode=0o700)
    (store / "backups").mkdir(mode=0o700)
    for path in (store, store / "backups"):
        os.chown(path, OWNER, OWNER)
    expect(sql_child(state, "seed", "") == 0)
    for name, body in sqlite_units(state, reader.spec).items():
        (UNITS / name).write_text(body)
    ctl("daemon-reload")
    service, timer, idle = reader.spec.order()
    ctl("start", timer)
    await_file(store / "written")
    baseline = sql.digest(reader.db.read_bytes())
    committed = (store / "committed").read_text() if case == "dbwal" else baseline
    statement = b"CREATE TABLE extra(id INTEGER);"
    second = b"CREATE TABLE detail(k INTEGER);"
    manifest = dict(
        schema="sqlite-v2",
        revision=REV,
        attempt=A,
        database=sql.DB,
        destination="backups",
        protocol="directory-flock-v1",
        writers=list(reader.spec.order()),
        source=1,
        target=3,
        source_sha256=committed,
        migrations=[
            dict(id="extra", source=1, target=2, sha256=sql.digest(statement)),
            dict(id="detail", source=2, target=3, sha256=sql.digest(second)),
        ],
    )
    payload = json.dumps(manifest).encode()
    reader.pin = sql.digest(payload)
    for name, data in (
        ("migration.json", payload),
        ("extra.sql", statement),
        ("detail.sql", second),
    ):
        (store / name).write_bytes(data)
        os.chown(store / name, OWNER, OWNER)
    pid, observed = (store / "running").read_text().split()
    expect(pid == ctl("show", "-p", "MainPID", "--value", service))
    prior = sql.digest(original)
    plan = Plan(
        reader.spec, prior, prior, sql.digest(PAYLOAD.read_bytes()), observed, reader.identity()
    )
    cut = seal(state, plan, reader, A)
    expect(cut.running == (service, timer))
    ctl("start", service, timer, idle)
    cut.check(reader)
    expect(sql.digest(reader.db.read_bytes()) == baseline)
    if case == "dbwal":
        expect((store / "store.sqlite-wal").stat().st_size > 32)
        recover_case(reader, committed)
        cut.check(reader)
        expect(
            (store / "cut/recovery/raw/store.sqlite-wal").read_bytes()
            == (store / "store.sqlite-wal").read_bytes()
        )
        record(state, "WAL committed row only clone verified")
        sql_blocked(case)
        return
    result = sql_child(state, "migrate", reader.pin)
    # Migration changes the database. The quiescence witness is the writer
    # count, independent of legitimate DDL and recovery.
    cut.check(reader)
    if case == "dbkill":
        expect(result == -signal.SIGKILL and (store / "store.sqlite-journal").exists())
        expect(
            (store / "store.sqlite-journal").read_bytes()[:8]
            == bytes.fromhex("d9d505f920a163d7")
        )
        expect(sql.digest(reader.db.read_bytes()) != baseline)
        recover_case(reader, baseline)
        expect((store / "cut/recovery/raw/store.sqlite-journal").exists())
        record(state, "killed clone verified")
    elif case == "dbrestore":
        expect(result == 0)
        checksum = sql.digest((store / "cut/migration.json").read_bytes())
        expect(sql_child(state, "confirm", reader.pin, checksum) == 0)
        final = sql.digest(reader.db.read_bytes())
        recover_case(reader, final, checksum)
        expect(sql.digest((store / "cut/recovery/raw/store.sqlite").read_bytes()) == final)
        expect(reader.db.read_bytes() == (store / "backups" / A / "backup.sqlite").read_bytes())
        expect((store / "cut/recovery/ack").is_dir())
        try:
            cut.check(reader)
        except Refused:
            record(state, "verified restore old inode authorization denied")
        else:
            raise RuntimeError
        sql_blocked(case)
        return
    elif case == "dbeio":
        expect(result == 23 and (store / "cut/migration_ack").exists())
        record(state, "visible ack EIO")
    else:
        expect(result == 0)
        reader.success = True
    receipt = store / "cut/migration.json"
    actual = sql.digest(receipt.read_bytes()) if receipt.exists() else "0" * 64
    try:
        cut.permit_probe(reader, B, "0" * 64 if reader.success else actual)
    except Refused:
        expect(not (state / "fence/consumed").exists())
    else:
        raise RuntimeError
    if case in PUBLICATIONS:
        packages = state / "packages"
        packages.mkdir(0o700)
        (packages / "baseline").mkdir(0o700)
        (packages / "baseline/current").mkdir(0o700)
        (packages / "baseline/current/run.py").write_bytes(original)
        (packages / "live").symlink_to("baseline")
        # Root-only evidence retained independently after acknowledged SQL success.
        ticket = dict(
            store=plan.store,
            inode=cut.held.st_ino,
            pin=reader.pin,
            migration=actual,
            counters=cut.counters,
            running=cut.running,
            admission=cut.admission,
            attempt=A,
        )
        put(state / "authority", json.dumps(ticket, sort_keys=True).encode())
        child = os.fork()
        if child == 0:
            proof = publish(cut, reader, Release(REV, REV, actual, reader.pin), CURRENT)
            expect(sql.digest(entry(state / "fence/consumed/publication.json")) == proof)
            os.kill(os.getpid(), signal.SIGKILL)
        expect(os.waitstatus_to_exitcode(os.waitpid(child, 0)[1]) == -signal.SIGKILL)
        expect(measure(packages, "pair", prior) == Measurement(REV, REV, True))
        cut.check(reader)
        record(state, "published A to B with compatible backup and both fences held")
    elif reader.success:
        previous = cut.permit_probe(reader, B, actual)
        before = sql.digest(reader.db.read_bytes())
        with lease(case, B, previous):
            ctl("start", *previous)
            await_file(store / "probed")
            pid, observed = (store / "running").read_text().split()
            expect(pid == ctl("show", "-p", "MainPID", "--value", service) and observed == REV)
            expect(reader.active(service) and reader.active(timer) and not reader.active(idle))
            ctl("start", idle)
            expect(ctl("show", "-p", "ConditionResult", "--value", idle) == "no")
            expect(
                reader.inactive_empty(idle) and reader.active(service) and reader.active(timer)
            )
            record(state, "unselected start denied during probe")
            ctl("stop", timer, service)
        expect(before == sql.digest(reader.db.read_bytes()))
        record(state, "verified read-only probe inactive timer preserved")
    else:
        cut.check(reader)
        expect(not (store / "probed").exists())
    sql_blocked(case)


def sql_blocked(case: str) -> None:
    require_guest()
    reader = Database(ROOT / case)
    expect((reader.state / "fence").is_dir() and (reader.store / "cut").is_dir())
    if case in PUBLICATIONS:
        expect(measure(reader.state / "packages", "pair", sql.digest(OLD)).active == REV)
        expect((reader.state / "fence/consumed/published_fenced").is_dir())
    before = sql.digest(reader.db.read_bytes())
    ctl("start", *reader.spec.order())
    expect(all(reader.inactive_empty(unit) for unit in reader.spec.order()))
    expect(before == sql.digest(reader.db.read_bytes()))
    record(reader.state, "restart denied")


def console(operation: str, case: str, attempt: str, approval: str) -> None:
    require_guest()
    expect(case in PUBLICATIONS and attempt == A and approval == B)
    state = ROOT / case
    reader = Database(state)
    ticket = json.loads(entry(state / "authority"))
    fence = state / "fence"
    held = fence.lstat()
    expect(ticket["attempt"] == attempt and held.st_ino == ticket["inode"])
    reader.pin = ticket["pin"]
    reader.success = True
    old = sql.digest(OLD)
    plan = Plan(reader.spec, old, old, old, old, ticket["store"])
    cut = Cut(
        plan,
        fence,
        held,
        attempt,
        tuple(ticket["running"]),
        tuple(ticket["counters"]),
        ticket["admission"],
    )
    request = Release(REV, REV, ticket["migration"], reader.pin)
    service, timer, idle = reader.spec.order()
    expect(cut.running == (service, timer))
    expect(ctl("show", "-p", "RuntimeMaxUSec", "--value", service) == f"{WRITER_LIMIT}s")
    expect(ctl("show", "-p", "TimeoutStopUSec", "--value", service) == "2s")
    expect(ctl("show", "-p", "Restart", "--value", service) == "no")
    revision = reconcile(cut, reader, request, operation, attempt, approval)
    selected = entry(state / "packages/live/current/run.py")
    expect(sql.digest(selected) == revision)
    put(reader.store / "selected", selected)
    os.chown(reader.store / "selected", OWNER, OWNER)
    with lease(case, approval, cut.running):
        try:
            ctl("start", service)
            await_file(reader.store / "business")
            ctl("start", timer)
            pid, actual = (reader.store / "running").read_text().split()
            expect(
                pid == ctl("show", "-p", "MainPID", "--value", service) and actual == revision
            )
            expect(reader.active(timer) and reader.inactive_empty(idle))
            wal = reader.store / "store.sqlite-wal"
            expect(wal.stat().st_size > 32)
            if case == "dbcrash":
                expect(reader.active(service))
                expect(sql_child(state, "business", reader.pin) == 0)
                os.kill(os.getpid(), signal.SIGKILL)
            before = sql.digest(wal.read_bytes())
            try:
                reconcile(cut, reader, request, "rollback", attempt, "c" * 32)
            except Refused:
                pass
            else:
                raise RuntimeError
            expect(before == sql.digest(wal.read_bytes()))
            expect(sql_child(state, "business", reader.pin) == 0)
        finally:
            ctl("stop", timer, service)
    expect(all(reader.inactive_empty(u) for u in reader.spec.order()))
    expect(sql_child(state, "business", reader.pin) == 0)
    put(fence / "decision" / "observed", revision.encode())
    record(state, operation + " verified after SIGKILL and reboot, WAL row preserved")


def killed_window(executable: str) -> None:
    require_guest()
    state = ROOT / "dbcrash"
    reader = Database(state)
    service, timer, idle = reader.spec.order()
    result = subprocess.run(
        [executable, "-B", __file__, "recover", state.name, A, B], timeout=100
    )
    expect(result.returncode == -signal.SIGKILL)
    expect(reader.active(service) and reader.active(timer))
    expect(not Path("/run/dbcrash.permit").exists())
    expect(not (state / "fence/decision/observed").exists())
    pid, _ = (reader.store / "running").read_text().split()
    expect(pid == ctl("show", "-p", "MainPID", "--value", service))
    # No stop or cleanup from the harness until systemd has killed the writer.
    deadline = time.monotonic() + WRITER_LIMIT + 8
    while active(service) != "failed":
        expect(time.monotonic() < deadline)
        time.sleep(0.5)
    expect(ctl("show", "-p", "Result", "--value", service) == "timeout")
    expect(ctl("show", "-p", "MainPID", "--value", service) == "0")
    expect(not (Path("/proc") / pid).exists())
    group = group_events(service)
    expect(not group.exists() or "populated 0" in group.read_text().splitlines())
    expect(sql_child(state, "business", "") == 0)
    expect(reader.inactive_empty(idle))
    ctl("stop", timer)
    ctl("reset-failed", service)
    try:
        console("rollback", state.name, A, B)
    except Refused:
        pass
    else:
        raise RuntimeError
    ctl("start", service, timer)
    expect(all(reader.inactive_empty(u) for u in reader.spec.order()))
    expect(sql_child(state, "business", "") == 0)
    record(
        state,
        "live controller SIGKILL, service timeout, empty cgroup, WAL row retained, replay denied",
    )


class SocketFixture:
    """Actual systemd socket-family observations, only inside the test guest."""

    spec = SocketSpec("fixture-drive", "fixture-drive", True)

    def __init__(self, state: Path) -> None:
        require_guest()
        self.state = state
        self.socket = state / "drive.sock"
        guard = f"[Unit]\nConditionPathExists=!{state}/fence\n"
        self.socket_text = (
            guard
            + "[Socket]\nAccept=yes\nRemoveOnStop=yes\nMaxConnections=4\n"
            + f"ListenStream={self.socket}\n"
        )
        self.template_text = (
            guard
            + "[Service]\nStandardInput=socket\nStandardOutput=socket\n"
            + f"ExecStart=/usr/bin/python3 -B {__file__} socket-worker\nTimeoutStopSec=3\n"
        )

    def install(self) -> None:
        require_guest()
        self.state.mkdir()
        (UNITS / self.spec.unit).write_text(self.socket_text)
        (UNITS / "fixture-drive@.service").write_text(self.template_text)
        ctl("daemon-reload")

    def fence_intact(self) -> bool:
        require_guest()
        marker = self.state / "fence"
        return marker.is_file() and not marker.is_symlink() and marker.stat().st_uid == 0

    def _unit(self, unit: str, fragment: Path, expected: str) -> bool:
        require_guest()
        return (
            not fragment.is_symlink()
            and fragment.stat().st_uid == 0
            and not fragment.stat().st_mode & 0o022
            and fragment.read_text() == expected
            and ctl("show", "-p", "FragmentPath", "--value", unit) == str(fragment)
            and not ctl("show", "-p", "DropInPaths", "--value", unit)
            and ctl("show", "-p", "NeedDaemonReload", "--value", unit) == "no"
        )

    def policy_matches(self, spec: SocketSpec) -> bool:
        require_guest()
        if spec != self.spec or not self._unit(spec.unit, UNITS / spec.unit, self.socket_text):
            return False
        if ctl("show", "-p", "Accept", "--value", spec.unit) != "yes":
            return False
        template = UNITS / "fixture-drive@.service"
        return all(
            self._unit(member, template, self.template_text) for member in self.members(spec)
        )

    def socket_state(self, spec: SocketSpec) -> str:
        require_guest()
        expect(spec == self.spec)
        return active(spec.unit)

    def members(self, spec: SocketSpec) -> tuple[str, ...]:
        require_guest()
        expect(spec == self.spec)
        raw = ctl(
            "list-units",
            "--all",
            "--type=service",
            "--no-legend",
            "--plain",
            "--full",
            "fixture-drive@*.service",
        )
        return spec.members(tuple(line.split()[0] for line in raw.splitlines() if line.strip()))

    def stop(self, unit: str) -> None:
        require_guest()
        if unit != self.spec.unit:
            self.spec.members((unit,))
        ctl("stop", unit)

    def inactive_empty(self, unit: str) -> bool:
        require_guest()
        if unit == self.spec.unit:
            return active(unit) == "inactive"
        self.spec.members((unit,))
        if active(unit) != "inactive" or ctl("show", "-p", "MainPID", "--value", unit) != "0":
            return False
        group = ctl("show", "-p", "ControlGroup", "--value", unit)
        if not group:
            return True
        path = Path(group)
        if not path.is_absolute() or ".." in path.parts:
            return False
        events = Path("/sys/fs/cgroup") / str(path).lstrip("/") / "cgroup.events"
        return not events.exists() or "populated 0" in events.read_text().splitlines()


def socket_case() -> None:
    require_guest()
    reader = SocketFixture(ROOT / "socket-case")
    reader.install()
    ctl("start", reader.spec.unit)
    expect(reader.socket_state(reader.spec) == "active")
    clients = []
    try:
        for _ in range(2):
            client = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            clients.append(client)
            client.settimeout(5)
            client.connect(str(reader.socket))
            client.sendall(b"ping\n")
            with client.makefile("rb") as response:
                expect(response.readline() == b"ready\n")
        members = reader.members(reader.spec)
        expect(len(members) == 2 and all(active(unit) == "active" for unit in members))
        marker = reader.state / "fence"
        with marker.open("xb") as stream:
            stream.write(b"fixture fence\n")
            stream.flush()
            os.fsync(stream.fileno())
        fd = os.open(reader.state, os.O_DIRECTORY | os.O_RDONLY)
        try:
            os.fsync(fd)
        finally:
            os.close(fd)
        result = quiesce(reader.spec, reader)
        expect(result.was_active and result.observed_members == members)
        expect(all(reader.inactive_empty(u) for u in members))
        ctl("start", reader.spec.unit)
        expect(reader.socket_state(reader.spec) == "inactive")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as blocked:
            blocked.settimeout(1)
            try:
                blocked.connect(str(reader.socket))
            except OSError:
                pass
            else:
                raise RuntimeError("socket accepted after fence")
        expect(reader.fence_intact())
        print("ANSIBLER_VM socket two instances quiesced, ingress fenced", flush=True)
    finally:
        for client in clients:
            client.close()


def main() -> None:
    require_guest()
    import sys

    if len(sys.argv) > 1:
        unit = sys.argv[1]
        if unit == "socket-worker":
            expect(sys.stdin.buffer.readline() == b"ping\n")
            sys.stdout.buffer.write(b"ready\n")
            sys.stdout.buffer.flush()
            sys.stdin.buffer.readline()
            return
        if unit in ("recover", "rollback"):
            expect(len(sys.argv) == 5)
            console(unit, sys.argv[2], sys.argv[3], sys.argv[4])
            return
        if unit == "sql":
            writer(sys.argv[2])
            return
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
        for case in SQL_CASES:
            sql_blocked(case)
        for op, case in (("recover", "dbpublish"), ("rollback", "dbback")):
            subprocess.run(
                [sys.executable, "-B", __file__, op, case, A, B], check=True, timeout=100
            )
        killed_window(sys.executable)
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
    socket_case()
    for case in SQL_CASES:
        sql_case(case)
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
