# Four VMs sharing a host memory budget

Four 512 MiB guests started with 128 MiB of overhead budgeted per VM.
Each could grow to 1 GiB. With a 3,072 MiB host budget, Bloodboxer had
512 MiB left for bursts. It admitted two 256 MiB increases, held the
other two at their boot size, then transferred capacity as the first pair
went idle. The maximum combined charge observed was 3,072 MiB. All four
workloads completed and verified their retained data.

![Guest capacity under load and host PSS after release](../../.github/assets/intel-pool.png)

## Admission and handoff

Medians from [three rounds per configuration](paired.json) with free-page
reporting disabled. Guest capacity is the sum of boot and plugged memory
across the four VMs, excluding overhead. Host PSS is the sum of process
proportional set sizes, including Bloodboxer's supervisors.

| Configuration | Guest capacity at load (MiB) | Load (ms) | Resize after release (ms) | Loaded PSS (MiB) |
| --- | ---: | ---: | ---: | ---: |
| Bloodboxer pool | 2,560 | 426.2 | 2,905 | 1,853.4 |
| Bloodboxer local | 3,072 | 433.3 | 2,828 | 1,861.2 |
| Earlier Bloodboxer local | 3,072 | 431.4 | 2,848 | 1,861.3 |
| Firecracker fixed | 4,096 | 427.1 | — | 1,883.0 |

All four guests first touched 64 MiB each. Load time covers concurrent
growth to 416 MiB per workload and the last serial reply. The harness
then waited for the expected device sizes and sampled PSS. Only the
pooled case waited for two blocked growth reports. The first pair
dropped back to 64 MiB each. The resize timer covers the interval after
both release replies until that pair returned to 512 MiB and the other
pair reached 768 MiB. Local autoscalers had already grown all four VMs.
Fixed Firecracker guests had no resize phase.

A local autoscaler on every VM would have committed 3,584 MiB with the
same overhead allowance. The shared budget saved 512 MiB of commitments.
The workload fit inside boot RAM even without a burst. This test does
not establish how many clients a production host can serve or guarantee
that allocations above the minimum succeed under contention.

## Physical memory after release

The second pair then dropped to 64 MiB each. Compare the same point
three seconds later, with and without [free-page reporting](../intel-reclaim/README.md).
The [second series](combined.json) enabled reporting on all four
configurations and also sampled after another four seconds.

| Configuration | Off, 3 s (MiB) | On, 3 s (MiB) | On, 7 s (MiB) |
| --- | ---: | ---: | ---: |
| Bloodboxer pool | 1,861.5 | 560.1 | 452.0 |
| Bloodboxer local | 1,861.2 | 668.0 | 452.0 |
| Earlier Bloodboxer local | 1,861.2 | 664.0 | 452.0 |
| Firecracker fixed | 1,883.0 | 915.7 | 675.7 |

The budget controls promised capacity. Most touched pages in this test
were in boot RAM. Unplugging extra blocks alone left those pages resident.
Reporting let the host discard unused boot pages too. Linux decides when
to report them. The 3 s sample can catch different stages of reclamation.
With reporting enabled, the pooled and local Bloodboxer runs both
reached 452 MiB after seven seconds. The lasting difference here was
the cap on commitments. Firecracker kept a larger guest footprint.
The first pair of Bloodboxer guests had additional idle time while
the harness waited for resizing before releasing the second pair.
These different capacities and timelines prevent isolating a VMM
speed advantage. Process PSS excludes kernel and page-cache costs
outside these mappings.

## Setup and checks

Intel Core i7-7700, Linux 7.1.6, Linux 6.1.155 guest, one vCPU per VM,
Blood 0.0.25, two Blood threads per process. Every case used the same
kernel, initramfs, reporter and command line. Bloodboxer used 512 MiB
boot RAM plus 512 MiB of virtio-mem and a one-second autoscaling delay.
The earlier control is the [free-page reporting build](../intel-reclaim/paired.json).
The unmodified Firecracker v1.19.0 control used a fixed 1 GiB per VM,
matching the ceiling. It has no equivalent built-in shared pool. The run
order reversed between rounds. Both JSON files include all binary and
fixture hashes.

The separate [contention test](../../scripts/test-memory-pool.py) races
two paused VMs ten times, checks pending growth and delayed shrink,
rejects launches and restores beyond the limit, kills a supervisor,
readmits a saved VM, and checks host headroom and floor reservations.
A second case uses a 30 s idle delay with only one 256 MiB burst
available. A waiting peer received the burst in about 3 s as the idle
guest returned two 128 MiB steps. This is a functional check, not a
latency guarantee.

## Reproduce

Run `./scripts/prepare-memory-pool.sh` with Docker, curl and cpio.
Copy `build/boot-fixture/` to a dedicated Linux x86-64 KVM host with
a local temporary filesystem and visible cgroup v2. Place the reference
binaries beside Bloodboxer and run from that directory. Omit
`--baseline ./baseline` to skip the earlier build.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/test-kvm.sh --binary ./bloodboxer
./scripts/test-memory-pool.py
./scripts/benchmark-memory-pool.py --firecracker ./firecracker --baseline ./baseline >paired.json
./scripts/benchmark-memory-pool.py --firecracker ./firecracker --baseline ./baseline --reporting >combined.json
```

See the [guide](../../docs/guide.md#share-a-host-memory-budget) for
configuration, pressure behavior and sizing limits.
