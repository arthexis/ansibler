#!/usr/bin/env bash
# Each CI shard begins from the one prepared wheel set for its exact checkout.
set -euo pipefail
test "$(cat BUILD.REVISION)" = "$(git rev-parse HEAD)"
sha256sum --strict -c BUILD.SHA256
cmp requirements-runtime.txt wheelhouse/requirements-runtime.txt
python -m venv .venv
.venv/bin/python -m pip install --isolated --no-index --only-binary=:all: \
    --find-links ci-wheelhouse -r requirements-ci.txt -r requirements-django-test.txt
.venv/bin/python -m pip install --isolated --no-index --no-deps dist/*.whl
if test -n "${GITHUB_PATH:-}"; then
    echo "$PWD/.venv/bin" >> "$GITHUB_PATH"
fi
