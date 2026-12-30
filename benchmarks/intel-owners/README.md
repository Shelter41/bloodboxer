# Bloodboxer and Firecracker on Intel KVM

This run compares Bloodboxer with linear KVM resource ownership and typed
version 1 device records against Firecracker v1.19.0. The prior Bloodboxer
build used the same sparse writer with raw handles and indexed device state.
That earlier build is an additional control for boot and command timings.

The test used an Intel Core i7-7700, Linux 7.1.6 host, Linux 6.1.155 minimal
guest, one vCPU, 256 MiB of RAM and Blood 0.0.25 release builds.
Bloodboxer used the Intel profile with the PMU masked. Firecracker used its
default CPU configuration. Both VMMs received the same kernel, command line
and guest files within each workload. Executable and input hashes are in
the linked JSON files. All backing files were on tmpfs with warm host
caches. These measurements cannot predict durable storage latency.

## Full snapshots

[Samples and medians](snapshot.json) cover one warm-up and 12 measured
rounds per condition. The starting VMM or writer rotated each round. The
guest was already paused when the client started timing the Full create
request. Timing ended at HTTP 204. Both VMMs used their normal file sync
behavior. The first save used a fresh VM per observation. In repeated tests
each VMM kept one guest paused at each level. Only the two Bloodboxer writers
shared a single guest. Fill indicates extra memory written by PID 1.

| Condition | Sparse save (ms) | Dense save (ms) | Firecracker save (ms) | Sparse allocated (MiB) |
| --- | ---: | ---: | ---: | ---: |
| First save | 82.47 | 139.91 | 140.22 | 25.91 |
| First save with transparent huge pages requested | 18.08 | 69.07 | 68.76 | 25.91 |
| Repeated, idle | 16.36 | 63.74 | 62.00 | 25.91 |
| Repeated, 64 MiB fill | 33.73 | 66.74 | 65.57 | 83.40 |
| Repeated, 160 MiB fill | 62.63 | 71.67 | 71.79 | 179.59 |
| Repeated, 208 MiB fill | 76.97 | 74.02 | 74.49 | 227.68 |

Dense output stayed close to Firecracker. Skipping zero pages reduced
first-save time by 41% against Firecracker under default memory settings.
At 208 MiB fill, sparse output took 3.3% longer than Firecracker. The
scan and extra writes have a cost even when very few pages can be skipped.
Both dense writers allocated about 256 MiB. Allocation uses file blocks
before restore, excluding the separate machine state file.

The host transparent huge page policy was `madvise`. Requesting larger
pages reduced median first-save minor faults from 58,453 to 135 for sparse
Bloodboxer and from 58,470 to 149 for Firecracker. This hint can increase
resident memory. The repeated measurements used the default policy.

## API restore

Each VMM loaded its own Full snapshot through a File backend. The client
timed the load request on a ready socket through the first successful serial
ping, including resume. The JSON also reports launch through ping. Neither
timer includes the subsequent guest counter check or byte verification.

| Source | Sparse (ms) | Dense (ms) | Firecracker (ms) |
| --- | ---: | ---: | ---: |
| First save | 9.06 | 10.88 | 11.88 |
| First save with transparent huge pages requested | 8.59 | 12.31 | 12.64 |
| Repeated, idle | 12.14 | 12.20 | 13.92 |
| Repeated, 64 MiB fill | 9.73 | 10.27 | 11.38 |
| Repeated, 160 MiB fill | 10.36 | 9.96 | 11.74 |
| Repeated, 208 MiB fill | 9.78 | 11.62 | 10.26 |

The short ping measures responsiveness before most restored pages are
touched. Restore latency varied between runs. The save advantage should
not be extrapolated to a full application restart.

## Compatibility checks

The [benchmark](../../scripts/benchmark-snapshot.py) compared every repeated
Bloodboxer RAM pair except the unique generation ID, checked both state
headers, and restored all three variants at each load. The guest verified
the counter and all bytes it had filled. Disk checks restored a [new
snapshot with the prior build](disk-new.json) and an [older snapshot with
the new build](disk-old.json), including independent writable ext4 clones.
These tests cover two Bloodboxer builds on one host. Firecracker snapshots
use a different format.

## Warm command latency

[Command statistics](vmlinux-mini-worker.json) and [raw timing pairs](raw-commands.json)
cover four boots per binary with a fresh writable Ubuntu ext4 image,
transparent huge pages requested and a persistent virtio-vsock connection.
Each boot had 10 warm-ups and 100 sequential measurements per case.
The table reports median host round-trip times in microseconds, including
request and reply. The last two columns show p95 for the current VMMs.

| Request | Prior Bloodboxer | Bloodboxer | Firecracker | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ping | 87.14 | 87.26 | 67.23 | 100.62 | 96.95 |
| Echo in an existing shell | 95.78 | 95.89 | 84.48 | 105.25 | 131.87 |
| /bin/true | 376.96 | 377.41 | 360.27 | 393.89 | 397.97 |
| /bin/uname -s | 455.17 | 453.94 | 412.55 | 481.62 | 468.28 |
| New shell running echo | 474.57 | 474.50 | 431.41 | 507.89 | 493.94 |
| New shell running uname | 724.54 | 723.18 | 681.46 | 760.27 | 757.38 |

All nine command medians changed by less than 1% from the previous build.
Firecracker had lower medians in all nine cases. For /bin/true, the guest
reported median execution times of 281.71 µs on Bloodboxer and 280.30 µs
on Firecracker. Subtracting each guest duration from its host round trip
gave medians of 94.70 µs and 78.42 µs. This remaining time includes host
and guest scheduling, transport and measurement overhead. It suggests
profiling vsock wakeups next. For uname, guest execution also differed
by about 30 µs. The gap cannot all be attributed to transport.

Median disk launch to agent readiness was 38.22 ms on Bloodboxer and
38.91 ms on Firecracker. Four boots provide limited evidence for a
difference this small.

## Boot to userspace

[Boot samples](boot.json) measure process launch to the initramfs marker
with ACPI disabled. Each variant ran one warm-up and 12 measured boots in
rotating order. The guest's subsequent one-second wait and reboot are
excluded. This fixture differs from the disk-backed command guest.

| RAM policy | Prior Bloodboxer (ms) | Bloodboxer (ms) | Firecracker (ms) |
| --- | ---: | ---: | ---: |
| Default | 53.47 | 52.57 | 49.49 |
| Transparent huge pages requested | Unmeasured | 40.75 | 37.25 |

Firecracker reached the marker about 3 ms sooner under both policies.
The earlier Bloodboxer build was measured only with default pages.

## Reproduce

Run `./scripts/prepare-milestones.sh` from the project root with Docker,
curl, cpio, patch and gzip. Use the resulting `build/boot-fixture` directory
on an isolated Intel x86-64 KVM host. The host needs a local Firecracker
v1.19.0 executable, [kernel build dependencies](../../README.md#profile-startup-and-memory),
Python 3, procps, GNU coreutils, e2fsprogs, tar and a tmpfs with at least
2 GiB free. From the fixture directory, set TMPDIR to that tmpfs.

```sh
./scripts/build-kernel.sh
TMPDIR=/tmp ./scripts/benchmark-lifecycle.sh /path/to/firecracker ./results
```

Add a compatible previous Bloodboxer executable as a third argument to
include the earlier build and both disk restore checks. The
[runner](../../scripts/benchmark-lifecycle.sh) runs all benchmarks
sequentially. The [milestone suite](../../scripts/run-milestones.sh)
includes this comparison as well.
