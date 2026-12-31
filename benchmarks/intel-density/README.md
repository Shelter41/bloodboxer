# CPU budgets and VM density

When eight vCPUs competed for a two-CPU quota, bringing two online
at boot often improved both responsiveness and throughput. **The gain
depended on whether the host was throttling the VMs.** Firecracker with
the same guest CPU count showed a similar effect. At eight VMs the
automatic setting made the interactive guest slower on both VMMs.

[CPU selection](../../cpu_budget.blood) is opt-in. The [running guide](../../docs/guide.md#cpu-budgets-and-bursts)
covers boot sizing, guest CPU changes and temporary bursts.

## One interactive guest beside busy neighbours

![Command p95 falls with two online CPUs at four VMs but rises at eight. Background work converges as the host fills.](../../.github/assets/intel-density.png)

Each cell gives **p50 / p95 / p99** in milliseconds for `/bin/true` over
vsock. The guest running the command always had two vCPUs. Column labels
refer to the other guests only. At one VM all modes have the same guest
CPU count. The [raw sample](density.json) has 400 requests per cell.

| Total VMs | Bloodboxer auto | Bloodboxer 8 online | Firecracker 2 online | Firecracker 8 online |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 2.07 / 2.40 / 2.50 | 2.03 / 2.15 / 2.19 | 2.02 / 2.26 / 2.29 | 2.00 / 2.23 / 2.27 |
| 2 | 0.80 / 1.54 / 1.59 | 2.16 / 4.83 / 7.28 | 0.80 / 1.99 / 2.09 | 2.00 / 3.26 / 5.09 |
| 4 | 1.50 / 2.24 / 4.16 | 1.38 / 7.00 / 9.71 | 1.39 / 2.33 / 2.45 | 1.03 / 3.75 / 5.61 |
| 8 | 1.97 / 6.62 / 8.72 | 1.27 / 5.20 / 7.27 | 2.17 / 5.51 / 7.79 | 1.34 / 4.27 / 5.85 |
| 10 | 1.95 / 5.04 / 7.46 | 1.77 / 5.64 / 7.90 | 1.82 / 5.23 / 6.33 | 1.40 / 4.45 / 6.70 |

At four VMs, Bloodboxer's automatic setting reduced p95 by 68% and
raised median aggregate background throughput from 513 to 840 million
increments/s. Busy cgroups hit their quota in 100% of observed periods
with eight online CPUs and 30% with two. Firecracker with two online
CPUs reached 840 million increments/s and had a lower p99 than
Bloodboxer. The small p95 difference between them is within run-to-run
variation.

At eight VMs none of the busy cgroups reported throttling. Automatic
sizing raised Bloodboxer p95 from 5.20 to 6.62 ms. At ten VMs all four
modes delivered about 806–812 million increments/s. Firecracker with
eight online CPUs had the lowest p95 at both densities. A CPU quota is
an upper bound and does not tell us how much host time a VM will get
under contention.

With ten VMs idle, median per-process PSS was 52.1 MiB for Bloodboxer
auto and 53.5 MiB for matched Firecracker. Median idle CPU use was
0.18% and 0.03% of a logical CPU respectively. These are short samples
of small initramfs guests. One-VM command latency was higher than some
lightly loaded runs. We did not isolate host power or frequency effects.

## Commands inside a busy guest

The [second test](loaded.json) ran the command in the same VM as the
counter loops. It used the same two-CPU quota, eight configured vCPUs
and 100 measured commands per mode across four fresh boots.

| Mode | p50 (ms) | p95 (ms) | p99 (ms) | Million increments/s | Throttled periods |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bloodboxer auto | 5.93 | 9.93 | 9.99 | 440.7 | 37.5% |
| Bloodboxer 8 online | 89.31 | 206.62 | 295.63 | 70.4 | 100.0% |
| Firecracker 2 online | 5.92 | 9.92 | 9.95 | 444.0 | 41.2% |
| Firecracker 8 online | 88.42 | 176.41 | 182.76 | 69.6 | 100.0% |

Bloodboxer's p95 fell by **95.2%** with automatic sizing. For the
eight-online configuration, individual runs spanned 177–296 ms at p95.
At two online CPUs both VMMs delivered about 10 ms p95 and similar
counter throughput. Reducing the number of online CPUs also reduces
the number of workers contending inside the guest, so this test cannot
attribute the gain solely to host throttling. It does show why sizing
the guest to its quota matters for this workload.

The [lifecycle test](../../scripts/test-cpu-budget.py) checked nested and
fractional quotas, a restricted affinity mask and temporary bursts with
successful and failing commands. Both VMMs booted eight present CPUs
with two online, grew to four online, preserved four through a paused
snapshot restore and returned to two with working pinned counters.

## Method

The host was an Intel Core i7-7700 with four cores and eight hardware
threads running Linux 7.1.6 and KVM. Every guest booted the same
Linux 6.1.155 SMP kernel, 256 MiB of RAM and [initramfs agent](../../tests/command-init.c).
Both VMMs used their compatible devices. Bloodboxer had its Intel no-PMU
profile. Firecracker v1.19.0 had SMT disabled. All processes ran unpinned
apart from a separate affinity check.

Each VM, including its device threads, ran in a separate cgroup v2 leaf
with a budget of 200,000 µs per 100,000 µs period. The target VM in the
density test had two configured CPUs, both online. The other VMs had
eight configured CPUs. We tested the same Bloodboxer build with its
default eight online and with `BLOODBOXER_ONLINE_VCPUS=auto`. For
Firecracker we compared the default eight online with an explicit
`maxcpus=2` on the Linux command line. Bloodboxer's automatic policy
produces the same kernel option for this quota. The agent checked
present and available counts on each boot.

The [harness](../../scripts/benchmark-density.py) rotated the order of
four modes over four runs. Within a run, it added VMs at each size,
stopped the load before adding more and restarted the counters for each
measurement. The target stays up across sizes. A pinned process on each
busy online CPU increments a separate cache-line-aligned atomic counter.
The benchmark verifies every counter advances. It estimates aggregate
throughput by summing per-VM rates, using the midpoint of each counter
request as the sample time. Sequential counter reads bracket the command
window, so this is an estimate, especially when replies stall.

The timed operation is a fresh `/bin/true` process and its completion
message over a persistent vsock stream. We discarded ten warm-ups per
case and waited 10 ms **after** each request. Latency excludes that wait.
Percentiles use nearest ranks on pooled host wall times. This closed-loop
test does not measure a queue of concurrent requests. Four rotations on
one host cannot establish a capacity limit or predict other workloads.
The counter loop measures CPU work, not application throughput.

The JSON pairs in `true_ns` are host and guest nanoseconds. `cpu_stat`
contains cgroup deltas in guest order, target first. The idle samples use
a 500 ms interval with counters stopped. PSS covers the VMM process and
its mappings. Each raw report includes binary and fixture hashes.

## Reproduce

Build the [SMP fixture](../intel-smp/README.md#verification-and-reproduction)
with `./scripts/prepare-milestones.sh`. On an isolated Intel KVM host use
the resulting `build/boot-fixture` directory. Set `PARENT` to an empty
delegated cgroup with CPU enabled for children. The test needs eight
available logical CPUs, enough memory for ten VMs and permission to
create child groups and move its own processes. The harness never
changes parent limits. Avoid placing other workloads on this host.

```sh
./scripts/test-cpu-budget.py --parent "$PARENT" --firecracker ./firecracker
./scripts/benchmark-density.py --parent "$PARENT" --firecracker ./firecracker \
    --runs 4 --seconds 1 --count 100 > density.json
./scripts/benchmark-density.py --parent "$PARENT" --firecracker ./firecracker \
    --runs 4 --sizes 1 --loaded --seconds 0.25 --count 25 > loaded.json
./scripts/summarize-density.py density.json
./scripts/summarize-density.py loaded.json
```
