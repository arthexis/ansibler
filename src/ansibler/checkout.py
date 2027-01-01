"""Read-only observation of a trusted, stationary consumer checkout.

A Git commit identifies the observed source. It grants no permissions and
does not replace the controller's artifact custody or release fence.
"""

import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

GIT = "/usr/bin/git"
ENV = {
    "PATH": "/usr/bin:/bin",
    "LC_ALL": "C",
    "GIT_CONFIG_NOSYSTEM": "1",
    "GIT_CONFIG_GLOBAL": "/dev/null",
    "GIT_OPTIONAL_LOCKS": "0",
    "GIT_TERMINAL_PROMPT": "0",
}


class UnverifiedCheckout(ValueError):
    """A checkout cannot supply a reliable local revision."""


@dataclass(frozen=True)
class CheckoutRevision:
    commit: str


def _git(root: Path, *args: str) -> bytes:
    try:
        result = subprocess.run(
            [
                GIT,
                "--no-optional-locks",
                "-c",
                "core.fsmonitor=false",
                "-c",
                "core.untrackedCache=false",
                "-c",
                "core.hooksPath=/dev/null",
                *args,
            ],
            cwd=root,
            env=ENV,
            stdin=subprocess.DEVNULL,
            stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL,
            check=True,
            timeout=15,
        )
    except (OSError, subprocess.SubprocessError):
        raise UnverifiedCheckout("checkout observation refused") from None
    return result.stdout


def observe_checkout(root: Path) -> CheckoutRevision:
    """Observe HEAD once for the entire attempt, without a caller-supplied SHA.

    The path must be a trusted, already provisioned Git checkout. This
    function neither fetches nor stages files, and never authorizes deploy.
    A clean status excludes ordinary uncommitted changes, not a forged
    checkout, ignored files, replaced repository config or concurrent edits.
    The owner must maintain the reviewed release's custody until use.
    """
    try:
        if not root.is_absolute() or root.resolve(strict=True) != root or not root.is_dir():
            raise UnverifiedCheckout("checkout observation refused")
        top = os.fsdecode(_git(root, "rev-parse", "--show-toplevel").rstrip(b"\n"))
        if Path(top) != root:
            raise UnverifiedCheckout("checkout observation refused")
        first = _git(root, "rev-parse", "--verify", "HEAD^{commit}").strip()
        if not re.fullmatch(rb"(?:[0-9a-f]{40}|[0-9a-f]{64})", first):
            raise UnverifiedCheckout("checkout observation refused")
        if _git(
            root,
            "status",
            "--porcelain=v1",
            "-z",
            "--untracked-files=normal",
            "--ignore-submodules=none",
        ):
            raise UnverifiedCheckout("checkout is not clean")
        second = _git(root, "rev-parse", "--verify", "HEAD^{commit}").strip()
        if first != second:
            raise UnverifiedCheckout("checkout changed during observation")
    except OSError:
        raise UnverifiedCheckout("checkout observation refused") from None
    return CheckoutRevision(first.decode("ascii"))
