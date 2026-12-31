"""Command-line entry point."""

import argparse
import json
import subprocess
import sys
from dataclasses import asdict
from importlib.metadata import version
from pathlib import Path
from time import monotonic

from .check import check
from .scaffold import CONSUMER, TEMPLATE, scaffold


def main() -> int:
    if sys.argv[1:2] == ["deploy"]:
        from .deploy import deploy

        return deploy(sys.argv[2:])
    parser = argparse.ArgumentParser(prog="ansibler", allow_abbrev=False)
    parser.add_argument(
        "--version", action="version", version=f"ansibler {version('ansibler')}"
    )
    operations = parser.add_subparsers(required=True, dest="operation")
    init = operations.add_parser("init", help="plan a versioned scaffold", allow_abbrev=False)
    init.add_argument(
        "directory", nargs="?", type=Path, help="existing project root (default .)"
    )
    init.add_argument(
        "--target", action="append", type=Path, help="named alternative to directory"
    )
    init.add_argument("--template", choices=(TEMPLATE, CONSUMER), default=TEMPLATE)
    init.add_argument("--provider", help="consumer-v1 logical provider identifier")
    mode = init.add_mutually_exclusive_group()
    mode.add_argument("--write", action="store_true", help="create missing files only")
    mode.add_argument("--check", action="store_true", help="exit 1 on drift without writing")
    mode.add_argument(
        "-M",
        "--no-mutate",
        "--dry-run",
        "--plan",
        action="store_true",
        help="preview only (default)",
    )
    init.add_argument("-j", "--json", action="store_true", help="print a JSON result")
    init.add_argument("-t", "--timed", action="store_true", help="report duration on stderr")
    inspect = operations.add_parser(
        "check", help="scan local Ansible YAML without running plays", allow_abbrev=False
    )
    inspect.add_argument("directory", nargs="?", type=Path)
    inspect.add_argument("--target", action="append", type=Path)
    inspect.add_argument(
        "--lifecycle-root",
        type=Path,
        help="absolute offline Galaxy installation root for the pinned lifecycle contract",
    )
    inspect.add_argument("-j", "--json", action="store_true")
    inspect.add_argument("-t", "--timed", action="store_true")
    evidence = operations.add_parser(
        "evidence",
        help="check signed revision evidence from stdin (read-only)",
        allow_abbrev=False,
    )
    evidence.add_argument("gate", choices=("plan", "apply", "status"))
    for name in (
        "attempt",
        "challenge",
        "manifest",
        "requested",
        "authority-key",
        "observer-key",
    ):
        evidence.add_argument("--" + name, required=True)
    args = parser.parse_args()
    if args.operation == "evidence":
        from .evidence import Request, evaluate

        request = Request(
            args.gate,
            args.attempt,
            args.challenge,
            args.manifest,
            args.requested,
            args.authority_key,
            args.observer_key,
        )
        result = evaluate(request, sys.stdin.buffer.read(16385))
        print(json.dumps(result, sort_keys=True))
        return 0 if result["accepted"] else 1
    if args.target and (args.directory or len(args.target) != 1):
        parser.error("supply directory or --target, not both")
    target: Path = args.target[0] if args.target else args.directory or Path(".")
    start = monotonic()
    try:
        if args.operation == "check":
            return check(target, args.json, args.lifecycle_root)
        if (args.template == CONSUMER) != (args.provider is not None):
            parser.error("--provider is required exclusively for consumer-v1")
        entries = scaffold(target, write=args.write, provider=args.provider)
        ids = {"missing": "INIT001", "conflict": "INIT002"}
        if args.json:
            print(
                json.dumps(
                    {
                        "template": args.template,
                        "files": [{**asdict(e), "rule_id": ids.get(e.status)} for e in entries],
                    },
                    sort_keys=True,
                )
            )
        else:
            for entry in entries:
                print(f"{entry.status:10} {entry.path} {ids.get(entry.status, '')}".rstrip())
        return int(
            any(
                e.status == "conflict" or (args.check and e.status == "missing")
                for e in entries
            )
        )
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        print(f"ansibler {args.operation} failed: {exc}", file=sys.stderr)
        return 2
    finally:
        if args.timed:
            print(f"{args.operation} {monotonic() - start:.3f}s", file=sys.stderr)
