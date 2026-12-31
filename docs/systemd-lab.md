# A2b3 · local readback and the disposable systemd experiment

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
only. There is no host backend in deploy.sh. A kill while the volatile permit exists could leave it until reboot. Real authenticated package and
effective policy measurement, crash-safe restart authorization, service
drain protocols, independent process identity, operational diagnostic
retention and host receipts still need separate review. A failed test
discards the guest. No repair or adoption is attempted. First installation,
database migrations, activation and recovery remain unsupported.

## Future VM acceptance · persistent calendar timers

The current OnActiveSec fixture exercises a relative timer and long-running
writers. It does not cover missed calendar events. A later disposable VM
test should pair OnCalendar and Persistent=true with a Type=oneshot writer.
Record the original scheduler state, then cross a scheduled window while
fenced. Assert zero writes throughout the fence and whenever verification
is absent or fails, including a backend that exits zero on a stale revision.
Only restore the previous state after explicit authorization and successful
verification of the exact target. Require a new admitted attempt to test the
declared catch-up behavior and check the write count for duplicate runs.
A timer that began inactive must remain inactive. Measure daemon health,
scheduler state and the oneshot result separately. A successful oneshot
can already be inactive at observation time.
