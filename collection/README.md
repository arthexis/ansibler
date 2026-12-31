# ansibler.lifecycle

Use revision_gate in trusted local controller plays. The block overrides
inherited privilege escalation, rejects escalation variables and checks
the effective UID before invoking the verifier. Run without root privileges.

Supply one operator-managed ansibler_controller mapping outside consumer
repositories. Its fields are cli (absolute canonical executable), sha256
(lowercase launcher digest from trusted installation), version (0.7.0),
authority_key and observer_key (public pins for transported evidence).
Protect the complete installation including its interpreter and libraries.
Never compute the expected digest from a candidate during verification.

Supply ansibler_gate, ansibler_attempt, ansibler_challenge, ansibler_manifest,
ansibler_requested and ansibler_bundle (JSON string) from a trusted play.
Protect the variables, environment and logging. The role checks signed
evidence even in check mode and performs no service operations.
See docs/evidence.md in the repository for the trust boundary.
