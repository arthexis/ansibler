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

The PR-only r9b job builds gway-remote from the exact source commit above
using Cargo.lock. A disposable network-disabled container installs this
collection offline. An unprivileged owner runs ansible-playbook with a fresh
ledger. Only the fixture builder owns the two identical inert artifacts and
retargets current between runs. Tests compare ledger bytes, inode and mtime,
exercise writer contention, stale generations, validation, update and withdrawal.
An installed-adapter fault injection drops the response after a real commit.
A pending adapter refuses reuse. Across process boundaries the caller must
persist uncertainty, consult status and explicitly authorize any further call.
There is no automatic replay or durable cross-process guard in this module.

Generation and manifest travel through Ansible as raw inputs to prevent
automatic int/dict conversion. Only a JSON integer and a native mapping
are accepted. Boolean generations, strings and floats are refused. The public
check prediction cannot detect a same-byte alias retarget. Apply requires
the private R9b recheck even on an apparent no-op.

Synthetic tests complement the real CLI with malformed output and unavailable
evidence. A5 still needs owner-side integration, restart and explicit rollback
registration before consumer adoption.
