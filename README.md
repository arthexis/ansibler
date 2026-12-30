# Ansibler

Ansibler starts with a single operation, `init`. It plans, checks or creates
a versioned Ansible installation scaffold for the CLI itself. A0 supports
Linux, Python 3.12 and ansible-core 2.19.5. The installed CLI uses only
the Python standard library. Deployment declarations and lifecycle
automation are outside this release.

## Bootstrap from a clean checkout

Use a trusted checkout, an unprivileged account, Python with venv support
and a private temporary directory. The dependency installation needs
package index access. The playbook takes one local wheel and runs on
localhost without privilege escalation.

```sh
python3.12 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements-ci.txt
python -m build --no-isolation
target="$(mktemp -d)"
wheel="$(realpath dist/ansibler-0.1.0-py3-none-any.whl)"
ansible-playbook -i localhost, ansible/install.yml \
  -e "ansibler_target=$target" -e "ansibler_wheel=$wheel"
cli="$target/venv/bin/ansibler"
"$cli" --version
"$cli" init . --check
```

Use a fresh, trusted, mode 0700 directory outside the checkout for every
distinct build. The playbook accepts a repeat install of the same wheel.
Do not reuse a directory from another user or an untrusted build.

## Generate into an existing project root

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
