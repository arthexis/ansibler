# A2b4b · local readback and the disposable systemd experiment

The wheel exposes an internal Python interface in ansibler.local. A trusted
controller supplies the requested and admitted digest and a reader under
its control. The callback measures installed and active revision plus health
separately from the operation result. Both this interface and authenticated
transport enter the same revision decision. Missing baseline or readback
fails closed. The signed CLI still verifies both envelopes. There is no
unsigned input flag or fallback. Keep the local callback and admission
inside the controller trust boundary. Do not load a reader from a provider.

## Collection controller contract

The internal module_utils.lifecycle API takes an immutable Topology with
service dependencies, timer targets and writers for one logical store.
Names omit unit suffixes. Reject unknown references, duplicate declarations,
cycles and more than 32 units. The only systemd adapter lives in tests/vm.
The trusted controller owns the topology, admission, adapter and a stable
private state directory per experiment. Provider callbacks are forbidden.

* preview computes the order and reads policy, store identity, health and
  both revisions without making changes. It only returns a plan for an
  already healthy, installed, active and admitted requested revision.
  No baseline means no permission for a first installation.
* rehearse repeats the preview, requires exact agreement and exclusively
  creates a permanent fence. The synced admission binds a 128-bit attempt
  ID, digest of the complete plan including store identity, and revision.
  A pre-existing fence always blocks adoption. Keep parent directories
  protected and do not replace state while the controller is running.
* The controller stops timers first, stops services in reverse dependency
  order and checks inactivity and empty cgroups. It compares writer counters
  across 1.5 seconds and rechecks policy, store and guard before the
  restart context. That adapter must start in the supplied dependency order,
  yield the operation exit code, tear down the experiment on exit and never
  suppress errors. Independent readback decides the outcome. The operation
  has no migration, arbitrary hook or release switch parameter.
* The private receipt has a fixed sequence of bounded events with no command
  output. On success the controller syncs stop_observed after teardown and
  then creates complete. Treat partial receipts, missing acknowledgement,
  I/O failure or any result other than verified as unsuccessful. A crash
  can lose the final acknowledgement. The directory remains occupied even
  on success. This is not a live status or recovery protocol.

## Test isolation

Only the disposable-systemd CI job builds the fixture. Its Ubuntu job
container installs guest tools and packages, builds a private ext4 image
without mounting it, and boots the image with QEMU software emulation.
The guest has no network adapter, shared folder, host service socket or
KVM dependency. The image contains the Python reader sources and a fixed
test driver. The guest checks QEMU DMI and a kernel marker before operating.
Do not run guest.py on the controller. The separate bootstrap job tests
the installed wheel, offline collection and launcher.

The trusted test driver generates the fixture units and their conditions
from one topology. It checks fragment bytes, owner and permissions,
systemd load state, actual fragment path, absence of drop-ins and no pending
daemon reload. A base service starts before the timer which triggers
a second service. Both write independent heartbeat files. Plan requires
moving counters and matching revision observations. The revision is the
digest of a synthetic payload read independently on disk and by workers
at process start, with the reported PID checked against systemd MainPID.
This tests a controlled fixture. It does not authenticate arbitrary binaries.

The controller creates an exclusive per-case fence before stopping the
timer and then the writers in reverse dependency order. It requires
inactive units, unpopulated or removed cgroups and stationary counters.
Post-cut probes use a guest-only volatile start permit. The stale case
rebuilds payload A instead of the admitted B and returns zero. Workers
start successfully on A and verification must report revision_mismatch.
Removing a worker observation must yield unknown. The unhealthy case stops a writer and must fail
verification even with backend exit zero. The deadline case gives a slow ExecStop a one-second deadline. It requires
systemd to report timeout and failed, retains that receipt across reboot
and runs only fixture cleanup. The interruption case kills the
controller child after quiescence. The parent syncs the disk and requests
a guest reboot. The next boot checks the prior receipt and changed boot ID,
refuses attempts B and A on the occupied fence, explicitly tries to start
the guarded units and rechecks quiescence. A serial PASS and clean QEMU exit
are both required. This is an orderly reboot following SIGKILL, not a
power-loss or storage-failure test.

## Remaining boundary

The fixture has no user-selected units. Its root-owned test image, synthetic
store identity and single-use directories are the authority for this test
only. There is no host backend in deploy.sh. The permit experiment covers denial of new starts, not termination of already running workers. Real authenticated package and
effective policy measurement, crash-safe restart authorization, service
drain protocols, independent process identity, operational diagnostic
retention and host receipts still need separate review. A failed test
discards the guest. No repair or adoption is attempted. First installation,
database migrations, activation and recovery remain unsupported.

## A2b4b · multiple missed calendar windows

Collection 0.4.0 adds an internal scheduler adapter. The trusted controller
owns the policy, reader, authorizations and private state tree. The only
systemd implementation is the isolated test guest. Neither signed evidence
transport nor the installed deploy launcher gains a new input mode.

A Calendar declares up to 16 logical timer names, up to 16 ordered UTC windows,
one admitted digest and mandatory single catch-up. The same specification
generates the guest fragments and expected bytes. The guest checks owner,
mode, fragment location, load status, pending reload, drop-ins and the
baseline daemon fragment. The fixture schedules one additional far-future
occurrence to keep the timer waiting after the missed event. It does not
wait for or certify that future occurrence.

* Before the window, pause requires an exact healthy baseline and idle
  jobs. It records a digest over policy, cut attempt, store identity,
  scheduler states and counters, then stops only previously active timers.
  The controller retains the snapshot in memory. A lost snapshot blocks
  continuation. The synced paused receipt precedes publication of ready.
* After the last window, resume requires a fresh authorization for that snapshot
  and revision. An exclusive lock serializes checks. The controller consumes
  each authorization once, with at most four checks. Missing, stale or
  unhealthy daemon evidence leaves timers stopped. A verified retry uses
  another attempt. Before starting anything, sync the restoring marker and
  authorization. Once restoration starts, automatic replay is forbidden,
  including after an ambiguous error.
* The guest starts only the previously active timer. A real Persistent=true
  OnCalendar timer triggers a Type=oneshot service. Daemon health uses
  advancing counters and independent PID and revision observations.
  Scheduler state uses ActiveState. A successful oneshot must return to
  idle with an empty cgroup, a successful result, zero exit status and one
  durable write identifying the approved attempt. An initially inactive
  timer stays inactive with zero writes. The controller samples counters
  again after checking the daemon. The synced observed receipt precedes
  the complete acknowledgement. Missing acknowledgement never proves
  completion. Diagnostics are bounded categories, not raw command output.

The guest holds an already dispatched oneshot until pause rejects it without
creating a fence. The job then drains cooperatively. With scheduling paused,
the guest moves its realtime clock forward and backward by 120 seconds
and checks that neither probe consumes authorization. Seven seconds after
the final window, a separate four-second backward step leaves realtime
past that window with measured offset drift below minus two seconds.
The guest asserts both conditions before resume, then checks refusal,
unchanged receipt, unused authorization, stopped timers and zero writes.
It restores the clock and rechecks the same snapshot before reusing the
authorization for the stale revision probe. Restoration requires
the sampled realtime minus monotonic offset to stay within two seconds of
the snapshot. This cannot detect a transient jump between samples.

The guest checks zero job writes after three missed windows and stale
verification, then exactly one after fresh approval and again after reboot.
The fixture stops the timer after observing restoration. This experiment
does not demonstrate arbitrary recurring schedules, hostile clock sources,
continuous scheduler availability or power-loss recovery.

## Process-bound guest permission

The controller rechecks the ordered lifecycle receipt before restart.
The guest requires the matching final authorization event, creates an
exclusive issued directory for that attempt and syncs the fence directory
before exposing a permit. The interrupted case checks this marker after
reboot. A consumed attempt cannot be reused if publication fails.

Both fixtures derive the same unit condition. A volatile permit points
through the controller's open directory descriptor in procfs to a random
per-lease token. The controller child is killed with the permit live before
starting workers. After the parent reaps it, the dangling link must not
allow a new systemd start. Reboot removes the volatile link. The persistent
fence and attempt receipt remain. This assumes the trusted, isolated guest
and protected runtime directories. It does not revoke an already dispatched
job, recover a killed controller, or authorize production restarts.

## Effective policy subset

UnitPolicy derives both the query and expected values from the same
trusted generated fragment used for installation. Alongside file checks,
compare systemd's loaded identity and path, load and reload state, absence
of drop-ins, service type, executable and argument vector, ReadWritePaths,
timer target and persistence. Missing, duplicate or divergent results
block admission. Only the simple generated syntax is supported. Calendar
expressions and unit conditions are checked as file bytes and exercised
in the guest. Their complete effective semantics are not decoded.
The fixture supplies the trusted package. Authenticating arbitrary
packages and enforcing a complete systemd sandbox remain future work.

## A3b3 · SQLite under systemd in collection 0.8.0

The disposable guest is the only systemd adapter. The controller owns a
persistent outer fence. A separate unprivileged process runs the same
Preparation entry point as sqlite_migrate, including its private inner cut.
No Ansible transport is installed in the guest. CI independently installs
the offline collection and runs the playbooks through Ansible.

1. Generate units and the manifest writer list from one topology. A real
   timer launches a worker that holds the shared directory lock and commits
   a row. Its peer timer stays inactive. Compare MainPID and the revision
   observed by the process with the installed synthetic artifact.
2. Seal the attempt, plan including store device, inode and manifest pin,
   and observed running units before stopping timers and service in reverse
   order. Check loaded policy, inactive states, cgroups and stationary
   writer count. Attempt a systemd start under the fence and verify that
   it failed to dispatch before taking the SQLite reservation.
3. Keep both cuts. On success, refuse a stale receipt first. A fresh
   controller authorization for a read-only probe additionally requires
   the live successful operation result and independent readback of the
   exact receipt, database, revision, history, schema, backup, integrity,
   foreign keys and versions. Consume authorization before creating the
   process-bound permit. Start only the previous set. The worker sees
   the SQLite cut, opens read-only and checks the original row. Verify
   unchanged database bytes and stop the probe. Never release admission.
4. In separate experiments kill the migration child before commit and
   force a one-page cache in the kill case, require a hot journal header
   and dirty database pages, and preserve the journal in raw custody while verifying a recovered clone
   against the known baseline. Inject EIO with an already visible migration
   acknowledgement after commit. Neither outcome permits a probe. Preserve
   both cuts and evidence without retrying DDL. Explicitly attempt starts
   again after reboot and check inactivity and unchanged database bytes.

The controller and its observation callbacks are trusted. The new helper
has no provider callback loader, production adapter or automatic restart.
The guest does not exercise power loss, a live writer release, or replacing
a production database. Additional offline cases are described in [recovery](recovery.md). A failed
or uncertain result always requires independent offline reconciliation.


### Unit selection and recovery boundaries

The process-bound lease points to a private directory. Each systemd unit
requires its own marker via the %n specifier. For the SQLite probe the
controller checks the exact selected tuple against the durable admission
and creates markers only for those units. With the authorized service and
timer still running, the guest explicitly starts the initially inactive
timer and requires ConditionResult=no, an inactive unit and empty cgroup.
Calendar leases grant the selected timers and their paired oneshots only.

Two more guest cases use the same timer-driven writer and retained fence.

* WAL mode records a trusted fixture digest after committing row 42. The
  writer holds an uncommitted row 43 when systemd stops it. Recover only
  a clone, compare the raw WAL with the preserved original, and require
  exactly row 42 in the verified clone. No original WAL is checkpointed.
* In a fresh pre-activation case, confirm the successful migration and
  independently check its receipt before authorizing restore. Verify the
  captured replacement source, exact backup bytes, original version and
  row, absence of migration history and the durable recovery acknowledgement.
  The old inode-bound authorization must fail after replacement.

Both cases test denied starts before and after reboot. A3b3 never grants
writer admission or changes the active release. A4 must separately prove
compatible code and database identity, health and authority to open
admission. A read-only probe is the only permitted restart in this cut.

## Socket-activated writer families

Schema 3 describes the socket and its logical service; Accept=yes denotes
an instance family, not an ordinary singleton. The generic
`collection.plugins.module_utils.socket_fence.quiesce` consumes a trusted
local adapter. It requires an already intact activation fence and matching
effective policy, observes the socket and its real loaded service instances,
closes ingress first, then proves that every observed instance is inactive
with an empty cgroup. An incomplete/malformed inventory, unexpected new
member, stale policy or failed stop is a refusal. The function retains the
fence and returns bounded observations, not permission to reopen writers,
restore timers, publish a release or report deployment success. It does
not call systemd, invoke provider code or accept caller command strings.

The disposable QEMU guest now supplies a fixed `fixture-drive.socket` and
`fixture-drive@.service` with real Unix-socket activation. Two independent
clients trigger two live instances; the guest establishes its existing
condition fence, calls the shared quiescence function, checks both instances
are stopped, and proves the socket cannot be reactivated or accept another
connection while fenced. Unit tests additionally cover malformed membership,
changed policy, failed stop and an unexpected new instance. The adapter is
still guest-only; no live systemd backend or new privileged MCP operation is
added. Binding an actual installed application, durable lifecycle receipt,
recovery/activation, and a separately tested production controller remain
necessary.
