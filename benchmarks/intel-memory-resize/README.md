# Shrinking a running Linux VM

Bloodboxer grew a VM from 2 to 8 GiB, reduced it to 4 GiB and then
2 GiB, and grew it to 8 GiB again. The same worker kept running. During
the two shrink steps, the VMM's resident memory fell by **4.62 GiB**.
The median combined time spent waiting for both shrink requests was
**2.51 s** for Bloodboxer and **3.80 s** for the Firecracker comparison.

## Measurements

Medians from [three fresh boots per VMM](paired.json), alternating order.
The same Intel Core i7-7700 ran Linux 7.1.6 with two guest vCPUs, a Linux
6.1.155 guest, 2 GiB boot RAM and a 14 GiB virtio-mem pool. Both guests
used `memhp_default_state=online_movable` with no swap. Bloodboxer used
Blood 0.0.25, the native host CPU profile and two Blood threads.

| Total RAM | Bloodboxer | Patched Firecracker v1.19.0 |
| --- | ---: | ---: |
| Grow 2 → 8 GiB | 119 ms | 142 ms |
| Shrink 8 → 4 GiB | 440 ms | 941 ms |
| Shrink 4 → 2 GiB | 2,088 ms | 2,849 ms |
| Regrow 2 → 8 GiB | 72 ms | 115 ms |
| Drop in VMM RSS across both shrink steps | 4.62 GiB | 4.62 GiB |

The [reference build](../intel-hotplug/README.md#comparison) moves
Firecracker's pool to 384 GiB to fit the host's 39-bit physical address
space. It uses the GNU target, thin LTO and an empty seccomp policy.
These results compare the two builds on this host only. The VMM binary
is the same one used in the [snapshot tests](../intel-hotplug-snapshots/README.md).
The new client uses the existing HTTP operations on both VMMs.

The timer starts before reading boot and pool sizes and ends when the
device reports the requested capacity, with 5 ms polling sleeps. The
combined shrink number is the median of each run's two durations added
together. Guest checks and allocations are outside the timers. The test
checks the worker PID and advancing counter and waits for Linux capacity
after each change. Both VMMs reported 8,135, 4,039, 1,991 and 8,135 MiB
of Linux `MemTotal` across the four steps.

The guest first writes one byte per 4 KiB page in a 6 GiB allocation.
It discards the temporary portion and retains 1,408 MiB, which it verifies
after each reduction. After regrowth it fills and checks all 6 GiB again.
The RSS measurement sums `smaps_rollup` for the VMM and its direct children
after the guest discards the temporary allocation and again at the boot
floor. Reserved capacity and resident pages differ. Bloodboxer's median
RSS went from 6.18 GiB to 1.55 GiB. Shrinking by 6 GiB did not imply
6 GiB of newly free physical memory.

## When the guest is busy

In a [separate pressure test](pressure.json) both VMMs received a 4 GiB
target while the guest still held 6 GiB. After a one-second wait,
Bloodboxer reported 7,552 MiB plugged in total and Firecracker reported
7,680 MiB. The client returned exit code 3 on both, leaving the request
active. The guest verified all its data, dropped temporary pages and
reached the target without a second PATCH. It then shrank to the boot
floor and grew again. In this case the timer for the 4 GiB step only
covers the remaining wait after the drop. It excludes the first request
and workload, so it is unsuitable for a performance comparison.

Linux can retain memory indefinitely. Select the [boot floor and guest
onlining policy](../../docs/guide.md#resize-guest-memory-live) before
starting the VM. A separate [snapshot check](../../scripts/test-hotplug-snapshot.py)
issued a shrink while paused, waited after resume, saved a delta at the
floor, restored it and grew again on Intel with native and portable-v2
profiles.

## Reproduce

Run `./scripts/prepare-hotplug.sh` and prepare a [reference build](../intel-hotplug/README.md#reproduce).
On an isolated x86-64 KVM host with Python 3, readable process memory
statistics and sufficient free RAM, run from `build/boot-fixture`.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/test-memory-resize.py --firecracker ./firecracker-384 --runs 3 >paired.json
./scripts/test-memory-resize.py --firecracker ./firecracker-384 --pressure >pressure.json
./scripts/test-hotplug-snapshot.py --check
BLOODBOXER_CPU=portable-v2 BLOODBOXER_TSC_KHZ=3600000 ./scripts/test-hotplug-snapshot.py --check
```
