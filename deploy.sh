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
mkdir -m 0700 "$work/home"
export HOME="$work/home"
cd "$work"
printf '[defaults]\n' > ansible.cfg
export ANSIBLE_CONFIG="$work/ansible.cfg" ANSIBLE_LOCAL_TEMP="$work/ansible-tmp" ANSIBLE_REMOTE_TEMP="$work/remote-tmp"
export ANSIBLE_COLLECTIONS_PATH="$work/collections" ANSIBLE_COLLECTIONS_SCAN_SYS_PATH=false
. "$root/bootstrap/controller.sh"
prepare_ansible_controller "$root" "$root/wheelhouse" "$work"
# Controller and installed product interpreter are independent: a stock
# controller can run with a different CPython ABI than this wheelhouse.
if ! target_python=$("$controller" -I -B "$root/bootstrap/controller_probe.py" --bootstrap "$root/wheelhouse"); then
    echo 'No qualified Python interpreter for the product wheelhouse.' >&2; exit 2
fi
# The committed playbook owns installation and validates the private target.
# Creating the default directory is the only local setup outside Ansible.
[ -d "$target" ] || mkdir -p -- "$target"
vars=$("$controller" -I -c 'import json,sys; print(json.dumps(dict(zip(("ansibler_target", "ansibler_wheel", "ansibler_wheelhouse", "ansibler_target_python"),sys.argv[1:],strict=True))))' "$target" "$wheel" "$root/wheelhouse" "$target_python")
if [ -n "$controller_entrypoint" ]; then
    "$controller" -I -B "$controller_entrypoint" -i localhost, "$root/ansible/install.yml" -e "$vars"
else
    "$controller" -I -B -m ansible.cli.playbook -i localhost, "$root/ansible/install.yml" -e "$vars"
fi
