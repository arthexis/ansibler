"""Disposable, pipe-owned lab services. Never run provider code."""

import select
import subprocess
import sys
from graphlib import TopologicalSorter

from .declaration import PHASES, Release

WORKER = """
import sys
for line in sys.stdin.buffer:
    if line != b'ping\\n':
        sys.exit(1)
    print('ready', flush=True)
"""


def schedule(release: Release) -> dict[str, object]:
    if (
        not release.authority
        or release.authority.profile != "lab"
        or release.entrypoints
        or release.migrations
        or release.sockets
        or not release.services
        or len(release.services) + len(release.timers) > 16
        or [(h.phase, h.path) for h in release.hooks]
        != [(phase, f"hooks/{phase}/main.yml") for phase in PHASES]
    ):
        raise ValueError
    deps = {s.name: s.needs for s in release.services}
    order = list(TopologicalSorter(deps).static_order())
    order.extend(t.name + ".timer" for t in release.timers)
    return dict(
        provider=release.provider,
        revision=release.revision,
        start=order,
        stop=order[::-1],
        writers={s.name: s.writers for s in release.stores},
        triggers={t.name: t.service for t in release.timers},
    )


class Workers:
    def __init__(self) -> None:
        self.live: dict[str, subprocess.Popen[bytes]] = {}

    def verify(self, order: list[str]) -> None:
        if list(self.live) != order:
            raise RuntimeError
        for child in self.live.values():
            assert child.stdin and child.stdout
            child.stdin.write(b"ping\n")
            child.stdin.flush()
            if (
                not select.select([child.stdout], [], [], 3)[0]
                or child.stdout.readline() != b"ready\n"
                or child.poll() is not None
            ):
                raise RuntimeError

    def start(self, order: list[str]) -> None:
        if list(self.live) != order[: len(self.live)]:
            raise RuntimeError
        self.verify(list(self.live))
        for name in order[len(self.live) :]:
            self.live[name] = subprocess.Popen(
                [sys.executable, "-I", "-S", "-B", "-c", WORKER],
                cwd="/",
                env={},
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.DEVNULL,
            )
            self.verify(list(self.live))

    def stop(self, order: list[str]) -> None:
        for name in reversed(order):
            if name in self.live:
                child = self.live[name]
                if child.poll() is not None:
                    raise RuntimeError
                child.communicate(timeout=3)
                if child.returncode != 0:
                    raise RuntimeError
                del self.live[name]
        self.verify([])

    def cleanup(self) -> None:
        for child in self.live.values():
            child.kill()
            child.communicate(timeout=3)
