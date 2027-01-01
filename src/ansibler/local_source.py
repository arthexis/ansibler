"""Observe the locally supplied deployment source without any Git dependency."""

import hashlib
import json
import os
import stat
from dataclasses import dataclass
from pathlib import Path

from ruamel.yaml import YAML
from ruamel.yaml.error import YAMLError

from .declaration import Release, decode

MAX_SOURCE_FILE = 1024 * 1024


class InvalidLocalSource(ValueError):
    """The selected local deployment files cannot be read or decoded."""


@dataclass(frozen=True)
class LocalSource:
    release: Release
    declaration_sha256: str
    # Files observed by this primitive, not a full application artifact digest.
    deployment_inputs_sha256: str


def _read(root: Path, relative: str) -> bytes:
    source = root / relative
    if source.resolve(strict=True) != source or not source.is_relative_to(root):
        raise InvalidLocalSource("invalid local deployment input")
    before = source.lstat()
    if not stat.S_ISREG(before.st_mode) or not 0 < before.st_size <= MAX_SOURCE_FILE:
        raise InvalidLocalSource("invalid local deployment input")
    with source.open("rb") as stream:
        raw = stream.read(MAX_SOURCE_FILE + 1)
    after = source.lstat()

    def signature(s: os.stat_result) -> tuple[int, ...]:
        return (s.st_dev, s.st_ino, s.st_size, s.st_mtime_ns, s.st_ctime_ns)

    if len(raw) != before.st_size or signature(before) != signature(after):
        raise InvalidLocalSource("deployment input changed during observation")
    return raw


def observe_local_source(root: Path) -> LocalSource:
    """Read the supplied files as-is; no branch, clean checkout, or Git needed.

    Accept a local directory, whether a working tree, modified checkout or
    extracted source archive. Commit metadata, if independently available,
    is optional receipt context. This observation does not confer runtime
    authority or attest the full application artifact.
    """
    try:
        root = root.resolve(strict=True)
        if not root.is_dir():
            raise InvalidLocalSource("invalid local deployment directory")
        launcher = _read(root, "deploy.sh")
        if not (root / "deploy.sh").stat().st_mode & 0o111 or b"\0" in launcher:
            raise InvalidLocalSource("invalid local deployment launcher")
        yaml = YAML(typ="safe", pure=True)
        raw = _read(root, "ansible/release.yml")
        release = decode(yaml.load(raw))
        inputs = {
            "deploy.sh": hashlib.sha256(launcher).hexdigest(),
            "ansible/release.yml": hashlib.sha256(raw).hexdigest(),
        }
        for hook in release.hooks:
            path = "ansible/" + hook.path
            data = _read(root, path)
            # A hook is a native task list; graph/import validation remains
            # the scanner's job. Do not execute or interpolate YAML here.
            if not isinstance(yaml.load(data), list):
                raise InvalidLocalSource("invalid local deployment hook")
            inputs[path] = hashlib.sha256(data).hexdigest()
        digest = hashlib.sha256(json.dumps(inputs, sort_keys=True).encode()).hexdigest()
        return LocalSource(release, inputs["ansible/release.yml"], digest)
    except InvalidLocalSource:
        raise
    except (OSError, ValueError, TypeError, RecursionError, YAMLError):
        raise InvalidLocalSource("invalid local deployment source") from None
