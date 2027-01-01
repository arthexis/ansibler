#!/bin/sh
# Install Ansibler itself from the prepared local deployment bundle.
set -eu
umask 077
unset CDPATH
[ "$#" -le 1 ] || { echo 'Usage: ./deploy.sh [absolute-private-target]' >&2; exit 2; }
root=$(cd -P "$(dirname -- "$0")" && pwd -P)
target=${1:-${HOME:?}/.local/share/ansibler}
case "$target" in
    /*) ;;
    *) echo 'Installation target must be absolute' >&2; exit 2 ;;
esac
# No Git metadata, network fetch, or previously installed Ansibler is needed.
# The release bundle is built before installation and contains exactly one wheel.
set -- "$root"/dist/ansibler-*.whl
[ "$#" -eq 1 ] && [ -f "$1" ] || {
    echo 'Expected one built Ansibler wheel in dist/' >&2; exit 2;
}
wheel=$1
work=$(mktemp -d)
trap 'rm -rf -- "$work"' EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
python3.12 -I -m venv "$work/controller"
python="$work/controller/bin/python"
PIP_CONFIG_FILE=/dev/null "$python" -I -m pip install --disable-pip-version-check \
    --isolated --no-index --only-binary=:all: --require-hashes \
    --find-links "$root/wheelhouse" -r "$root/wheelhouse/requirements-runtime.txt"
# The committed playbook owns installation and validates the private target.
# Creating the default directory is the only local setup outside Ansible.
[ -d "$target" ] || mkdir -p -- "$target"
vars=$("$python" -I -c 'import json,sys; print(json.dumps(dict(zip(("ansibler_target", "ansibler_wheel", "ansibler_wheelhouse"),sys.argv[1:],strict=True))))' "$target" "$wheel" "$root/wheelhouse")
cd "$work"
printf '[defaults]\n' > ansible.cfg
ANSIBLE_CONFIG="$work/ansible.cfg" ANSIBLE_LOCAL_TEMP="$work/ansible-tmp" \
    ANSIBLE_REMOTE_TEMP="$work/remote-tmp" \
    "$work/controller/bin/ansible-playbook" -i localhost, "$root/ansible/install.yml" -e "$vars"
