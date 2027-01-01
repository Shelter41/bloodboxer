# Moving the Linux and KVM implementation into Blood

The rewrite reduced host C from 1,396 to 349 lines and project-specific
native calls from 119 to 14. The main gain is ownership of the machine
in Blood. Warm command latency was close to the previous implementation.
The port-read test includes the guest loop, KVM exits and device emulation.
It cannot isolate the cost of either language.

## Final comparison

Same Intel Core i7-7700, Linux 7.1.6, Linux 6.1.155 guests, 256 MiB,
Blood 0.0.25 release builds and Firecracker v1.19.0. The previous build
is [60ebdd1](https://github.com/Shelter41/bloodboxer/tree/60ebdd19fd1e55e09be53c277ac066d20031b7e0).
Both Bloodboxer builds use the Intel PMU mask and two Blood runtime
threads. Workloads ran sequentially on a dedicated host. Storage was
RAM-backed. The [snapshot data](final/snapshot.json) and
[per-boot command results](final/commands-1.json) include binary hashes.
[Individual request timings](final/raw-1.json) are in nanoseconds.

| Median, 1 vCPU | Bloodboxer | Previous | Firecracker |
| --- | ---: | ---: | ---: |
| Boot to userspace (ms) | 52.94 | 60.47 | 46.92 |
| COM1 read (µs) | 5.807 | 5.750 | 6.821 |
| First full save (ms) | 82.23 | 80.18 | 140.30 |
| Restore to ping (ms) | 10.96 | 10.40 | 12.74 |

| Request p50 / p99 (µs) | Bloodboxer | Previous | Firecracker |
| --- | ---: | ---: | ---: |
| 1 CPU · Ping | 88.2 / 105.5 | 88.2 / 106.6 | 77.3 / 135.3 |
| 1 CPU · Run /bin/true | 444.8 / 479.5 | 445.2 / 482.6 | 437.1 / 523.4 |
| 1 CPU · Persistent echo | 96.8 / 114.8 | 96.2 / 116.6 | 88.8 / 158.0 |
| 2 CPU · Ping | 90.8 / 112.5 | 90.9 / 111.2 | 77.6 / 128.3 |
| 2 CPU · Run /bin/true | 463.4 / 504.3 | 464.0 / 504.4 | 440.8 / 527.6 |
| 2 CPU · Persistent echo | 99.2 / 190.1 | 99.0 / 190.8 | 92.0 / 165.8 |
| 8 CPU · Ping | 67.5 / 108.4 | 90.5 / 111.4 | 76.9 / 129.4 |
| 8 CPU · Run /bin/true | 460.7 / 512.6 | 462.5 / 516.6 | 435.7 / 494.0 |
| 8 CPU · Persistent echo | 71.8 / 191.1 | 98.5 / 188.1 | 87.5 / 161.9 |
| 1 CPU, ext4 · Ping | 88.3 / 106.4 | 87.0 / 106.7 | 68.3 / 125.0 |
| 1 CPU, ext4 · Run /bin/true | 376.4 / 407.1 | 370.1 / 408.2 | 359.3 / 501.1 |
| 1 CPU, ext4 · Persistent echo | 96.7 / 112.7 | 95.4 / 110.7 | 84.4 / 144.5 |

| Pause median / maximum (ms) | Bloodboxer | Previous | Firecracker |
| --- | ---: | ---: | ---: |
| 1 CPU, 9 trials | 0.362 / 0.505 | 0.363 / 0.377 | 0.431 / 0.555 |
| 2 CPU, 9 trials | 0.425 / 0.495 | 0.424 / 0.578 | 0.474 / 0.522 |
| 8 CPU, 9 trials | 1.057 / 1.275 | 0.789 / 2.690 | 0.711 / 2.982 |
| 8 CPU, 21 trials | 0.586 / 1.273 | 1.020 / 3.160 | 1.716 / 3.235 |

| Idle CPU (%) / PSS (MiB) | Bloodboxer | Previous | Firecracker |
| --- | ---: | ---: | ---: |
| 1 CPU | 3.0 / 33.2 | 2.5 / 33.2 | 2.0 / 35.0 |
| 2 CPU | 2.5 / 33.2 | 2.5 / 33.2 | 2.0 / 35.0 |
| 8 CPU | 2.0 / 33.4 | 2.5 / 33.4 | 2.5 / 35.2 |

Boot is host wall time to PID 1 on the mini kernel with normal pages,
one warm-up and 12 measured launches. Each COM1 result is the median of
nine guest batches of 50,000 line-status reads on the full kernel, after
a warm-up boot and 1,000 untimed reads per batch. A first attempt lacked
a console marker and was discarded. No missing sample is treated as zero.

Command times include the full reply over vsock. The guest uses the mini
kernel with transparent huge pages requested. Each of four boots runs
ten warm-ups and 100 requests per operation. The persistent echo case
reuses a shell. The ext4 row uses a fresh Ubuntu disk for each boot.
Idle CPU is the median over four one-second intervals. PSS is the
median proportional set size before the timed requests.

Pause uses a different, busy guest with one pinned worker per vCPU.
It measures the pause API request through acknowledgement. Each sample
checks that the guest stops and makes progress after restore. The first
full save uses default pages on a fresh VM after pause. Bloodboxer uses
its sparse format. Firecracker writes full RAM. The restore measurement
ends at a verified ping. The snapshot data also includes dense Bloodboxer
saves, huge pages and repeated saves at four levels of guest memory use.

The rewrite took 14.9% less time per COM1 read than Firecracker and
1.0% more than the earlier Bloodboxer. The sparse save advantage over
Firecracker predates this rewrite. The new build took 2.6% longer than
the previous one on the first full save and 5.3% longer to restore and
reply. With 208 MiB filled, repeated saves took 70.1 ms, 72.3 ms and
74.7 ms respectively. The disk fixtures verified restores from
[previous to current](final/disk-old.json) and
[current to previous](final/disk-new.json).

The one-vCPU warm command p50 changed by less than 1 µs. Firecracker
led the /bin/true median at each CPU count. Bloodboxer had the lower
p99 at one and two vCPUs. At eight vCPUs the ordering changed. Four
boots are too few to attribute the difference in ping medians to the
rewrite. The boot comparison also varied across runs.

At eight vCPUs the pause medians changed order in a separate
[21-trial run](final/load-8-repeat.json). The first run put the rewrite
0.27 ms behind the previous build. The repeat put it 0.43 ms ahead.
The slowest pause observed on the rewrite was 1.28 ms or less in both
runs. These samples do not establish a consistent median improvement
or regression at full host occupancy.

## Compatibility checks

On Intel KVM, real-mode and Linux guests booted. The live API, serial
and vsock wakeups, TAP, disk growth, XFS reflinks and networked clones
ran on disposable fixtures. CPU progress and restore were checked at
every count from 1 through 8. The clock tests exercised repeated pause,
failed saves and both clock policies. A separate [slot test](../../tests/slot-retry.blood.in)
registered a valid region, rejected an overlapping region and reused
that slot successfully. Portable v1, v2 and AVX2 were saved and restored
on Intel. Native AMD execution and cross-vendor transfer were not
retested in this run. The separate [synthetic AMD topology test](../../tests/amd-fixture.c)
on Intel passed three runs at 2–8 vCPUs after limiting its KVM feature
leaf to the portable clock. The previous synthetic configuration had
intermittent guest failures on both builds, including an IPI failure.
This fixture change does not affect production CPUID policy.

Incremental restore covered a 64-layer chain, disk branches and working
set prefetch. The [writer tests](../../scripts/test-persist.py) covered
process death, running out of space, retry and byte-for-byte comparison
against a synchronous save. These are process and filesystem tests on
RAM-backed storage. Physical power loss remains untested.

Autoscaling, host pool handoff and elastic reservations passed. Guests
grew from 512 and 1,152 MiB to 4,096 MiB and returned to their floors.
The [hotplug fixture](../../scripts/test-hotplug-snapshot.py) now checks
three consecutive guest readings before saving a post-shrink delta.
Both the old and new builds could report a transient Linux RAM total
just after unplug, even with zero blocks plugged. Restore still requires
exact agreement on both the first reply and the verified contents.
The focused shrink-and-restore case passed 20 consecutive checks after
this change.

## Nine incremental comparisons

Each row shows the candidate, its immediate predecessor and Firecracker,
in that order. Each trial rotates the binaries on the same fixtures.
The first predecessor is the unmodified release. Boot uses normal pages.
The command is a fresh /bin/true process over the established vsock
connection. Each [stage](stage1/boot.json) contains boot samples,
command distributions, per-boot medians and the hashes of all three
binaries. Only the final comparison uses the original baseline throughout.

| Change | Boot median (ms) | Command p50 (µs) | Command p99 (µs) |
| --- | ---: | ---: | ---: |
| [1. KVM setup and ABI checks](stage1/commands.json) | 50.8 / 51.3 / 46.9 | 447.2 / 447.2 / 433.9 | 491.6 / 489.6 / 486.5 |
| [2. RAM slots, mappings and dirty pages](stage2/commands.json) | 52.1 / 54.6 / 48.4 | 446.4 / 447.4 / 435.0 | 480.6 / 495.3 / 515.8 |
| [3. Registers and snapshot records](stage3/commands.json) | 51.3 / 53.5 / 49.5 | 446.3 / 443.4 / 436.9 | 484.6 / 486.4 / 498.1 |
| [4. Files, disk validation and leases](stage4/commands.json) | 52.2 / 55.0 / 47.9 | 447.8 / 445.4 / 431.9 | 483.1 / 487.9 / 507.0 |
| [5. TAP, sockets and event descriptors](stage5/commands.json) | 53.0 / 54.3 / 48.6 | 444.9 / 448.3 / 434.7 | 483.1 / 487.6 / 489.9 |
| [6. Run loop, exit decoding and direct disk I/O](stage6/commands.json) | 53.0 / 54.3 / 48.2 | 446.1 / 444.0 / 434.5 | 485.6 / 485.0 / 506.2 |
| [7. API supervisor and control channel](stage7/commands.json) | 51.0 / 55.2 / 49.2 | 447.4 / 447.2 / 433.8 | 486.1 / 488.6 / 506.7 |
| [8. Snapshot generation and recovery](stage8/commands.json) | 52.1 / 53.9 / 49.2 | 447.5 / 445.4 / 434.5 | 489.2 / 490.5 / 491.0 |
| [9. SMP dispatch and pause barriers](stage9/commands.json) | 55.1 / 52.9 / 48.1 | 445.2 / 445.6 / 431.8 | 486.1 / 489.3 / 511.8 |

Host line counts include comments and whitespace in kvm_linux.c,
snapshot.h, smp_linux.h, persist.h and api_linux.h. Native bindings count
distinct bb_ functions imported by Blood. Test doubles, fixture code, the
header generator and the optional guest memory reporter are separate.
[Native boundaries and rationale](../../docs/development.md#linux-abi-checks-and-remaining-native-code).

## Reproduce

On the build machine, run the following from the source directory.

```sh
./scripts/prepare-milestones.sh
./scripts/prepare-hotplug.sh
./scripts/prepare-reservation.sh
```

Transfer the prepared build/boot-fixture directory to a dedicated x86-64
Linux KVM host. Supply an earlier Bloodboxer executable and Firecracker
v1.19.0 in that directory. Run from the fixture directory with a tmpfs
temporary directory and privileges for private network and mount namespaces.
The filesystem checks require XFS with reflinks and loop mounts. The full
suite also exercises portable AVX2 and KVM clock offset support.

```sh
./scripts/build-kernel.sh
./scripts/test-rewrite.sh ./baseline ./firecracker
./scripts/benchmark-rewrite.sh ./baseline ./firecracker results/final
./scripts/summarize-rewrite.py results/final
```

To compare an intermediate binary to its predecessor and Firecracker,
use `./scripts/benchmark-linux.sh ./candidate ./previous ./firecracker results/stage`.
The intermediate measurements document development builds. Only the final
source tree and the original baseline are release comparison points.
