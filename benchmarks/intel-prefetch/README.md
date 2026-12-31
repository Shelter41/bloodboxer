# Working set prefetch on Intel KVM

With a 1 GiB guest and the memory file evicted from the page cache,
Bloodboxer ran the first `/bin/true` in **20.02 ms** using a profile.
Ordinary demand paging took **24.57 ms** and Firecracker v1.19.0 took
**25.35 ms**. Warm-cache results changed direction across guest sizes.
Demand paging remains the default.

![Load through first command for 1 GiB and 256 MiB guests with evicted and warm memory files](../../.github/assets/intel-prefetch.png)

## First command after restore

Each cell gives **median / p95** in milliseconds across 30 measured
restores after one warm-up. P95 uses the 29th sorted observation.
The RAM links open the raw samples. The profile modes use the same
learned ranges and check cache residency. With one available Blood
task slot the hints run inline. With two, a background task can issue
them while CPU state is being set up.

| RAM | Cache | Demand | Profile, one task slot | Profile, two task slots | Firecracker | Earlier Bloodboxer |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| [1 GiB](evicted-1024.json) | Evicted | 24.57 / 28.75 | 25.00 / 44.56 | 20.02 / 26.38 | 25.35 / 30.09 | 25.24 / 38.17 |
| [1 GiB](cached-1024.json) | Warm | 23.82 / 32.80 | 30.36 / 32.91 | 31.57 / 35.33 | 26.65 / 37.36 | 27.98 / 33.82 |
| [256 MiB](evicted-256.json) | Evicted | 35.20 / 54.17 | 31.67 / 46.41 | 26.73 / 40.91 | 39.02 / 56.42 | 40.32 / 55.50 |
| [256 MiB](cached-256.json) | Warm | 30.64 / 36.42 | 22.71 / 33.14 | 23.95 / 33.36 | 26.84 / 36.14 | 26.60 / 34.32 |

For the evicted 1 GiB case, median major faults fell from 72 on demand
to 14 with either profile mode. Reads were similar at 16.26 MiB on
demand and 16.49 MiB with a profile. The API acknowledged load at
8.78 ms on demand, 13.48 ms with inline hints and 9.04 ms with the
background task. Getting the reads out of the way early helped only
when their cost overlapped other work. The median VMM thread count at
the first reply rose from four to six with the background task.

Warm 1 GiB restores took **31.57 ms** with the two-slot profile and
**23.82 ms** on demand. Warm 256 MiB results went the other way.
Neither warm case recorded major faults or storage reads at the median.
The median thread count was four in all warm Bloodboxer cases. These
runs do not isolate the cause of the variation in command time.
Choose ordinary demand paging for warm images unless measurements of
your own workload favour prefetch.

## What the profile captured

Before timed trials, a disposable clone ran the same command and paused.
The VMM sampled mapped pages and wrote a profile. A second clone ran
without prefetch to measure overlap. Validation coverage is the fraction
of the second clone's mapped pages also present in the first profile.
Capture time covers the profile API request alone. Each row has one
training pair. All training used recently saved files, even for the
evicted trials. Incidental mappings can inflate both size and overlap.

| RAM | Cache | Profile bytes | Mapped MiB | Capture ms | Validation coverage |
| --- | --- | ---: | ---: | ---: | ---: |
| 1 GiB | Evicted | 1,504 | 25.50 | 2.56 | 96.8% |
| 1 GiB | Warm | 1,920 | 12.99 | 2.09 | 83.8% |
| 256 MiB | Evicted | 1,728 | 25.95 | 2.25 | 99.3% |
| 256 MiB | Warm | 2,088 | 13.54 | 0.88 | 91.0% |

## How to read the measurements

The clock starts at `PUT /snapshot/load` on a fresh supervisor with
its API socket open. With `resume_vm` enabled, the host immediately sends
the serial request for `/bin/true` after the API response. Timing ends at
the guest's success reply. Each clone then checks 64 MiB of nonzero RAM.
The JSON also records API acknowledgement time separately. It excludes
supervisor startup, snapshot creation and the training VM.

The Intel Core i7-7700 host ran Linux 7.1.6. Both VMMs booted the same
[Linux 6.1.155 kernel](../../tests/kernel.sha256), command line and
initramfs with two vCPUs. Bloodboxer used its Intel no-PMU profile.
Firecracker v1.19.0 used its default CPU configuration with SMT off.
Each VMM created a full snapshot after the guest filled 64 MiB.
All Bloodboxer modes, including the preceding incremental snapshot
build, reused one snapshot per case. The reference used its own format.
The test rotated the order of the five modes across rounds.

Warm runs used tmpfs. For evicted runs the harness created a disposable
ext4 filesystem backed by a loop file on tmpfs. Before each timed load,
it synced only that clone source's memory file, requested eviction with
`POSIX_FADV_DONTNEED` and verified zero cached pages with `mincore`.
The state and profile files stayed warm. Both tests used RAM underneath.
They measure page faults and filesystem work. They cannot establish
latency on an SSD, remote storage or a host with competing tenants.
The two cache conditions also differ in filesystem, so compare modes
within each row.

The [benchmark](../../scripts/benchmark-prefetch.py) reads process
counters immediately after the timed reply. They include VMM setup and
other files, exclude Bloodboxer's separate HTTP supervisor and can miss
work that completes later. The raw files include hashes of both VMMs,
the previous build, the kernel and the guest archive.

## Reproduce

Run `./scripts/prepare-milestones.sh` to build the
[SMP fixture](../intel-smp/README.md#verification-and-reproduction).
Use the resulting `build/boot-fixture` on an isolated Intel KVM host.
Provide a local Firecracker v1.19.0 binary. The optional `--before` flag
accepts a compatible earlier Bloodboxer build. Omit it to run four modes.
Use Python 3, procps, util-linux and e2fsprogs. Set `TMPDIR` to a
writable tmpfs directory with at least 6 GiB free. Only the evicted
test needs root, loop support and a private mount namespace.

```sh
for size in 1024 256; do
    ./scripts/benchmark-prefetch.py --firecracker ./firecracker --before ./before \
        --memory-mib "$size" > "cached-$size.json"
    ./scripts/benchmark-prefetch-cold.sh --firecracker ./firecracker --before ./before \
        --memory-mib "$size" > "evicted-$size.json"
done
```

[Use a working set profile](../../docs/guide.md#working-set-prefetch) ·
[Implementation notes](../../docs/development.md#learning-the-first-commands-working-set)
