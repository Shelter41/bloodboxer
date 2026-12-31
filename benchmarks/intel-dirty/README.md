# Incremental snapshots on Intel KVM

For a 1 GiB guest that answered one ping, Bloodboxer took **0.72 ms**
to save a delta and **57.56 ms** to save another full snapshot with
tracking off. Firecracker v1.19.0 saved a delta in **1.09 ms**. The gap
between the two incremental writers shrank to under a millisecond after
the guest rewrote 64 MiB. Tracking made the guest writes more expensive
on both VMMs.

![Save times after one ping, rewriting 64 MiB and zeroing 64 MiB](../../.github/assets/intel-dirty.png)

## Save time

Each cell gives the median duration of `PUT /snapshot/create` in
milliseconds, starting with the VM already paused. The base is a full
save with tracking on. The last column repeats the rewrite workload
with tracking off and a full save. All other columns after the base
are incremental saves. Raw samples and SHA-256 hashes are available
for [1 GiB](dirty-1024.json) and [256 MiB](dirty-256.json).

| RAM | VMM | Base | One ping | Rewrite 64 MiB | Zero 64 MiB | Rewrite, full save |
| --- | --- | ---: | ---: | ---: | ---: | ---: |
| 1 GiB | Bloodboxer | 324.48 | 0.72 | 19.77 | 20.05 | 57.39 |
| 1 GiB | Firecracker | 556.76 | 1.09 | 20.73 | 20.75 | 252.86 |
| 256 MiB | Bloodboxer | 78.92 | 0.66 | 19.96 | 19.93 | 36.25 |
| 256 MiB | Firecracker | 119.10 | 1.09 | 20.59 | 20.68 | 68.60 |

At 1 GiB the median allocation for the RAM delta after one ping was
462 KiB on Bloodboxer and 440 KiB on Firecracker. After the rewrite,
both used about 64.5 MiB. Bloodboxer packs pages in bitmap order.
Firecracker stores them at guest offsets in a sparse file. We report
allocated blocks measured immediately after saving, excluding the CPU
state file. A page overwritten with zeros still replaces its parent.

## Cost inside the guest

Median milliseconds at 1 GiB. The guest timed a 64 MiB write to
already populated pages after a checkpoint. The host timed 30 serial
`/bin/true` requests per boot after the last checkpoint. The command
median pools 240 samples per mode.

| VMM | Tracking | Rewrite | Zero | Warm command |
| --- | --- | ---: | ---: | ---: |
| Bloodboxer | Off | 2.037 | 2.021 | 2.076 |
| Bloodboxer | On | 5.005 | 4.977 | 2.089 |
| Firecracker | Off | 1.983 | 1.987 | 2.029 |
| Firecracker | On | 5.075 | 5.031 | 2.076 |

The extra time falls on the first writes after collection. A workload
that rewrites most of RAM between infrequent saves may do better with
tracking off. The small differences in command times need more samples
across hosts before drawing conclusions.

## Restore

The timer starts at `PUT /snapshot/load` on a fresh, listening supervisor
and ends at the first correct serial reply. The guest then verifies all
64 MiB. Times below are medians in milliseconds.

| RAM | Bloodboxer, four deltas | Firecracker, already merged | Separate merge in test harness |
| --- | ---: | ---: | ---: |
| 1 GiB | 12.32 | 10.26 | 46.87 |
| 256 MiB | 13.71 | 12.08 | 64.69 |

Bloodboxer applies the layers during load using private mappings for
large runs. Firecracker received a single file prepared before load.
The Python harness copied allocated extents from all four sparse layers
into a disposable base using `SEEK_DATA` and `SEEK_HOLE`. The last column
measures that helper alone, without a durability barrier. It is specific
to this harness. A premerged base can serve many restores.

## Method

One Intel Core i7-7700, host Linux 7.1.6, [Linux 6.1.155 guest](../../tests/kernel.sha256),
two vCPUs, ordinary pages, serial initramfs and tmpfs. Bloodboxer used
`intel-no-pmu` with two Blood threads. Firecracker used its default CPU
profile with SMT disabled. Each configuration ran one warm-up and eight
measured boots in rotating order. All guests populated 64 MiB before
the base save. Tracked runs took an initial delta without resuming to
clear any outstanding boot marks, then a delta after each operation.
Untracked runs took full snapshots at the same guest milestones.
These are warm, memory-backed file timings. They exclude pause, resume,
disk cloning, network storage and crash recovery.

## Correctness

An [independent decoder](../../scripts/test-dirty.py) reconstructed the
chain and compared every RAM byte with a full save of the same paused
guest. Both a single-vCPU 256 MiB initramfs and a four-vCPU 4 GiB
ext4 guest passed. The latter exercised RAM above the MMIO gap and a
private copy of the root disk. Tests covered a state file collision
after collecting dirty pages, retry after further guest activity,
zero overwrites, independent clones, invalid chain order, wrong base,
truncated layers and the 64-layer limit. A full two-vCPU snapshot from the
[previous build loaded on this build](old-new.json). A [new full snapshot
also loaded on the previous build](new-old.json). These checks cover one
host and CPU profile.

## Reproduce

Build the [SMP fixture](../intel-smp/README.md#verification-and-reproduction)
with `./scripts/prepare-milestones.sh`. Run from `build/boot-fixture`
on an isolated Intel KVM host with Firecracker v1.19.0, Python 3, tar,
e2fsprogs and enough space for several RAM images. Use tmpfs for the
temporary directory to match these runs.

```sh
./scripts/test-dirty.py --vcpus 1
./scripts/test-dirty.py --vcpus 4 --memory-mib 4096 --disk
./scripts/benchmark-dirty.py --firecracker ./firecracker --memory-mib 1024 > dirty-1024.json
./scripts/benchmark-dirty.py --firecracker ./firecracker --memory-mib 256 > dirty-256.json
```

See the [API guide](../../docs/guide.md#incremental-snapshots) and
[format notes](../../docs/development.md#dirty-pages-and-private-restore).
