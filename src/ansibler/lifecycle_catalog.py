"""One reviewed offline Galaxy package. Never add it to a plugin search path."""

import ast
import hashlib
import json
import os
import stat
from pathlib import Path
from typing import Any

from ruamel.yaml import YAML

FQCN = "ansibler.lifecycle.sqlite_migrate"
VERSION = "0.7.0"
# Sorted Galaxy manifests, including every reviewed file digest.
RELEASE = "75517ee59435099f8b4954198b438efb1a84784fc03ec08fee3ab2e4e9e72f54"
MODULE = "plugins/modules/sqlite_migrate.py"


def _require(ok: bool) -> None:
    if not ok:
        raise ValueError("unapproved lifecycle package")


def _trusted(path: Path, directory: bool) -> None:
    info = path.lstat()
    _require(info.st_uid in (0, os.geteuid()) and not info.st_mode & 0o022)
    if directory:
        _require(stat.S_ISDIR(info.st_mode))
    else:
        _require(stat.S_ISREG(info.st_mode) and info.st_nlink == 1 and info.st_size <= 262144)


def _read(path: Path) -> bytes:
    _trusted(path, False)
    return path.read_bytes()


def _unique(items: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(items)
    _require(len(result) == len(items))
    return result


def _package(root: Path, project: Path) -> bytes:
    _require(root.is_absolute() and root.resolve(strict=True) == root)
    base = root / "ansible_collections/ansibler/lifecycle"
    project = project.resolve(strict=True)
    _require(not base.is_relative_to(project) and not project.is_relative_to(base))
    for path in (*reversed(base.parents), base):
        if (
            path == Path("/tmp")
            and path.lstat().st_uid == 0
            and path.lstat().st_mode & stat.S_ISVTX
        ):
            continue
        _trusted(path, True)
    manifest = json.loads(_read(base / "MANIFEST.json"), object_pairs_hook=_unique)
    info = manifest["collection_info"]
    _require(
        (info["namespace"], info["name"], info["version"]) == ("ansibler", "lifecycle", VERSION)
    )
    raw = _read(base / "FILES.json")
    _require(
        manifest["file_manifest_file"].pop("chksum_sha256") == hashlib.sha256(raw).hexdigest()
    )
    inventory = json.loads(raw, object_pairs_hook=_unique)
    inventory["files"].sort(key=lambda item: item["name"])
    canonical = json.dumps([manifest, inventory], sort_keys=True).encode()
    _require(hashlib.sha256(canonical).hexdigest() == RELEASE)
    # Use names only after authenticating the entire inventory. Check for
    # unexpected plugins and retain the very bytes that passed verification.
    entries = {item["name"]: item for item in inventory["files"]}
    source = b""
    for name, item in entries.items():
        path = base / name
        if item["ftype"] == "dir":
            _trusted(path, True)
            expected = {
                Path(key).name
                for key in entries
                if key != "." and Path(key).parent == Path(name)
            }
            if name == ".":
                expected.update(("FILES.json", "MANIFEST.json"))
            _require(set(os.listdir(path)) == expected)
        else:
            data = _read(path)
            _require(hashlib.sha256(data).hexdigest() == item["chksum_sha256"])
            if name == MODULE:
                source = data
    return source


def documentation(root: Path, project: Path) -> dict[str, Any]:
    return _literal(_package(root, project))


def _literal(source: bytes) -> dict[str, Any]:
    (value,) = [
        node.value
        for node in ast.parse(source).body
        if isinstance(node, ast.Assign)
        and any(isinstance(t, ast.Name) and t.id == "DOCUMENTATION" for t in node.targets)
    ]
    if not isinstance(value, ast.Constant) or not isinstance(value.value, str):
        raise ValueError("missing literal documentation")
    doc: dict[str, Any] = YAML(typ="safe", pure=True).load(value.value)
    _require(doc["module"] == "sqlite_migrate" and doc["version_added"] == "0.5.0")
    return doc
