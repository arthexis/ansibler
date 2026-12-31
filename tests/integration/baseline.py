"""Report a reproducible graph workload on a trusted synthetic corpus."""

import json
import resource
import subprocess
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest.mock import patch

from ansibler import adapter
from ansibler.graph import scan

with TemporaryDirectory() as work:
    root = Path(work)
    shared = "shared.yml"
    (root / shared).write_text("- ansible.builtin.ping: {}\n")
    for i in range(100):
        (root / f"tasks-{i}.yml").write_text(
            "- ansible.builtin.import_tasks: shared.yml\n" + "- ansible.builtin.ping: {}\n" * 9
        )
    with patch.object(adapter, "_load", wraps=adapter._load) as parse:
        graph = scan(root)
        assert parse.call_count == len(graph.artifacts) == 101
    start = perf_counter()
    result = json.loads(subprocess.check_output(["ansibler", "check", work, "--json"]))
    seconds = perf_counter() - start
    assert result["summary"] == {"files": 101, "tasks": 1001, "errors": 0, "unverified": 0}
    print(
        json.dumps(
            {
                "graph_parses": parse.call_count,
                "cli_seconds": round(seconds, 3),
                "child_max_rss_kib": resource.getrusage(resource.RUSAGE_CHILDREN).ru_maxrss,
                **result["summary"],
            },
            sort_keys=True,
        )
    )
