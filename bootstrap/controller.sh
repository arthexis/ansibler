# Shared native deployment launcher helper, shipped as ordinary bundle source.
# shellcheck shell=sh
prepare_ansible_controller() {
    bundle_root=$1
    wheelhouse=$2
    controller_workspace=$3
    lock="$wheelhouse/requirements-runtime.txt"
    if controller=$(python3.12 -I -B "$bundle_root/bootstrap/controller_probe.py" "$lock"); then
        printf '%s\n' 'Ansible controller: compatible installed environment' >&2
    else
        printf '%s\n' 'Ansible controller: isolated offline environment' >&2
        python3.12 -I -m venv "$controller_workspace/controller"
        controller="$controller_workspace/controller/bin/python"
        PIP_CONFIG_FILE=/dev/null "$controller" -I -m pip install --disable-pip-version-check \
            --isolated --no-index --only-binary=:all: --require-hashes \
            --find-links "$wheelhouse" -r "$lock"
    fi
}
