# Benchmark highlights

Selected comparisons with Firecracker v1.19.0. They come
from different builds, guests and workloads, so compare VMMs within a
section and not across sections. The [full index](README.md) lists every
report with raw samples.

## Activation, snapshots and hibernation

[Activation and snapshot results](intel-latency/README.md)
compare Bloodboxer, the previous build and Firecracker v1.19.0 on the
same Intel i7-7700 with RAM-backed storage. At 50 prepared guests the
batched client reached a first verified command in **86.19 ms** median,
versus 85.04 ms on the previous build with the same staged helper and
100.41 ms on Firecracker. Preparing the jails took another 1.26 seconds
per guest at the median, outside the activation timer.

On a separate 1 GiB guest, the new synchronous Full writer took **39.57 ms**
versus 325.40 ms previously. Firecracker's directly restorable first Diff
took **37.09 ms**. The chart uses synchronous saves for completion and
Bloodboxer's optional asynchronous writer for interruption. Its base save
interrupted the guest for **11.23 ms** and finished in **57.46 ms**.

![First verified commands, synchronous save time and guest interruption compared with Firecracker's tracked first Diff](../.github/assets/intel-latency.png)

[Hibernation on Intel KVM](intel-hibernate/README.md) reduced
process PSS from **107.17 MiB to 1.22 MiB** for a guest holding 64 MiB
of extra data. Wake through the first verified command took **34.71 ms**
at the median versus 37.74 ms for a scripted Firecracker restore.
The snapshot itself used 97.07 MiB on RAM-backed storage, outside PSS.

The [original isolated cloning tests](intel-isolated/README.md)
also cover cold launches and repeated commands at up to 100 guests.

See the [initial seccomp comparison](intel-security/README.md)
for the previous launcher. The older results below predate built-in filters.

The [Linux rewrite](intel-linux/README.md) kept the median
warm `/bin/true` round trip at **445 µs** on one vCPU with vsock and an
initramfs. Firecracker v1.19.0 measured 437 µs. At p99 the rewrite took
479 µs, the previous build took 483 µs and Firecracker took 523 µs.
The earlier experiments below use different guests and workloads.

[Copy-on-write Ubuntu disks](intel-cow/README.md) took **3.91 ms**
to create individually, compared with 90.13 ms for a regular copy on the
same RAM-backed XFS test volume. With 50 networked guests restoring together,
the median time from disk creation through the first command and synced
write was **197.29 ms** on Bloodboxer and **232.23 ms** on Firecracker.
Both used reflinks. Each clone used 84 KiB of private file data after shutdown.

![Time from VMM launch to the first network command reply for 1, 10 and 25 simultaneous restores](../.github/assets/intel-clones.png)

With 25 [networked clones](intel-clones/README.md) starting together,
the median time from VMM launch to first command reply was **51.33 ms**
for Bloodboxer and **72.29 ms** for Firecracker. Each guest fetched fresh
metadata before running a fixed executable. Firecracker ran the command
itself slightly faster. These results cover a warm template on one Intel host.

In the [CPU burst tests](intel-cpu/README.md), a busy four-vCPU
VM borrowed two extra CPUs on an otherwise idle host. Its warm command
p95 fell from **54.69 to 14.91 ms**, close to Firecracker's 14.94 ms
with the same policy. With nine busy neighbors, restricting the background
group increased p95 for a separate interactive VM. Bursting stays opt-in.

In the [CPU budget and density tests](intel-density/README.md),
a busy guest with a two-CPU quota ran `/bin/true` at **9.93 ms p95** with
automatic sizing, down from 206.62 ms with all eight CPUs online.
Firecracker with two online measured 9.92 ms. At eight concurrent VMs,
automatic sizing increased latency for a quiet neighbour.

With eight vCPUs, [batching CPU exits](intel-scheduling/README.md)
cut median serial ping from **213 to 149 µs**. Firecracker measured 165 µs
and ran `/bin/true` faster over serial. Over vsock, the same command took
1.54 ms on Bloodboxer and 1.56 ms on Firecracker. Results varied across boots.

With eight busy vCPUs, Linux sometimes charged paused time to the guest
agent. [Freezing the guest clock](../docs/guide.md#guest-time-while-paused)
cut the slowest first reply after resume from **189.2 to 28.2 ms** in
[24 trials](intel-resume/README.md). The median fell from
12.94 to 10.51 ms. Firecracker measured 11.83 ms with a 94.9 ms maximum.

The earlier [memory comparison](intel-memory/README.md) covers six
sizes from 256 MiB to 16 GiB on one Intel Core i7-7700. At **16 GiB**,
Bloodboxer saved a mostly idle VM in **84.3% less time**. Firecracker
restored it faster and led warm commands.

| Median at 16 GiB | Bloodboxer | Firecracker v1.19.0 |
| --- | ---: | ---: |
| Launch to disk-backed agent ready | 101.25 ms | 100.19 ms |
| Warm `/bin/true` over vsock | 375.11 µs | 365.17 µs |
| First full snapshot | 675.83 ms | 4,304.59 ms |
| Restore request to first serial reply | 13.23 ms | 10.39 ms |

Both VMMs requested transparent huge pages. The snapshot tests used
RAM-backed storage and a separate serial guest. Bloodboxer's sparse file
occupied 251 MiB. Savings depend on how much guest memory contains data.

The charts below show selected workloads from earlier builds where
Bloodboxer had lower median latency than Firecracker v1.19.0. Both VMMs
ran on an Intel Core i7-7700 with Linux 7.1.6, one vCPU, 256 MiB of RAM
and a Linux 6.1.155 guest. Bloodboxer used its Intel no-PMU profile.
Firecracker used its default CPU settings.

## Snapshot interruption

[Asynchronous saves](../docs/guide.md#asynchronous-snapshots) let a paused VM
resume while a writer saves its frozen memory. With two vCPUs and 1 GiB
of RAM, the guest replied **10.23 ms** after the pause request. Publication
took **56.82 ms** from the save request. A 64 MiB delta interrupted the
guest for less time but took longer to finish than a synchronous delta.
See the [comparison and recovery tests](intel-persist/README.md).

![Guest interruption and save completion for both Bloodboxer modes and Firecracker](../.github/assets/intel-persist.png)

## First command after restore

With a 1 GiB guest and the RAM file evicted from the host page cache,
[working set prefetch](intel-prefetch/README.md) cut the
median time from load request to completed `/bin/true` from **24.57 ms
to 20.02 ms**. Firecracker measured 25.35 ms. The same profile option
slowed warm 1 GiB restores, so demand paging remains the default.
Tests used RAM-backed storage.

## Incremental snapshots

![Incremental saves on a 1 GiB guest took 0.72 ms after one ping and 19.77 ms after rewriting 64 MiB.](../.github/assets/intel-dirty.png)

After one ping, [saving only changed pages](intel-dirty/README.md)
cut Bloodboxer's median save from **57.56 ms to 0.72 ms**. Firecracker's
incremental save took **1.09 ms**. Tracking is opt-in. It raised the guest's
64 MiB rewrite time from 2.04 to 5.01 ms. Bloodboxer loaded four deltas
directly and replied in 12.32 ms. Firecracker replied in 10.26 ms after
a separate merge. These measurements used tmpfs.

## Earlier Full snapshots and restore

These historical runs use Firecracker Full. For fresh guests also see
the [tracked first Diff comparison](intel-latency/README.md).

![An idle guest's repeated full snapshot took 15.01 ms on Bloodboxer and 64.31 ms on Firecracker. The chart also compares first saves and API restore.](../.github/assets/intel-snapshots.png)

Bloodboxer skips zero pages and writes long runs of populated pages
directly from paused RAM. **Repeated saves took 76.7% less time than
Firecracker when idle and 6.5% less with 208 MiB of nonzero data.**
The fill pattern favors the fast path. These tests used RAM-backed
storage with warm caches. Save timing starts after pause. Restore
timing runs from the API request to the first verified ping.

## Guest requests

![With 5 ms between requests, vsock ping took 26.8% less time and persistent shell echo took 25.2% less time on Bloodboxer. A continuous 256-byte serial reply took 15.2% less time.](../.github/assets/intel-round-trips.png)

The host measured each request through the complete reply, excluding the
5 ms gap. The echo test reused a running shell. With continuous vsock
traffic, Firecracker led all nine medians against Bloodboxer's default
signal delivery. The [experimental Blood worker](../docs/guide.md#experimental-vsock-notifications)
reduced continuous ping latency but increased CPU use and p95 latency.

<details>
<summary>Exact medians and time saved relative to Firecracker</summary>

| Workload | Bloodboxer | Firecracker v1.19.0 | Time saved |
| --- | ---: | ---: | ---: |
| Repeat full snapshot, idle guest | **15.01 ms** | 64.31 ms | 76.7% |
| Repeat full snapshot, 208 MiB fill | **69.69 ms** | 74.51 ms | 6.5% |
| First full snapshot, transparent huge pages | **17.47 ms** | 67.49 ms | 74.1% |
| First full snapshot, default pages | **81.97 ms** | 140.45 ms | 41.6% |
| API restore to first ping, default pages | **10.57 ms** | 11.48 ms | 8.0% |
| Vsock ping, 5 ms gap | **377.80 µs** | 516.00 µs | 26.8% |
| Vsock shell echo, persistent shell, 5 ms gap | **415.12 µs** | 555.21 µs | 25.2% |
| Serial shell output, 256 bytes | **2893.10 µs** | 3410.50 µs | 15.2% |

</details>

The [machine profile comparison](intel-machine/README.md) covers snapshots,
vsock, startup and CPU time. The minimal machine cut startup exits by 7%
without improving median time to readiness. The compatible machine remains
the default. The [serial measurements](intel-serial/README.md)
come from an earlier build. See [all reports](README.md) for raw
samples, hashes and reproduction steps. Regenerate the charts with
[uv](https://docs.astral.sh/uv/) and `./scripts/plot-benchmarks.py`.
