# Local consumer execution contract (#30)

The direct `./deploy.sh` entrypoint operates on the source already
present locally. There is no Git dependency, branch selection, clean
checkout requirement, commit argument, GitHub access, or Watchtower
contact. Local edits and source archives without `.git` are valid inputs.

Do not add an independent source inventory, digest gate, or redundant
preflight for the presence of files needed by an Ansible task. Ansible
itself reads the declared playbook and reports the failing task if a
needed file is missing or corrupt. A malformed declaration or playbook
cannot be executed; ordinary parsing and execution report the error.
Keep the existing development-time static CI; it is not an additional
local installation authorization or a requirement to obtain the source.

The controller owns the real attempt and must preserve the state needed
for safe lifecycle execution: actual OS permissions, service/writer
fencing, a verified backup where needed, publication and health evidence,
and recovery/reconciliation after a failure. These are runtime obligations,
not a second source validation or permission scheme. A failed task must
not be reported as a successful deployment. Do not automatically replay
an uncertain mutation.

The installation receipt records what was actually installed, where, and
the local execution user/UID, plus the observed outcome. Git metadata,
if independently available, is informational and never a prerequisite;
local changes must not be represented as an unchanged commit. The existing
schema 1/2 declaration's `revision` is a logical migration namespace,
not a Git object ID. Do not repeat an explicit commit at each hook.

If a distinct Remote operation obtains source from GitHub, the retrieval
operation owns the selected revision and its provenance. After retrieval,
the same local entrypoint operates on available source without needing to
contact Remote services.

This design change does not turn the current exact-template disposable
launcher into a general consumer executor. The next implementation must
connect its normal Ansible execution and outcome recording to the shared
runtime contracts, rather than add bespoke source inspection or another
deployment path.
