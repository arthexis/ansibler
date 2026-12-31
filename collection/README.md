# ansibler.lifecycle

Use revision_gate only in trusted controller plays with local connection,
no privilege escalation and an absolute pinned Ansibler 0.7.0 executable.
Supply ansibler_cli, ansibler_gate, ansibler_attempt, ansibler_challenge,
ansibler_manifest, ansibler_requested, ansibler_authority_key,
ansibler_observer_key and ansibler_bundle (JSON string).
Only the verifier parses the signed bundle. Protect controller variables,
environment and logging. The role checks evidence even in check mode.
It performs no service operations. See docs/evidence.md in the repository.
