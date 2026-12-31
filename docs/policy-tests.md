# Policy checks and coverage

This slice is measured against 574af61. The parser collects direct variable
keys once per context, following lists of bindings and leaving nested data
alone. Source locations and inherited modifiers still belong to the parser.
The graph owns canonical parsing, import resolution and cycle detection.
Policy traversal tracks every reachable phase per artifact. Only after that
does the task pass check global arguments and reachable effects. An orphan
still gets argument checks. Any non-cut phase still makes a write unsafe.

## Test inventory

| Boundary | Cases and entry point |
| --- | --- |
| Parser and graph | test_graph.py covers shared imports, cycles, roles, dynamic context, source spans and isolation. |
| Policy in memory | test_policy.py uses a fresh deployment tree. Cases include nested bindings, orphan arguments, unknown effects, shared migration scope and writes across phases. |
| Installed policy | tests/integration/test_policy_cli.py owns the preflight and closed-context cases moved from test_policy.py. It retains the repeatability check and all 23 context rows. |
| Other installed tests | test_contracts.py, test_consumer.py, test_evidence.py, test_lab.py, test_cli.py, test_sqlite.py and test_provider_register.py still include process boundaries. Their existing discovery command stays required. |
| Recovery | test_publication.py and SQLite, scheduler, lifecycle and cut tests retain separate fault points. Publication and recovery must independently measure disk state. No cached proof crosses that boundary. |
| Hosted integration | baseline.py, bootstrap.py and r9b.py have explicit CI steps. The disposable-systemd job runs tests/vm/boot.sh and guest.py. Only the isolation tests import the guest locally with effects blocked. |

Run both discovery commands in [bootstrap.md](bootstrap.md) with a canonical
absolute PATH for the installed CLI. For a focused in-memory run use
`python -m unittest discover -s tests/unit -p test_policy.py -v`.
Do not launch the VM adapter directly on the controller.

The base has 123 discovered methods. Two moved to installed integration,
three were added in memory and none were removed. All fixture groups have
consumers: local in graph tests, contracts in contract tests, compat and
consumer in consumer tests, deployment and unsafe-preflight in policy tests.
No orphaned test or fixture was identified in this inventory. This is a
discovery and behavior inventory, not a statement of branch coverage.

For the shared three-phase fixture, wrapping policy.json.loads after scan
measured 10 calls before and 4 after for four tasks. Both reports contain
PHASE001 at hooks/switch.yml and DB004 at release.yml. This counts policy
argument decoding only. It does not predict total CLI latency.

For installed equivalence, compare exit code, stdout and stderr for text
and JSON checks on ansible/, deployment, local, contracts and the external
A5 candidate at gway-remote-rust a9c2e00. The first three return 0 and the
last two return 1. The A5 fixture is comparison evidence only. It is not a
test dependency or an exception to PHASE002 or PHASE003.
