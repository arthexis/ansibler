# ansibler.lifecycle

Use revision_gate in trusted local controller plays. The block overrides
inherited privilege escalation, rejects escalation variables and checks
the effective UID before invoking the verifier. Run without root privileges.

Supply one operator-managed ansibler_controller mapping outside consumer
repositories. Its fields are cli (absolute canonical executable), sha256
(lowercase launcher digest from trusted installation), version (0.8.0),
authority_key and observer_key (public pins for transported evidence).
Protect the complete installation including its interpreter and libraries.
Never compute the expected digest from a candidate during verification.

Supply ansibler_gate, ansibler_attempt, ansibler_challenge, ansibler_manifest,
ansibler_requested and ansibler_bundle (JSON string) from a trusted play.
Protect the variables, environment and logging. The role checks signed
evidence even in check mode and performs no service operations.
See docs/evidence.md in the repository for the trust boundary.

## Internal rehearsal API (0.8.0)

The controller-side Python module plugins/module_utils/lifecycle.py uses
the installed Ansibler 0.8.0 trusted reader. It is not a remote Ansible
module or a deploy entry point. Only the disposable QEMU test supplies a
systemd adapter. See docs/systemd-lab.md for the complete operating envelope.

The internal scheduler adapter covers three missed persistent calendar
windows in the disposable guest. It requires a retained snapshot and fresh
controller authorization. See docs/systemd-lab.md for acceptance and limits.

## SQLite preparation (0.8.0)

The ansibler.lifecycle.sqlite_migrate module supports plan, backup and additive migration for
one private cooperative laboratory store. See docs/sqlite.md in the
repository for the writer protocol, admission and refusal cases. Keep
the fence closed after backup. Only sqlite-v2 allows restricted CREATE TABLE steps. See docs/recovery.md for fenced clone recovery and restricted pre-activation restore.

The 0.8.0 controller helper sqlite_cut binds a systemd observation to the
offline SQLite rehearsal. Only the isolated QEMU guest supplies an adapter.
It grants at most a read-only probe and never reopens writer admission.
