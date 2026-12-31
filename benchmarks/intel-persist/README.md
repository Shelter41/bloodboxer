# Asynchronous snapshot persistence

For a 1 GiB guest on tmpfs, the median time from pause request to the
first reply after resume fell from **318.04 ms to 10.23 ms**. Firecracker
v1.19.0 took **558.72 ms**. The asynchronous writer published the full
pair in **56.82 ms** from the save request. A delta after a 64 MiB
rewrite also reduced the interruption, but took longer to complete.

![Guest interruption and time to completion for full and incremental snapshots](../../.github/assets/intel-persist.png)

## Measurements

Each cell gives **guest interruption / save completion** in milliseconds.
The timers start at different points. Interruption includes the pause
request, snapshot request, resume request and first verified serial ping.
Completion starts at the snapshot request after pause. For synchronous
writers it ends at the successful API response. For the asynchronous
writer it ends at the first successful completion check. The client
starts polling after the ping, with a 1 ms interval, so this is an upper
bound on publication time. It includes the status check's validation.

| RAM and backing | Operation | Bloodboxer async | Bloodboxer sync | Firecracker sync | Earlier Bloodboxer sync |
| --- | --- | ---: | ---: | ---: | ---: |
| [1 GiB tmpfs](persist-1024.json) | Full | 10.23 / 56.82 | 318.04 / 316.80 | 558.72 / 557.46 | 325.43 / 324.27 |
| [1 GiB tmpfs](persist-1024.json) | 64 MiB rewrite | 6.68 / 32.35 | 21.49 / 20.23 | 22.19 / 20.85 | 21.17 / 20.02 |
| [256 MiB tmpfs](persist-256.json) | Full | 8.61 / 48.80 | 81.00 / 79.84 | 120.27 / 119.08 | 81.07 / 79.92 |
| [256 MiB tmpfs](persist-256.json) | 64 MiB rewrite | 6.33 / 31.30 | 21.12 / 19.81 | 21.98 / 20.63 | 21.33 / 20.06 |
| [1 GiB ext4](ext4-1024.json) | Full | 10.26 / 62.65 | 342.53 / 341.35 | 975.95 / 974.72 | 346.65 / 345.49 |
| [1 GiB ext4](ext4-1024.json) | 64 MiB rewrite | 6.66 / 34.29 | 24.04 / 23.06 | 34.12 / 32.99 | 24.22 / 23.09 |

On 1 GiB tmpfs, the asynchronous full save returned HTTP 202 after
8.09 ms. That response allows resume. The pair is available only
after the job reports `Complete`. The async full writer allocated
120.31 MiB for RAM, compared with 111.45 MiB for synchronous sparse
Bloodboxer and 1,024 MiB for Firecracker. All three delta files used
about 64.5 MiB. Allocation is measured from file blocks after completion.

The two Bloodboxer full writers use different strategies. The async
writer uses a map of present and swapped anonymous pages, skipping
untouched memory without reading it. The sync writer scans for zero
pages, including populated pages containing zeros. The full-save speedup
combines that difference with concurrent writing. A full async save of
a previously restored VM copies all RAM because unmapped file pages
can still contain data. Those costs are outside this timing table.

## Method and limits

One Intel Core i7-7700, Linux 7.1.6, the same [Linux 6.1.155 guest](../../tests/kernel.sha256),
two vCPUs, serial initramfs and dirty tracking enabled. Bloodboxer used
the Intel no-PMU profile and two Blood task slots. Firecracker v1.19.0
used its default CPU profile with SMT off. Firecracker used its ordinary
synchronous snapshot API. Each mode ran one warm-up and eight measured
boots in rotating order per case. The earlier Bloodboxer binary is the
previous working set implementation. Each raw report records hashes.

The guest filled 64 MiB before the full save. An untimed first delta
drained any remaining marks before the guest rewrote all 64 MiB. The
harness restored each full and incremental image in a fresh VMM and
verified the guest bytes after timing. It merged Firecracker deltas into
a disposable base outside the measurement. The ping workload writes
little after resume. Under a write-heavy workload, copy-on-write can
raise memory use and delay the running guest.

All tests used RAM-backed storage. The ext4 runs used a disposable
6 GiB loop filesystem on tmpfs. They exercise the filesystem's directory
and sync operations. They cannot establish SSD latency, power-loss
recovery or device write-cache behaviour. These timings exclude disk
cloning, application quiescence and network storage.

## Recovery tests

The [failure harness](../../scripts/test-persist.py) stopped a writer
while the guest rewrote memory, rejected overlapping saves, killed a
writer after collecting dirty pages and retried into a new directory.
It also killed the supervisor during a separate job. A fresh supervisor
identified the incomplete jobs and recovered the prior committed pair.
Every RAM byte matched a synchronous full save of the same paused guest.
The test rejected a truncated image and restored a subsequent delta and
a file-backed full save. It passed on tmpfs with one, two and four vCPUs
and on loop-backed ext4 with two vCPUs.

The [disk test](../../scripts/test-dirty.py) paused a four-vCPU 4 GiB
guest, paired an asynchronous delta with a private root disk, then
advanced a counter on the live disk. A fresh clone verified both the
saved memory pattern and the independent counter.

## Reproduce

Build the [SMP fixture](../intel-smp/README.md#verification-and-reproduction)
with `./scripts/prepare-milestones.sh`. Run from `build/boot-fixture` on an
isolated Intel KVM host. Use Python 3.9 or newer with pidfd support,
procps, tar, util-linux and e2fsprogs. Supply a local Firecracker v1.19.0
binary. Omit `--before ./before` to skip the older Bloodboxer control.
Use a writable tmpfs temporary directory with ample free RAM. Only
the loop-backed cases require root, mount namespaces and loop devices.

```sh
for cpus in 1 2 4; do
    ./scripts/test-persist.py --vcpus "$cpus"
done
./scripts/test-dirty.py --disk --vcpus 4 --memory-mib 4096
for size in 256 1024; do
    ./scripts/benchmark-persist.py --firecracker ./firecracker --before ./before \
        --memory-mib "$size" > "persist-$size.json"
done
./scripts/run-on-ext4.sh ./scripts/benchmark-persist.py --firecracker ./firecracker \
    --before ./before --memory-mib 1024 > ext4-1024.json
./scripts/run-on-ext4.sh ./scripts/test-persist.py --vcpus 2
```

[API and recovery procedure](../../docs/guide.md#asynchronous-snapshots) ·
[Implementation notes](../../docs/development.md#asynchronous-publication)
