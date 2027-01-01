# Consumer revision observation (#30)

A consumer's `deploy.sh` lives in the exact repository revision already
selected by the operator or upstream Remote deployment operation. The
generic controller observes the clean checkout's effective Git commit
once on admission. The operator does not pass the same SHA to the launcher
or to each hook. The local authoritative attempt receipt records the
resolved commit; all actions share that attempt, not a new authority or
duplicated deploy history.

The existing schema 1/2 `release.yml` field named `revision` is a logical
migration namespace (for example `initial`), not the Git object ID. Changing
a code commit does not require renaming migration directories, editing a
self-referential SHA in a committed file, or generating a launcher. Runtime
binding of evidence to the admission context remains necessary internally.

`ansibler.checkout.observe_checkout` is the read-only observation primitive.
It accepts a canonical trusted checkout root, rejects dirty ordinary
files or a moving HEAD, and returns one effective commit. No additional
user-provided revision argument, GitHub operation, fetch, checkout, writer
permission, or policy bypass is added. The caller must maintain custody
of the reviewed staged source, dependencies and ignored files until
activation; Git status alone does not establish authenticity or a fence.
Remote may separately verify the actual checkout matches a requested ref
before invoking the existing launcher. On subsequent lifecycle phases
the controller uses the same attempt and observed revision, not fresh
per-hook caller parameters.

This increment does not claim that the generic consumer executor exists.
The disposable launcher remains unchanged; the production lifecycle
implementation must integrate the primitive with stored attempt state,
verified backup, service fencing, receipt publication and recovery.
