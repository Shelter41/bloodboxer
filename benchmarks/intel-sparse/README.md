# Sparse full snapshots on Intel KVM

The first Full snapshot of a freshly booted serial guest took **82.50 ms**
with the sparse writer and **140.76 ms** with dense output. The RAM file
occupied **25.91 MiB** versus **256.00 MiB** on tmpfs. Both writers ran in
the same Bloodboxer binary. This measures a RAM-backed filesystem on one
machine. Persistent storage and cold restore need separate measurements.

## First save per VM

Each observation starts a fresh guest. The clock starts after pause, at the
client request to create the snapshot, and stops at the HTTP 204 response
after both files have been synced and closed. Minor faults are deltas from
the VMM child's Linux process counters during the request.

| Guest RAM policy | Dense save (ms) | Sparse save (ms) | Dense minor faults | Sparse minor faults |
| --- | ---: | ---: | ---: | ---: |
| Default | 140.76 | 82.50 | 58,438 | 58,453 |
| Transparent huge pages requested | 69.12 | 17.93 | 120 | 135 |

The first scan touches guest RAM that Linux may never have mapped into the
VMM process. The fall in minor faults with larger pages helps explain why
this first pass costs so much more than repeated saves. The host policy was
`madvise`. The existing `"huge_pages": "Transparent"` machine option is a
hint and may increase resident memory. Boot cost and VM density are outside
these timings.

## Repeated saves of identical RAM

The guest stayed paused at each level. PID 1 populated additional memory
with a fixed nonzero pattern between levels. Even the idle guest has kernel,
initramfs and runtime data. Each logical RAM file is 268,439,552 bytes,
including its header. Dense output occupied 256.00 MiB at every level.

| Guest fill (MiB) | Sparse allocated (MiB) | Dense save (ms) | Sparse save (ms) | Dense restore (ms) | Sparse restore (ms) |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 0 | 25.91 | 63.81 | 15.43 | 10.22 | 10.11 |
| 64 | 83.40 | 66.87 | 33.05 | 9.84 | 10.07 |
| 160 | 179.59 | 71.48 | 62.17 | 8.43 | 10.14 |
| 208 | 227.68 | 74.56 | 77.14 | 9.72 | 9.07 |

Sparse saves still scan all RAM. At the highest fill, the cost of copying,
scanning and issuing more writes outweighed the savings. Use
`"memory_mode": "Dense"` to compare on your workload. Restore timings run
from launching a new VMM process to a serial ping response with warm files.
There was no consistent restore advantage.

## Method and checks

[Raw samples and SHA-256 hashes](samples.json) cover an Intel Core i7-7700,
Linux 7.1.6 host, minimal Linux 6.1.155 guest, one vCPU, 256 MiB RAM,
`intel-no-pmu` and Blood 0.0.25 release mode. Tables show medians of 12
measured pairs per condition after one warm-up pair. Order alternated.
Allocation uses `st_blocks × 512` before validation or restore.

For every repeated pair the [benchmark](../../scripts/benchmark-snapshot.py)
compared the entire RAM file except the unique 16-byte generation ID,
which must match the corresponding state header. Each restored guest
answered a ping, resumed its counter and verified all populated bytes.
The previous dense build loaded new sparse files at each fill level and
the new build loaded an old dense file on the same host. These checks
cover these two builds only. Separate [initramfs](initramfs.json) and
[writable ext4](disk.json) tests checked API restores, failed saves,
private clones and clock continuity.

## Run the current comparison

The current harness also requires a local Firecracker binary and measures
restores through both HTTP APIs. These historical results used direct
Bloodboxer restore and two alternating writers. See the [matched comparison](../intel-owners/README.md)
for the current schedule and timings.

Run `./scripts/prepare-milestones.sh` from the project root on a Docker build
machine with curl, cpio, patch and gzip. Use the resulting
`build/boot-fixture` on a dedicated Intel x86-64 KVM host with the
[kernel build dependencies](../../README.md#profile-startup-and-memory),
Python 3, procps, e2fsprogs, tar and a tmpfs with at least 2 GiB free.
Run from the fixture directory, choosing a tmpfs path for TMPDIR.

```sh
./scripts/build-kernel.sh
export TMPDIR=/tmp BLOODBOXER_CPU=intel-no-pmu
./scripts/benchmark-snapshot.py --kernel build/vmlinux-mini --firecracker /path/to/firecracker --runs 12
./scripts/test-snapshot.py --kernel build/vmlinux-mini --measure-api --runs 4
./scripts/test-snapshot.py --kernel build/vmlinux-mini --measure-api --runs 4 --disk
```

Add `--previous PATH` to the benchmark to exercise a compatible earlier
dense-only Bloodboxer binary in both directions.
