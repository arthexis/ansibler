# Ansibler

Ansibler generates consumer and installer scaffolds with `init` and checks
local Ansible YAML with `check`. The canonical runtime lock targets CPython 3.12/3.13 on Linux x86-64 and ARM64.
The controller must match the exact locked Ansible core and active dependencies.
Python 3.11 can discover a compatible controller but cannot run it.
The maintained controller lineage and wheel hashes are updated together.
Static checking requires no managed node or node upgrade.

## Build the deployment bundle from a checkout

Use a trusted checkout, an unprivileged account and Python 3.12 with venv
support. Preparing the bundle needs package index access; installation does
not. The bundle contains `deploy.sh`, the committed `ansible/install.yml`,
exactly one built wheel in `dist/`, and the hash-locked `wheelhouse/`.
Pull request CI packages the tested bundle as the `ansibler-deploy-linux-x86_64`
artifact; it is not a deployment or a published release.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-ci.txt
python -m build --no-isolation
python -m pip download --require-hashes --only-binary=:all: -r requirements-runtime.txt -d wheelhouse
cp requirements-runtime.txt wheelhouse/
deactivate
```

## Install from the prepared bundle

A qualified Python 3.12 or 3.13 with venv support and matching native wheels
is required on the target. See [controller profiles](docs/bootstrap.md). No installed
Ansibler or Ansible CLI, Git checkout, GitHub or Watchtower is required.
The launcher reuses a compatible installed controller or prepares a temporary
controller using the local wheels, then calls the committed playbook on localhost, without privilege escalation.

```sh
target="$(mktemp -d)"
./deploy.sh "$target"
cli="$target/venv/bin/ansibler"
"$cli" --version
"$cli" init . --check
"$cli" check ansible/ --json
```

Without a target argument, `./deploy.sh` uses `$HOME/.local/share/ansibler`.
Use a fresh, trusted, mode 0700 directory outside the checkout for every
distinct build. The playbook accepts a repeat install of the same wheel.
Do not reuse a directory from another user or an untrusted build.

## Check a project

Run `ansibler check [project] -j` for deterministic JSON. Omit `-j` for
text. Check reads local files, reports static import errors and validates
literal arguments for 28 explicitly named builtin modules using installed
ansible-doc metadata. Short names, dynamic references and templated
arguments remain explicitly unverified.
See [scope, limits and exit codes](docs/check.md).

## Start a consumer project

```sh
ansibler init . --template consumer-v1 --provider example --plan
ansibler init . --template consumer-v1 --provider example --write
ansibler check . --json
```

The [consumer template](docs/consumer.md) creates a release declaration,
three hook directories, migration instructions and a shared executable
deploy.sh. See [disposable lifecycle rehearsals](docs/lab.md) for plan, apply and status. Host deployments remain unavailable.

## Generate the installer into an existing project root

```sh
project="$(mktemp -d)"
"$cli" init "$project"
"$cli" init --target "$project" --write
"$cli" init "$project" --check -j -t
```

The default is a preview. `--plan`, `--dry-run` and `-M/--no-mutate` also
preview. Only `--write` creates missing files. `--check` reports drift
without writing. These modes are mutually exclusive. The directory
defaults to the current working directory. Use a path without symlinks
or `..` components. Use `-j/--json` for structured output and `-t/--timed`
for elapsed time on stderr.

| Exit | Meaning |
| --- | --- |
| 0 | Successful plan, creation or matching check |
| 1 | Conflicting output, or a missing file in check mode |
| 2 | Invalid arguments, inaccessible target or I/O failure |

The v1 check compares the two managed files byte for byte. It reports
paths and statuses without printing local file contents. An existing
conflict blocks creation of both files. Unrelated files are preserved.
Writes use exclusive creation, with no multi-file transaction. Use a
single writer. An interruption can leave a partial scaffold. Inspect
drift and move any conflicting file aside manually before retrying.

[Bootstrap boundary and contributor checks](docs/bootstrap.md)

A single [release declaration](docs/release.md) enables static deployment checks.

## Revision evidence

The [A2b1 controller gate](docs/evidence.md) verifies signed admission and
independent revision observations. The bundled Ansible role exercises the
installed CLI offline. Host orchestration remains unavailable.
