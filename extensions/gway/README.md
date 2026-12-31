# ansibler.gway.provider_register

A6 extension for #20 and #1. Reviewed against arthexis/gway-remote-rust
#67, #71, #72 and R9b at 764bdce22356e205ed29c8fca319f5490d18ab01.
Linux only. No dependency from the core scanner or lifecycle collection.
The scanner still treats the extension as unverified.

Run as the unprivileged installation owner under a trusted, stationary
publication fence after switching a verified stable entrypoint. Owner policy
must pin the CLI and digest independently of provider data and control its
ancestors, loader, ledger and provider path throughout. Allow only trusted
playbooks. No initialization, discovery, upgrade, raw database access or
provider execution. Use no_log on the task. For example:

```yaml
- name: Register one installed provider
  ansibler.gway.provider_register:
    binary: /opt/gway/bin/gway-remote
    binary_sha256: "{{ owner_cli_digest }}"
    ledger: /var/lib/example/ledger.sqlite
    source_id: example
    generation: 0
    state: present
    manifest:
      schema_version: 1
      source_id: example
      transport:
        type: stdio
        executable: /opt/example/current/run.py
        executable_sha256: "{{ owner_artifact_digest }}"
        argv: [/opt/example/current/run.py]
      tools: []
  no_log: true
```

Pass an already reviewed mapping. Duplicate YAML keys must be rejected
upstream before Ansible constructs it. The pinned CLI owns canonical JSON,
schema validation, artifact custody and transactional checks. Check mode
uses validate on stdin for present and status for both states, each with
-M. It predicts changes from public evidence only. Private alias evidence,
writer lease and capacity are rechecked by the real mutation. Always send
the explicitly authorized generation. Exact retries are decided by R9b.
Update using a new declaration and current generation. To withdraw, specify
absent and omit manifest. Re-registration requires the tombstone generation.

Mutations have no dry-run flag. Require a matching receipt and status reread.
Unknown means potentially changed. Keep the route closed and reconcile
locally before retry. Never infer success from exit zero. No automatic retry.
The adapter limits stdin to 512 KiB and stdout to 8 KiB per call, drops
stderr and bounds the exchange time. Treat paths and logs as private.

Tests install the collection offline and exercise ansible-playbook with
a synthetic pinned executable and JSON state. Its fixture digest is synthetic.
A5 must independently exercise the pinned real binary and owner-side fence,
alias retarget, ledger contention, restart and explicit rollback registration
before any consumer adoption.
