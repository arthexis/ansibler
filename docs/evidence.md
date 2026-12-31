# A2b1 · controller revision gate

This increment provides a standalone read-only verifier and the
`ansibler.lifecycle.revision_gate` role. It has no host backend. The
[disposable rehearsal](lab.md) still certifies only its own worker teardown.
No successful gate authorizes a host mutation. In particular, the gate
cannot install or activate a package, migrate a store or recover an attempt.

## Installed interface

Build the collection with `ansible-galaxy collection build collection` and
install the resulting tarball with `ansible-galaxy collection install --offline
./ansibler-lifecycle-0.2.0.tar.gz` in an isolated controller. Pin both the
collection and the CLI from trusted builds. See [role inputs](../collection/README.md).
The native command task passes an argument vector and JSON stdin, suppresses
the evidence in task logs, and runs this read-only check even under --check.
The role fails the play on denial. Keep the play, variables, CLI path and
controller environment under operator control. Never template untrusted
repository content or raw external messages into a play. For raw bytes use
the CLI directly.

```sh
ansibler evidence plan --attempt "$attempt" --manifest "$manifest" \
  --requested "$target" --challenge "$nonce" \
  --authority-key "$admission_pin" --observer-key "$observer_pin" < bundle.json
```

The gate argument can be plan, apply or status. These select evidence to
evaluate. No command here runs the backend. Exit 0 means admitted for plan
or verified for apply/status. Exit 1 rejects evidence. Exit 2 indicates
invalid CLI usage. Require a positive JSON verdict as well as exit 0.
Retain the bounded verdict in private controller receipts. Never expose
exact revision identifiers as consumer paths. Consumers use stable links.

## One controller policy and independent measurement

The operator owns one controller policy outside consumer repositories.
It supplies the canonical CLI path, expected launcher SHA-256 and version,
and the public pins used by the signed transport adapter. Never take them
from candidate content. The role disables inherited become, rejects
escalation variables and checks the effective UID before measuring the
executable. It checks owner, mode, digest and version, disables argument
expansion and requires the expected gate, attempt, requested and admitted
target, phase, state and effective revisions. This assumes a stable,
protected controller installation. A launcher checksum cannot authenticate
the interpreter or imported libraries or prevent concurrent replacement.
Provision and protect the whole environment separately.

The observer measures actual state independently of the backend. It has
no authority to choose a target. The two public pins separate signing
purposes when transporting evidence across a trust boundary. They can
serve multiple projects under the same controller policy. No per-project
PKI is required. This release accepts signed transport only. An A2b2
local reader inside the trusted controller can pass independently
measured typed observations and authenticated admission to the same
decision logic. Keep that internal interface separate from parsing external
input. Never fall back to unsigned input after verification fails.

## Version 1 wire contract

The trusted controller supplies the expected attempt (32 lowercase hex),
challenge, manifest digest, requested revision digest and two distinct raw
Ed25519 public key pins (each 64 lowercase hex). Use SHA-256 of immutable
bytes for digests. The manifest must bind provider, target, release and
policy. This step authenticates its digest reference only. The controller
must independently measure the package, allocate a unique attempt, and
issue a fresh unpredictable single-use challenge per observation. Pins
must come from operator trust storage outside the candidate package.
A verifier cannot establish observer independence or prevent replay if
the caller reuses the entire context. It stores no keys or replay history.

The UTF-8 object (maximum 16384 bytes) has exactly two fields, admission
and readback. Both envelopes contain only payload and signature. Sign
the ASCII bytes of `ansibler-v1/`, the envelope field name, one NUL byte
and Python `json.dumps(payload, sort_keys=True, separators=(",", ":"))`
encoded as UTF-8. Signatures are 128 lowercase hex characters. Duplicate
keys and extra fields are rejected. Each payload includes attempt and
manifest, matching the invocation.

* The authority additionally signs admitted (target digest).
* An independent observer additionally signs challenge, gate, phase,
  installed and active digests, healthy (boolean) and backend_exit
  (integer 0–255 throughout apply/status, null for plan). Health must cover the
  full set declared in the measured manifest. Do not derive readback
  from backend stdout, intended configuration or the requested digest.

Plan requires admission phase, matching requested and admitted targets
and a healthy, consistent installed/active baseline. Missing baseline
evidence fails closed. First installation needs a future explicit contract.
Malformed health or exit values yield unknown even in intermediate phases. A healthy previous
release is valid here. Apply and status classify admission, staging and
activation as incomplete with valid revision observations. Only verification
with exit 0, matching installed and active targets and positive health passes.
Absent or unauthenticated observations remain unknown. A signed mismatch,
backend failure or unhealthy service blocks completion. The status gate
uses its own challenge and cannot reuse an apply observation.

## Acceptance and remaining boundaries

`python -m unittest discover -s tests/unit -p test_evidence.py -v` uses
ephemeral keys and the installed wheel. It builds and installs the role
offline and exercises localhost. A synthetic backend rewrites A and returns
0 after B was admitted. The test observer reads installed and current
separately and signs A. Both final gates reject it even with good health.
Other cases cover absent evidence, health failure, phase, stale challenge,
wrong attempt, manifest drift, forged signature and malformed input.

Before enabling a host backend, require these additional increments.

1. **A2b2, disposable systemd VM.** Measure the accredited package and
   derive units, timers, writers and effective sandbox resources from that
   manifest alone. Reject extra fragments or drift before admission.
   Bind the exclusive durable fence to attempt, target and stores. Start
   dependent services and timer writers with recorded heartbeat counters.
   Inhibit timers, drain and stop in reverse dependency order. Independently
   check inactive units, empty cgroups and stationary counters before any
   mutation. Inject stop timeout, kill the controller, reboot and attempt
   A → B → A. Admission must remain closed. Exercise ordered restart and
   failed health. Bind fresh independent observations to persistent receipts,
   with bounded diagnostics and no raw output. Verify after reboot. The
   existing pipe worker tests do not establish any of these host properties.
2. **A3 and A4.** Refuse required migrations or activation before mutation
   until supported. Repeat the stale-backend regression through real alias
   activation in a disposable VM. Check absent readback and health failure,
   preserve evidence and prevent false completion. Recovery remains separate.

No live provider, production credentials or control plane are required.

See the [disposable systemd experiment](systemd-lab.md) for the first A2b2 slice and its limits.
