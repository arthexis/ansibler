# Shared native deployment launcher helper, shipped as ordinary bundle source.
# shellcheck shell=sh
prepare_ansible_controller() {
    bundle_root=$1
    wheelhouse=$2
    controller_workspace=$3
    lock="$wheelhouse/requirements-runtime.txt"
    # The detector uses only the standard library; the explicit Jammy profile also supports Python 3.10.
    # A private supported interpreter need not be in PATH.
    detector=${ANSIBLER_CONTROLLER_PYTHON:-}
    if [ -z "$detector" ] || [ ! -x "$detector" ]; then
        detector=$(command -v python3 || command -v python3.12 || command -v python3.13 || :)
    fi
    case "$detector" in
        /*) ;;
        *) printf '%s\n' 'No Python interpreter available to select the Ansible controller.' >&2; return 1 ;;
    esac
    if controller=$("$detector" -I -B "$bundle_root/bootstrap/controller_probe.py" "$lock"); then
        controller_source=installed
        printf '%s\n' 'Ansible controller: compatible installed environment' >&2
    else
        probe_status=$?
        detail=${controller:-'controller probe failed. Consult the bundle controller lock.'}
        if [ "$probe_status" -eq 2 ]; then
            printf '%s\n' "$detail" >&2
            return 1
        fi
        if [ ! -f "$lock" ]; then
            printf 'No compatible installed Ansible controller and no offline wheel bundle. %s\n' "$detail" >&2
            return 1
        fi
        if ! bootstrap_python=$("$detector" -I -B "$bundle_root/bootstrap/controller_probe.py" --bootstrap "$wheelhouse"); then
            printf 'No qualified Python interpreter for the offline controller. %s\n' "$detail" >&2
            printf '%s\n' 'Provide a supported interpreter with venv via ANSIBLER_CONTROLLER_PYTHON; no host packages were changed.' >&2
            return 1
        fi
        controller_source=bundled
        printf '%s\n' 'Ansible controller: isolated offline environment' >&2
        warning="No compatible local Ansible controller; using bundled wheels temporarily. $detail Install a compatible local Ansible to avoid repeated controller setup."
        printf 'WARNING: %s\n' "$warning" >&2
        if command -v logger >/dev/null 2>&1; then
            logger -p user.warning -t ansibler -- "$warning" >/dev/null 2>&1 || :
        fi
        "$bootstrap_python" -I -m venv "$controller_workspace/controller"
        controller="$controller_workspace/controller/bin/python"
        PIP_CONFIG_FILE=/dev/null "$controller" -I -m pip install --disable-pip-version-check \
            --isolated --no-index --only-binary=:all: --require-hashes \
            --find-links "$wheelhouse" -r "$lock"
    fi
    controller_version=$("$controller" -I -B -c 'import ansible; print(ansible.__version__)')
    controller_entrypoint=
    # Ansible 2.12 ships a distro CLI script, not a runnable playbook module.
    # Only the explicitly qualified native Jammy pair can reach this branch.
    case "$controller_source:$controller_version" in
        installed:2.12.*)
            if ! "$controller" -I -B -c '
import os, stat, sys
path = "/usr/bin/ansible-playbook"
try:
    info = os.stat(path)
except OSError:
    raise SystemExit(1) from None
if (not stat.S_ISREG(info.st_mode) or info.st_uid != 0
        or info.st_mode & 0o022 or not os.access(path, os.X_OK)
        or os.path.realpath(path) not in (path, "/usr/bin/ansible")
        or os.path.realpath(sys.executable) != "/usr/bin/python3.10"):
    raise SystemExit(1)
'; then
                printf '%s\n' 'Native Jammy playbook entrypoint unavailable or unverified.' >&2
                return 1
            fi
            controller_entrypoint=/usr/bin/ansible-playbook
            ;;
    esac
}
