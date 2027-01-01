# Adaptive CPU budgets and persistent commands

On this eight-thread Intel host, an otherwise idle machine had enough
capacity to let a four-vCPU guest borrow two extra CPUs. **The guest
nearly doubled its work rate.** When nine background VMs competed for
CPU, cutting their cap made the interactive guest's p95 worse. Keep
[the controller](../../docs/guide.md#adaptive-host-cpu-budget) opt-in.

## One CPU-bound VM with spare host capacity

All four guest CPUs ran counter loops. The guest also executed
`/bin/true` over a warm vsock stream. The fixed budget was two CPUs.
The controller had a two-CPU base and permission to use up to four.
The difference measures the value of granting extra CPU time. A fixed
four-CPU allowance can grant the same capacity on an empty host.

| VMM | Policy | p50 ms | p95 ms | p99 ms | Million increments/s |
| --- | --- | ---: | ---: | ---: | ---: |
| Previous Bloodboxer | Fixed | 24.403 | 54.898 | 74.863 | 436.8 |
| Bloodboxer | Fixed | 24.664 | 54.694 | 74.707 | 437.8 |
| Bloodboxer | Burst | 6.947 | 14.912 | 14.955 | 864.4 |
| Firecracker | Fixed | 24.817 | 44.755 | 55.384 | 440.3 |
| Firecracker | Burst | 9.032 | 14.938 | 17.033 | 859.5 |

Bloodboxer with spare capacity cut p95 by 72.7% relative to the same build
at a fixed cap. Firecracker with the same controller was within 0.03 ms
at p95. [Raw timings and worker rates](spare.json) include 180 requests per
configuration across three boots.

## One interactive guest with nine busy neighbors

A separate two-vCPU VM ran the commands. Each background VM ran four
counter loops. Their common parent had an eight-CPU ceiling. The
controller changed its weight from 100 to 25 and lowered the ceiling
to 7.5 CPUs under load. The interactive guest stayed outside that group.

| VMM | Background policy | p50 ms | p95 ms | p99 ms | Million increments/s |
| --- | --- | ---: | ---: | ---: | ---: |
| Previous Bloodboxer | Fixed | 1.520 | 2.360 | 3.954 | 809.0 |
| Bloodboxer | Fixed | 1.381 | 3.116 | 4.759 | 807.0 |
| Bloodboxer | Adaptive | 1.561 | 4.291 | 6.173 | 799.3 |
| Firecracker | Fixed | 1.326 | 2.201 | 3.401 | 809.5 |
| Firecracker | Adaptive | 1.480 | 3.757 | 4.782 | 803.0 |

[360 samples per configuration](contention.json) include worker progress
and per-VM CPU accounting. Median time from the last worker startup
acknowledgement to observing the lower cap was 91 ms for Bloodboxer.
Recovery after the last stop took 567 ms. The controller had already
started sampling during worker startup. These timings exclude the time
spent starting and stopping workers.

A [single preliminary run](pilot.json) with a 6.5-CPU base and the
earlier unframed guest reduced Bloodboxer worker throughput from 811 to
674 million increments/s. With a 1 ms period instead of 10 ms a worker
failed to answer a progress query within 15 seconds during the second
round on the previous build with fixed limits. That run was aborted.
No latency percentiles from the incomplete comparison are included.

## Fifty resident VMs

Each VM had one vCPU, a one-CPU cap and its own persistent vsock stream.
The adaptive controller was off. We timed each reply from a common launch
time, including host dispatch, queueing and guest execution. One request
means a single active guest among 50, rotating between guests. At 50 we
sent one per guest simultaneously. At 200 we queued four per guest. The
fixed handler executes them serially within each VM.

| VMM | In flight | Channel | p50 ms | p95 ms | p99 ms | Commands/s |
| --- | ---: | --- | ---: | ---: | ---: | ---: |
| Previous Bloodboxer | 1 | legacy | 2.554 | 2.896 | 2.979 | 451 |
| Bloodboxer | 1 | legacy | 2.629 | 2.901 | 2.922 | 445 |
| Firecracker | 1 | legacy | 2.321 | 2.637 | 2.742 | 482 |
| Previous Bloodboxer | 1 | framed | 1.736 | 2.412 | 2.457 | 613 |
| Bloodboxer | 1 | framed | 1.436 | 2.614 | 2.660 | 620 |
| Firecracker | 1 | framed | 1.456 | 2.229 | 2.289 | 654 |
| Previous Bloodboxer | 50 | legacy | 4.717 | 7.946 | 8.204 | 6139 |
| Bloodboxer | 50 | legacy | 4.759 | 7.940 | 8.180 | 6132 |
| Firecracker | 50 | legacy | 6.875 | 8.338 | 8.632 | 5826 |
| Previous Bloodboxer | 50 | framed | 11.238 | 19.326 | 34.484 | 2527 |
| Bloodboxer | 50 | framed | 11.251 | 19.268 | 20.306 | 2509 |
| Firecracker | 50 | framed | 16.228 | 20.713 | 21.395 | 2368 |
| Previous Bloodboxer | 200 | framed | 14.647 | 25.729 | 27.477 | 7441 |
| Bloodboxer | 200 | framed | 14.695 | 25.630 | 27.261 | 7454 |
| Firecracker | 200 | framed | 19.987 | 27.428 | 28.690 | 7092 |

At 50 simultaneous requests the original Bloodboxer path took **4.76 ms**
at the median versus 6.88 ms on Firecracker. The previous build took
4.72 ms. The 2 ms target remains open. The [framed channel](../../scripts/command_channel.py)
supports overlapping requests but increased p95 from 7.94 to 19.27 ms
at this density. The guest's own median execution time also rose from
0.85 to 2.03 ms. The gap cannot be attributed entirely to host framing.
With four queued requests per guest, aggregate throughput reached
7,454 commands/s at the cost of higher individual latency.

[Raw waves](channel.json) include wall and guest times in nanoseconds.
Each case used a warm-up wave and 20 measured waves per boot. Commands/s
divides completions by the sum of wave durations, excluding the 5 ms gaps.
Within each boot the original protocol ran first, then framed calls,
then four-deep batches. That order and host power management may influence
the results. The median total idle CPU across all 50 VMs was 2.21% of one
logical CPU for Bloodboxer, 2.13% for the previous build and 2.10% for
Firecracker in three-second windows. There was no measured idle CPU win.

## Method and reproduction

Isolated Intel Core i7-7700, four physical cores and eight logical CPUs,
Linux 7.1.6, Linux 6.1.155 guest, 256 MiB per VM, KVM, no jail. The host
used its existing powersave governor. Bloodboxer used `intel-no-pmu`,
two Blood runtime threads and default signal notifications. The baseline
was [4d4a321](https://github.com/Shelter41/bloodboxer/commit/4d4a321451e96fde3351b8df8a3d669af4bf3d5b).
Firecracker v1.19.0 used its native default CPU profile. The same
Bloodboxer controller managed both VMMs in adaptive cases. Binary, guest
and kernel hashes are in the raw files.

The scripts rotate build order across three runs. Latencies pool all
requests, with the median and nearest-rank p95 and p99. Work rate is
the median of each run's summed worker rates. The CPU tests used a 10 ms
quota period and spaced commands through the sample window. The workloads
use synthetic counters and a small executable. Results depend on CPU
frequency, workload mix, cgroup hierarchy and host scheduling.

Build the command fixture with `./scripts/prepare-commands.sh` and stage
`build/boot-fixture` on an isolated Linux KVM host. Set `BASELINE` and
`FIRECRACKER` to the comparison executables and `PARENT` to a delegated
cgroup v2 directory with the CPU controller enabled for children. Allow
capacity for 50 VMs. From the fixture directory run

```sh
set -- --binary ./bloodboxer --baseline "$BASELINE" --firecracker "$FIRECRACKER" --parent "$PARENT"
./scripts/test-burst.py --binary ./bloodboxer --parent "$PARENT"
./scripts/test-wakeups.py --channel --firecracker "$FIRECRACKER"
./scripts/benchmark-burst.py "$@" --spare --base 200 --count 60 > spare.json
./scripts/benchmark-burst.py "$@" --base 750 --count 120 > contention.json
./scripts/benchmark-channel.py "$@" --vms 50 --count 20 > channel.json
./scripts/summarize-cpu.py spare.json contention.json channel.json
```
