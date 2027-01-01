# Hibernate and wake on Intel KVM

A VM holding an extra 64 MiB of nonzero data went from **107.17 MiB to
1.22 MiB** of process PSS after hibernation. The API supervisor remained
available. Wake through the first verified `/bin/true` took **34.71 ms**
at the median. [How to enable automatic hibernation](../../docs/guide.md#automatic-hibernation)
and [raw samples and hashes](cycles.json).

## Timings

All cells show median / nearest-rank p95 in milliseconds. One warm-up and
12 measured fresh boots per row. With this sample count p95 is the slowest
observation. Order rotated each round.

| Extra guest data | Workflow | Pause through release | Wake through first command |
| ---: | --- | ---: | ---: |
| 0 MiB | Previous Bloodboxer, external | 163.16 / 218.41 | 21.74 / 29.95 |
| 0 MiB | Bloodboxer lifecycle | 142.53 / 170.32 | 24.31 / 28.10 |
| 0 MiB | Firecracker v1.19.0, external | 206.71 / 265.56 | 23.46 / 31.62 |
| 64 MiB | Previous Bloodboxer, external | 149.78 / 198.72 | 35.49 / 41.50 |
| 64 MiB | Bloodboxer lifecycle | 140.58 / 165.20 | 34.71 / 38.97 |
| 64 MiB | Firecracker v1.19.0, external | 187.38 / 234.42 | 37.74 / 40.41 |

The previous build and Firecracker had faster median wake times for the
smallest guest. With 64 MiB of extra data, all three medians fell within
3.1 ms of one another. The lifecycle removes the need to run an external
restore coordinator. These numbers include process management and the
client's wait for process exit. They cannot isolate the cost of the VMM
itself.

## Memory and storage

Median MiB per guest. PSS covers the API and guest processes. Snapshot
size counts allocated filesystem blocks for both files.

| Extra guest data | Workflow | Active PSS | Sleeping PSS | Snapshot |
| ---: | --- | ---: | ---: | ---: |
| 0 MiB | Previous Bloodboxer | 52.04 | 0 | 41.95 |
| 0 MiB | Bloodboxer lifecycle | 52.08 | 1.22 | 41.96 |
| 0 MiB | Firecracker | 53.66 | 0 | 256.02 |
| 64 MiB | Previous Bloodboxer | 107.14 | 0 | 97.07 |
| 64 MiB | Bloodboxer lifecycle | 107.17 | 1.22 | 97.07 |
| 64 MiB | Firecracker | 108.69 | 0 | 256.02 |

The external workflows shut down every VMM process. Their zero excludes
the benchmark driver. The host used **tmpfs** for these snapshots, so
the allocated snapshot blocks themselves consume RAM outside process PSS.
This test establishes release of the KVM process and warm restore latency.
It does not establish a comparable reduction in system RAM, cold storage
latency or power-loss durability. Use a disk-backed store for host capacity
recovery and account separately for page cache.

## Method

The [harness](../../scripts/benchmark-hibernate.py) used an isolated
Core i7-7700, Linux 7.1.6 host, Linux 6.1.155 guest, one vCPU, 256 MiB,
the same command initramfs and no jail. Both Bloodboxer builds used
`intel-no-pmu` and two Blood threads. Firecracker used its default CPU
profile. The previous build is [f26af2d](https://github.com/Shelter41/bloodboxer/commit/f26af2d7c17dbf98ce00d5f41b734a862123ee31).

- Each boot increments an in-memory counter, optionally populates 64 MiB
  and runs a warm-up command. The first timer starts before hibernation.
  The lifecycle case triggers the normal save immediately using
  `PUT /lifecycle/hibernate`. The external workflows pause, create a Full
  snapshot, terminate and wait for exit. Configured idle time is excluded.
- After 100 ms asleep, the lifecycle client sends `PUT /lifecycle/activity`.
  External clients launch a fresh process and load the saved files with
  resume enabled. The second timer includes dispatch through command
  completion. After timing, the harness checks the next counter value and
  every populated byte. Each VM must shut down normally.
- The [separate KVM suite](../../scripts/test-lifecycle.py) exercises real
  timers, serial wake, simultaneous activity, two vCPUs, a writable ext4
  disk, failed saves, failed memory admission, retry and idle shrink.

## Reproduce

Run `./scripts/prepare-lifecycle.sh` on the build machine. Stage the resulting
`build/boot-fixture` on an isolated Linux KVM host with Python 3, mkfs.ext4
and the two comparison binaries. Set `BASELINE` and `FIRECRACKER` to their
paths. From the fixture directory run

```sh
./scripts/test-lifecycle.py
./scripts/benchmark-hibernate.py --baseline "$BASELINE" --firecracker "$FIRECRACKER" > cycles.json
./scripts/benchmark-hibernate.py --summary cycles.json
```

The benchmark uses a fresh temporary directory per boot. Choose `TMPDIR`
on the filesystem you want to measure.
