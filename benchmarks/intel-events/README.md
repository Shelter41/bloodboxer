# Vsock wakeups on Intel KVM

The new Blood event loop reduced redundant host reads. **Warm ping latency
was essentially unchanged** at 86.86 µs versus 86.87 µs before. Firecracker
v1.19.0 measured 70.15 µs in the same run.

The baseline is the [previous Bloodboxer build](../intel-owners/README.md).
All three binaries ran on one dedicated Intel Core i7-7700 with Linux 7.1.6,
a Linux 6.1.155 minimal guest, one vCPU and 256 MiB. Bloodboxer used Blood
0.0.25 release builds and the Intel profile with the PMU masked. Firecracker
used its default CPU profile. The kernel, launch arguments and guest files
matched within each workload. The JSON files record binary and fixture hashes.

## Continuous disk-backed commands

[Results](vmlinux-mini-worker.json) and [raw timing pairs](raw-commands.json)
cover four boots per binary, each with a private writable Ubuntu ext4 image
and transparent huge pages requested. The test rotated binary order and
command order. Each case had 10 warm-ups and 100 measured requests per boot
on one persistent virtio-vsock connection. Latencies are host round trips
in microseconds. The first three numeric columns show medians.
The table shows six of the nine cases in the results file.

| Request | Previous | Bloodboxer | Firecracker | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ping | 86.87 | 86.86 | 70.15 | 94.97 | 109.43 |
| Existing shell echo | 95.18 | 94.74 | 85.76 | 104.15 | 128.47 |
| /bin/true | 376.02 | 373.83 | 363.12 | 400.35 | 414.77 |
| /bin/uname -s | 450.98 | 450.90 | 424.58 | 472.57 | 489.42 |
| New shell echo | 471.42 | 468.32 | 444.30 | 497.65 | 517.64 |
| New shell running uname | 719.38 | 716.71 | 689.61 | 748.25 | 779.51 |

All nine warm request medians stayed within 1% of the previous build.
Firecracker had lower medians in all nine cases, including a 16.71 µs
lead for ping. Bloodboxer had lower p95s in all nine cases in this run.
Tail timings varied across runs on this host.

The [guest agent](../../tests/command-init.c) also timed command execution.
For each request, subtracting this interval from the host round trip leaves
transport, guest and host scheduling outside the timer, and measurement
overhead. The medians below use the same nearest-rank calculation as the
wall timings. Medians of paired differences need not add up to the median
round trip.

| Warm request | Bloodboxer guest (µs) | Firecracker guest (µs) | Bloodboxer remainder (µs) | Firecracker remainder (µs) |
| --- | ---: | ---: | ---: | ---: |
| /bin/true | 281.41 | 281.98 | 93.44 | 75.66 |
| /bin/uname -s | 359.06 | 335.73 | 91.04 | 84.78 |
| Existing shell echo | 6.58 | 6.88 | 88.20 | 78.40 |

For `true`, the guest intervals were within a microsecond. For `uname`, the
guest interval was 23.33 µs longer on Bloodboxer. Optimizing the transport
alone is unlikely to close every gap. The timers cannot attribute a cost
to either implementation language.

## Commands after a 5 ms gap

The [spaced run](idle.json) used the same guest with a 5 ms delay before
each command, outside timing. The host measured 40 samples per case on each
of three boots after warm-up. [Raw timing pairs](raw-idle.json) record
host wall time and guest duration in nanoseconds. Table values are in
microseconds.

| Request | Previous | Bloodboxer | Firecracker | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ping | 374.53 | 377.21 | 524.27 | 453.88 | 604.48 |
| Existing shell echo | 417.23 | 426.65 | 558.95 | 507.90 | 638.08 |
| /bin/true | 1464.42 | 1535.21 | 1566.23 | 1713.67 | 1782.91 |
| /bin/uname -s | 1643.97 | 1689.86 | 1688.34 | 1904.58 | 1962.68 |
| New shell echo | 1682.08 | 1682.54 | 1653.29 | 1999.70 | 1994.20 |
| New shell running uname | 2513.85 | 2548.21 | 2476.36 | 2944.11 | 2900.32 |

Both Bloodboxer builds answered spaced pings faster than Firecracker.
That advantage predates the event loop change. With a 5 ms gap, `true` took
4.8% longer on the new build than on the previous one. The new build was
still 2.0% faster than Firecracker on that case. Other commands were mixed.
The sample covers one host and only three boots per binary.

## What changed

The [Blood event loop](../../linux.blood) handles the start acknowledgement,
pause, vsock receive, TAP receive and disk rescan. Linux still wakes the
vCPU with signals. The C adapter reports the pending sources as bits.
[Blood](../../events.blood) drains each batch before the next KVM entry,
with pause first. A pending receive survives pause and a lack of queue
slots or credit. The device I/O layer carries the per-VM stream and TAP
descriptors. A guest MMIO exit is decoded once.

The [vsock handler](../../vsock.blood) probes the backend at connection time
and drains it through EAGAIN when signaled. It requests refill notifications
when it runs out of RX buffers and suppresses them while buffers remain
available. The single stopped vCPU makes the check and rearm safe here.
A multi-vCPU backend would need synchronization and a producer recheck.

## Tracing the wakeup path

Each [trace](trace.json) records 256 extra pings after warm-up on each of
three independent boots per VMM. Linux tracefs was restricted to the
VMM's thread IDs. Tracing stopped before the latency samples. Totals for
768 pings per binary follow.

| Event | Prior Bloodboxer | Bloodboxer | Firecracker |
| --- | ---: | ---: | ---: |
| KVM returns to userspace | 3,130 | 3,106 | 3,074 |
| MMIO exits to userspace | 2,362 | 2,338 | 3,074 |
| Interrupted runs | 768 | 768 | 0 |
| Guest RX kicks | 12 | 0 | 0 |
| Guest TX kicks | 768 | 768 | 769 |
| recvfrom calls | 2,316 | 1,536 | 0 |
| rt_sigtimedwait calls | 768 | 768 | 0 |

Bloodboxer eliminated 780 recvfrom calls (34%) but saved only 24 KVM
returns. It still interrupts the vCPU once per ping. Firecracker uses
different I/O primitives. A zero in a syscall row only means that specific
syscall was absent. These counts do not isolate time in the guest, the
host scheduler or the VMM. Firecracker's MMIO exit count also illustrates
why counting just one exit type can mislead.

## Lifecycle and correctness

[Boot](boot.json) and [snapshot](snapshot.json) timings use the same
[fixtures and timing boundaries](../intel-owners/README.md) as the previous
comparison. The following medians cover 12 measured rounds after a warm-up.
Boot measures process launch to an initramfs marker. The snapshot timer
starts with an already paused guest. The restore timer runs from the API
load request to a verified serial ping. Files were on tmpfs with warm host
caches, so these figures do not measure durable storage latency.

| Operation | Bloodboxer (ms) | Firecracker (ms) |
| --- | ---: | ---: |
| Boot to userspace | 52.43 | 48.88 |
| Boot with transparent huge pages requested | 41.61 | 37.35 |
| First Full save | 82.63 | 140.41 |
| First Full save with transparent huge pages requested | 18.05 | 68.66 |
| Repeated Full save, idle guest | 15.56 | 64.12 |
| Repeated Full save, 208 MiB guest fill | 77.50 | 74.93 |
| API restore of first save | 8.01 | 12.03 |

Bloodboxer used the existing sparse writer. The first snapshot allocated
25.91 MiB of RAM file storage versus Firecracker's 256 MiB. Snapshot savings
diminish as the guest fills memory. These tests check that the event loop
continues to support pause and resume. The previous build restored a
[new disk snapshot](disk-new.json) and the current build restored an
[older one](disk-old.json).

[Queue wraparound](wrap.json) passed 65,537 consecutive ping round trips on
each binary before the measured commands. Both direct and API TAP boots
passed 256 UDP exchanges in an isolated namespace. The Linux simulator
checked all 15 nonempty combinations of the four blocked wake signals.

The [pause and resume test](../../scripts/test-wakeups.py) queued 1, 8,
128 and 4,097 bytes while the guest was stopped. The previous Bloodboxer
build disconnected on the largest burst. It read up to 4 KiB from the
stream before accounting for the actual size of the guest's writable
descriptor chain. The new handler reserves the header and caps each read
to the remaining capacity. Both the new build and Firecracker returned
every reply after resume and ran `uname` on the same connection.

## Reproduce

Prepare the [lifecycle fixture](../intel-owners/README.md#reproduce)
and build the mini kernel as described there. On a dedicated Intel KVM
host, run the commands below from the fixture directory. Use a local
Firecracker v1.19.0 executable and the earlier Bloodboxer binary identified
in the JSON files. Omit the baseline arguments to compare the current
binary and Firecracker alone. The trace run requires permission to create a
tracefs instance with KVM and raw syscall events enabled.

```sh
export BLOODBOXER_CPU=intel-no-pmu
./scripts/benchmark-lifecycle.sh ./firecracker results ./before
./scripts/test-wakeups.py --kernel build/vmlinux-mini --firecracker ./firecracker
./scripts/benchmark-commands.py --transport vsock --disk --thp \
    --kernel build/vmlinux-mini --firecracker ./firecracker --baseline ./before \
    --worker --idle-ms 5 --boots 3 --count 40 --raw results/raw-idle.json > results/idle.json
./scripts/benchmark-commands.py --transport vsock --disk --thp \
    --kernel build/vmlinux-mini --firecracker ./firecracker --baseline ./before \
    --worker --trace-pings 256 --boots 3 --count 20 > results/trace.json
./scripts/benchmark-commands.py --transport vsock --disk --thp \
    --kernel build/vmlinux-mini --firecracker ./firecracker --baseline ./before \
    --wrap-test --boots 1 --count 10 > results/wrap.json
```
