"""Run only inside the disposable offline R9b container."""

import fcntl
import hashlib
import importlib
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path
from typing import Any

LAB = Path("/lab")
CLI = LAB / "gway-remote"
HOME = LAB / "owner"
DB = HOME / "private/ledger.sqlite"
LINK = LAB / "current"


def sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def image() -> tuple[str, int, int]:
    info = DB.stat()
    return sha(DB), info.st_ino, info.st_mtime_ns


def cli(*args: str) -> dict[str, Any]:
    cmd = [str(CLI), "provider", *args, "--ledger", str(DB), "-j"]
    data: dict[str, Any] = json.loads(subprocess.check_output(cmd))
    return data


def test(retarget: bool) -> None:
    os.chdir(HOME)
    os.environ.update(HOME=str(HOME), ANSIBLE_COLLECTIONS_PATH=str(HOME))
    if not retarget:
        subprocess.run(["ansible-galaxy", "collection", "build", "/lab/gway"], check=True)
        subprocess.run(
            [
                "ansible-galaxy",
                "collection",
                "install",
                "./ansibler-gway-0.3.2.tar.gz",
                "--offline",
                "-p",
                str(HOME),
            ],
            check=True,
        )
        DB.parent.mkdir(0o700)
        assert cli("init")["status"] == "initialized"
    entry = LINK / "example"
    manifest = dict(
        source_id="example",
        schema_version=1,
        transport=dict(
            type="stdio", executable=str(entry), argv=[str(entry)], executable_sha256=sha(entry)
        ),
        tools=[dict(name="read", description="Example", inputSchema={"type": "object"})],
    )
    params: dict[str, Any] = dict(
        binary=str(CLI),
        binary_sha256=sha(CLI),
        ledger=str(DB),
        generation=0,
        state="present",
        source_id="example",
        manifest=manifest,
    )

    def play(label: str, expected: int, check: bool = False, **extra: object) -> None:
        previous = image()
        task = {"ansibler.gway.provider_register": {**params, **extra}, "no_log": True}
        spec = dict(hosts="localhost", connection="local", gather_facts=False, tasks=[task])
        Path("test.yml").write_text(json.dumps([spec]))
        cmd = ["ansible-playbook", "-i", "localhost,", "test.yml"]
        if check:
            cmd.append("--check")
        result = subprocess.run(cmd, check=False, capture_output=True, text=True, timeout=90)
        assert result.returncode == (2 if expected < 0 else 0), (label, result.stdout[-600:])
        if expected >= 0:
            assert f"changed={expected}" in result.stdout
        if check or expected <= 0:
            assert image() == previous
        print("R9B PASS", label, flush=True)

    if not retarget:
        play("plan", 1, True)
        for value in (False, True, "0", 0.0):
            play(f"reject generation {value!r}", -1, generation=value)
        play("reject serialized mapping", -1, manifest=json.dumps(manifest))
        play("reject bool version", -1, manifest={**manifest, "schema_version": True})
        with (DB.parent / ".remote-ledger-writer.lock").open("rb") as held:
            fcntl.flock(held, fcntl.LOCK_EX)
            play("busy", -1)
        play("register", 1)
        play("same alias exact retry", 0)
        play("no-op plan", 0, True)
        assert cli("status", "example")["generation"] == 1
        return
    play("same bytes different alias evidence", -1, generation=1)
    params["manifest"] = {**manifest, "revision": "a" * 40}
    play("stale generation", -1)
    params["generation"] = 1
    play("update plan", 1, True)
    play("update", 1)
    assert cli("status", "example")["generation"] == 2
    params.update(state="absent", generation=2)
    del params["manifest"]
    play("withdraw plan", 1, True)
    play("withdraw", 1)
    play("withdraw retry", 0)
    assert cli("status", "example")["generation"] == 3

    # Discard only the reply of the real mutation in the installed adapter.
    sys.path.insert(0, str(HOME))
    adapter = importlib.import_module(
        "ansible_collections.ansibler.gway.plugins.modules.provider_register"
    )

    params.update(state="present", generation=3, manifest={**manifest, "revision": "b" * 40})
    registry = adapter.Registry(params)
    original = registry.call
    calls: list[str] = []

    def lost(args: list[str], payload: bytes = b"") -> dict[str, Any]:
        calls.append(args[0])
        result: dict[str, Any] = original(args, payload)
        if args[0] == "register":
            raise TimeoutError
        return result

    registry.call = lost
    try:
        registry.run(False)
    except TimeoutError:
        assert registry.pending
    else:
        raise AssertionError
    try:
        registry.run(False)
    except ValueError:
        assert calls == ["validate", "status", "register"]
    else:
        raise AssertionError
    assert cli("status", "example")["generation"] == 4
    print("R9B PASS lost mutation reply, no replay", flush=True)


def main() -> None:
    assert Path("/.dockerenv").exists() and os.geteuid() == 0 and not HOME.exists()
    HOME.mkdir(0o700)
    os.chown(HOME, 10001, 10001)
    for index in range(2):
        folder = LAB / str(index)
        folder.mkdir()
        shutil.copy("/usr/bin/false", folder / "example")
        if index:
            LINK.unlink()
        LINK.symlink_to(folder)
        child = os.fork()
        if child == 0:
            os.setgroups([])
            os.setgid(10001)
            os.setuid(10001)
            test(bool(index))
            os._exit(0)
        assert os.waitpid(child, 0)[1] == 0


if __name__ == "__main__":
    main()
