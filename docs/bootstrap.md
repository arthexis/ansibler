# Bootstrap boundary and contributor checks

The trusted seed is the Python package, build metadata and the two literal
resources in `src/ansibler/templates/v1/`. The install playbook is both
a seed resource and a checked-in generated example. It installs a trusted
local wheel and hash-locked dependencies from a trusted wheelhouse into a dedicated venv via ansible.builtin.pip. It never runs
the generator. The generator copies package resources as bytes and never
runs Ansible, interprets Jinja or installs packages.

1. Prepare a fresh wheelhouse with the reviewed runtime lock. Build the wheel and source distribution from the seed.
2. Run the committed `deploy.sh` from the exported bundle on a disposable
   local target, with a qualified Python 3.12 or 3.13 and its venv support. The launcher
   reuses a compatible local Ansible controller when present,
   or installs a temporary controller from the offline wheelhouse; then calls
   the existing playbook. The product venv independently selects a Python ABI
   matching its wheelhouse, even when the controller uses another minor version.
   No prior Ansibler, Git checkout or network is needed.
3. Use that target's absolute CLI entry point to generate a fresh project.
4. Compare the complete generated tree with the tracked `ansible/` tree.
   Regenerate twice. Paths, contents, inode numbers and modification times
   must stay unchanged.
5. Run that generated playbook against a second, fresh private directory.
   Its installed CLI must produce the same golden tree and pass both
   no-op checks. Stop after this second generation.
6. Add local YAML and hook notes to the second project and verify another
   no-op. Edit the managed playbook and remove its generated README.
   A conflict must preserve the entire changed tree, including the absence
   of the README.

This is a finite fixed point. For the first bootstrap without a committed
example, run the same playbook directly from the v1 resource directory.
When changing the seed, build in a clean tree and generate into a new
temporary directory. Review the diff against `ansible/` before integrating
the new example. Never hand-edit the example as a second template.

A0 keeps a flat `ansible/install.yml` because there is one standalone
playbook. The checked-in example serves as the passing fixture and golden
tree. Service declarations, shared collections, roles, migration hooks
and a general rule engine are deferred.

## Run the checks

From the checkout with the README build environment activated and
one wheel in dist, run the following commands.

```sh
python -m pip install --no-index dist/*.whl
ruff format --check src tests
ruff check src tests
mypy
python -m unittest discover -s tests/unit -v
python -m unittest discover -s tests/integration -v
ansible-playbook -i localhost, --syntax-check ansible/install.yml
ansible-lint --offline ansible/install.yml
ansibler check ansible/ --json
python tests/integration/bootstrap.py dist/*.whl
```

The integration test first exercises a rejected symlink target. It then
installs twice through `deploy.sh` from an exported bundle with neither the
Ansibler nor the Ansible CLI on PATH, requires zero Ansible changes on the second pass and
verifies the fixed point outside the checkout. Run it without Python
optimization so its assertions are enabled.

## Scaffold diagnostics v1

The JSON output includes a template revision and ordered files.
`INIT001` marks a missing output and `INIT002` a collision, including
a symlink, a multi-link file, a non-regular file or changed bytes.
Matching and created outputs have a null rule ID. Treat a conflict at
the directory itself as blocking the whole scaffold.

## Compatible controller reuse

The standalone bundle ships `bootstrap/controller.sh` and
`bootstrap/controller_probe.py`. The launcher checks the installed Ansible
core's runtime compatibility using an isolated qualified interpreter. A
stable ansible-core 2.14 or newer with working native playbook and galaxy
imports may be reused; the distribution's dependency versions need not match
the development/parser wheel lock. The exact lock still controls parser/linting
and the offline fallback. It checks the operator's
explicitly selected local
`ANSIBLER_CONTROLLER_PYTHON`, the detector interpreter, and PATH candidates, and can recognize an absolute Python shebang
from an installed `ansible-playbook` without executing the launcher. If no
compatible interpreter is available, the existing hash-verified offline
venv fallback remains. A private temporary HOME, config and bundled
collections are used in both paths. No system package is installed or
changed to make reuse work. This is local compatibility, not a new
authorization layer. Only the consumer's own installed files persist.

The fallback emits one local `user.warning` message via `logger` (tag
`ansibler`) per invocation, recommending a compatible installed Ansible.
If no local journal/syslog endpoint is available, the warning remains on
stderr and deployment continues. Normal reuse emits no journal warning.

### Distribution controller qualification

The fallback diagnosis names missing Ansible, unsupported Python,
incompatible core or dependencies, or probe failure, and reports the exact
core version required by the bundle. Only fixed diagnostic categories are
logged, never candidate paths or raw exception output. The existing native bundle CI exercises stock distribution controllers in
disconnected containers: Ubuntu 24.04 Noble (Python 3.12/core 2.16) and
Debian 13 Trixie (Python 3.13/core 2.19) use their installed runtimes;
Debian 12 Bookworm (Python 3.11/core 2.14) likewise uses its installed runtime.
The same playbook must succeed twice with the second run unchanged. The package version and Python version are recorded
before and after; no system package is modified. The separate positive reuse
fixture installs just the exact core dependency closure, without Ansibler or
ansible-lint, and the real launcher must reuse it without a journal warning.

Runtime reuse is intentionally separate from the maintained development
core pin. A compatible installed runtime can be used without installing
Ansibler; incompatible or missing runtimes fall back to the reviewed offline
bundle. No additional per-distribution CI workflow is required. Individual
consumer deployments retain their normal validation and fail-closed recovery.
The maintained development core pin still changes the exact wheel lock. See the
[Ubuntu package record](https://packages.ubuntu.com/noble/ansible-core)
and [upstream lifecycle matrix](https://docs.ansible.com/projects/ansible/latest/reference_appendices/release_and_maintenance.html).

## Disposable systemd accreditation timing

CI prepares the same Ubuntu guest and validates the same real two-boot
lifecycle in a container with no network or host mounts. It exposes the
runner's KVM device only if available; a bounded diskless QMP probe must
confirm hardware acceleration before selecting KVM, otherwise it selects
threaded TCG. A failed actual guest run is never retried with a different
accelerator. Logs report container preparation, image creation, selected
accelerator and guest runtime separately. All guest assertions and existing
boot deadlines are retained.

## Parallel bootstrap checks

The original `bootstrap` check is a fail-closed join. One preparation job
builds the product wheel and verifies the runtime lock, then publishes the
CI wheel set and SHA-256 manifest bound to its exact checkout. Unit/static,
integration, and native installer/fallback tests download that same input
and run concurrently with their own offline environments. Their commands
and assertions are retained. Only after every shard succeeds does the
existing bootstrap gate publish the independently checked deployment
bundle under its original artifact name.

### Controller platform and pin policy

`requirements-runtime.txt` is the canonical controller/parser version and wheel
hash lock. `python bootstrap/sync_pins.py` regenerates the runtime part of the
CI requirements, package dependency metadata, and static parser pins;
`--check` validates these in CI. Only independent test/build tools are pinned
in `requirements-ci-tools.txt`. Do not edit derived runtime versions.

Deployment discovery runs with a stock Python 3.11+ interpreter; compatible
controllers use qualified Python 3.11, 3.12 or 3.13. The installed runtime may use
stable core 2.14 or newer; development and bundled fallback use the exact
runtime lock.
Wheelhouses are built for their native Python ABI and architecture, not
interchangeable across platforms. An explicitly specified
`ANSIBLER_CONTROLLER_PYTHON` (absolute path) need not be on PATH. Unqualified
distribution Ansible is not modified. Missing qualified Python is reported
before starting the playbook or writing to the target. Debian 12 ARM64
can run existing compatible playbooks on its stock controller. Installing the
Ansibler product or using its wheel fallback still requires a separately managed
maintained Python 3.12/3.13 interpreter with venv; the wheel fallback does not
supply CPython itself. Debian 13 ARM64 can
use its native Python 3.13 with the corresponding wheels. These are
qualification targets, not authorization to install system packages.

### Existing local application playbooks

A consumer that already owns its installation lifecycle can commit the shared
`bootstrap/run-playbook.sh`, `controller.sh`, and `controller_probe.py` from
an exact Ansibler revision. The wrapper invokes the same local playbook with
the selected controller and reports its source and core version; caller-owned
locks, roles, argument validation and service recovery are unchanged. Native
reuse needs no product wheel or installed Ansibler. If no native controller
qualifies, the existing offline mechanism requires a prepared hash-locked
`wheelhouse/`; it never downloads dependencies or upgrades system packages.
The current development/lint lock remains independent.

For a consumer that has an existing Ubuntu 22.04 native-runtime contract,
a checked-in `bootstrap/controller-profile` containing exactly
`native-jammy-2.12` followed by a newline enables the additional native
Python 3.10 / Ansible Core 2.12 compatibility pair. The normal 2.14+
controller qualification and exact offline wheel pins remain unchanged.
An unknown profile refuses selection; it is not an environment override.
Use only with the consumer's own tested playbooks and existing lifecycle
controls.



## Common deployment timing

Use the source-shipped `bootstrap/run-timed-playbook.sh` in a standalone
local bundle instead of duplicating timing in the product launcher. It delegates
to the same native-first `run-playbook.sh`; it does not choose deployment
operations, authorize targets, acquire product locks or change playbook effects.
Copy the runner, `timed_playbook.py` and `callback_plugins/ansibler_timing.py`
alongside the existing controller bootstrap files at the same source revision.

Mark the existing Ansible lifecycle tasks with `ansibler_phase_pre_cut`,
`ansibler_phase_cut` and `ansibler_phase_post_cut`. Separately tag the real
service stop request(s) `ansibler_critical_begin` and the final verified
service-health task `ansibler_critical_healthy`. The beginning marker must
report actual change only when a previously serving process was stopped;
a skipped, unchanged or check-mode stop is not downtime. Use one ordered
single-localhost playbook and place the health marker only after the product's
actual health gate succeeds. Timings are observational, not proof beyond the
consumer's verified service-health contract.

The callback reports elapsed task time by declared phase (other tasks are
unclassified). The wrapper prints entire monotonic elapsed time including
controller selection and execution, actual exit status and a structured
`ANSIBLER_TOTAL` receipt. `critical_ms` measures from beginning the successful
changed stop task through the successful health task, not initial startup.
Multiple separately verified windows are summed and counted. A skipped stop
or first install reports `not_applicable`, `null`; unfinished, failed or
ambiguous observations report `unverified`, `null`. Check-mode observations
never assert actual downtime. Later failure outside a verified handoff is
reflected independently in the exit code. No task payload, argument, host
name or secret enters the timing summary.

The optional timing launcher can retain one already-open caller-owned regular lock descriptor through the controller process by setting `ANSIBLER_INHERITED_LOCK_FD` to its numeric file descriptor. It neither creates nor acquires a lock. With no descriptor set, nothing extra is inherited. The lock remains held for the controller lifetime even if the timing observer exits unexpectedly.
