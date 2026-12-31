# A2b2 · local readback and the disposable systemd experiment

The wheel exposes an internal Python interface in ansibler.local. A trusted
controller supplies the requested and admitted digest and a reader under
its control. The callback measures installed and active revision plus health
separately from the operation result. Both this interface and authenticated
transport enter the same revision decision. Missing baseline or readback
fails closed. The signed CLI still verifies both envelopes. There is no
unsigned input flag or fallback. Keep the local callback and admission
inside the controller trust boundary. Do not load a reader from a provider.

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
from one writer order and timer relationship. It verifies fragment location
and rejects drop-ins. A base service starts before the timer which triggers
a second service. Both write independent heartbeat files. Plan requires
moving counters and matching revision observations. The revision is the
digest of the guest driver measured on disk and reported at process start with a PID checked against systemd MainPID.
This tests a controlled fixture. It does not authenticate arbitrary binaries.

The controller creates an exclusive per-case fence before stopping the
timer and then the writers in reverse dependency order. It requires
inactive units, unpopulated or removed cgroups and stationary counters.
The normal and unhealthy cases use a guest-only volatile start permit
for the post-cut probe. The unhealthy case stops a writer and must fail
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
only. There is no host backend in deploy.sh. Real authenticated package and
effective policy measurement, crash-safe restart authorization, service
drain protocols, independent process identity, operational diagnostic
retention and host receipts still need separate review. A failed test
discards the guest. No repair or adoption is attempted. First installation,
database migrations, activation and recovery remain unsupported.
