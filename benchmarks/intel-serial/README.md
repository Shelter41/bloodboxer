# Serial input on the vCPU thread

Bloodboxer’s median warm serial ping went from 204.07 to 155.61 µs.
Firecracker v1.19.0 measured 168.06 µs. The new build had lower serial
medians than Firecracker across all eight cases at both request rates.
These results apply to the serial command guest on one Intel host.

## What changed

The [Blood receiver](../../serial.blood) replaced a C reader thread, mutex
and condition variable. A Linux SIGIO notification interrupts KVM. The
[vCPU loop](../../linux.blood) reads at most 64 bytes into a fixed array
and decides when to assert or lower the shared RX/TX interrupt. A full
batch or another notification during a partial drain triggers a refill
when the guest consumes the last byte. A paused guest leaves new input
in the host pipe. This version also moves snapshot header validation,
file ownership, API deadlines and acknowledgement handling into Blood.
The comparison measures all these changes together.

## Test conditions

One dedicated Intel Core i7-7700 running Linux 7.1.6 hosted one guest at
a time during command timing. Each guest used one vCPU, 256 MiB and the
same Linux 6.1.155 minimal kernel. Bloodboxer used Blood 0.0.25 release
builds with the Intel PMU masked. Firecracker used its default CPU
profile. The [previous build](../intel-events/README.md) is a separate
control. The JSON summaries record binary and fixture hashes.

The [command runner](../../scripts/benchmark-commands.py) rotated binary
and case order across four boots per binary. Each case had ten warm-ups
per boot. Wall time runs from the host write to the complete verified
reply. All command tables report microseconds. Raw pairs record host and
guest durations in nanoseconds. Ping and compact true have no guest timer.

## Continuous serial commands

[Summary](serial-0.json) and [raw samples](serial-0-raw.json) cover 50
measured requests per case per boot on an initramfs guest with default
memory settings. The serial comparison uses the same guest and command
line across all three binaries.

| Request | Previous p50 | Bloodboxer p50 | Firecracker p50 | Previous p95 | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ping | 204.07 | 155.61 | 168.06 | 209.53 | 165.75 | 214.28 |
| Compact true | 530.31 | 480.00 | 506.45 | 545.24 | 506.39 | 549.29 |
| Timed true | 577.38 | 530.87 | 570.40 | 603.24 | 562.14 | 622.13 |
| uname -s | 731.70 | 686.31 | 747.30 | 755.09 | 721.49 | 817.60 |
| Full-text uname -s | 826.32 | 780.35 | 896.08 | 857.42 | 819.28 | 955.24 |
| Shell, 256-byte output | 2940.04 | 2893.10 | 3410.50 | 3011.61 | 3188.22 | 3503.58 |
| Shell running uname | 1060.27 | 1038.07 | 1133.69 | 1099.12 | 1071.85 | 1194.89 |
| Shell echo | 747.62 | 700.69 | 778.85 | 766.80 | 725.46 | 827.93 |

The median ping fell 23.7% from the prior build and 7.4% below Firecracker.
Timed true fell 8.1% from the prior build. The 256-byte reply improved
slightly at the median but took longer at p95 than the previous build.

## Serial commands after a 5 ms gap

The [spaced run](serial-5.json) repeated the same sample count with a 5 ms
sleep before each request, excluded from timing. [Raw pairs](serial-5-raw.json)
include all four boots.

| Request | Previous p50 | Bloodboxer p50 | Firecracker p50 | Previous p95 | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ping | 478.27 | 441.12 | 540.17 | 504.54 | 491.81 | 576.81 |
| Compact true | 1547.00 | 1509.32 | 1640.35 | 1639.62 | 1727.54 | 1723.75 |
| Timed true | 1676.34 | 1631.45 | 1821.58 | 1848.70 | 1969.48 | 1945.42 |
| uname -s | 2036.86 | 2002.54 | 2283.11 | 2284.98 | 2380.18 | 2549.77 |
| Full-text uname -s | 2288.03 | 2278.49 | 2569.10 | 2575.77 | 2675.67 | 2786.32 |
| Shell, 256-byte output | 7730.93 | 7981.49 | 9089.02 | 8539.61 | 9073.12 | 9975.21 |
| Shell running uname | 2762.41 | 2713.48 | 2986.78 | 3042.96 | 3322.71 | 3300.27 |
| Shell echo | 2044.10 | 2004.06 | 2289.49 | 2108.94 | 2222.11 | 2386.22 |

The new build had lower medians than the prior one in seven of eight
cases. The 256-byte reply regressed 3.2%. Seven p95s increased relative
to the previous build. The request rate matters, especially for commands
that start a process or write a larger reply.

## Disk-backed vsock commands

The [vsock run](vmlinux-mini-worker.json) used 100 measured requests per
case per boot, a private Ubuntu ext4 image and transparent huge pages.
[Raw samples](raw-commands.json) cover a separate workload. Comparing
these times directly with serial would mix transport and guest changes.

| Request | Previous p50 | Bloodboxer p50 | Firecracker p50 | Previous p95 | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: | ---: | ---: |
| Ping | 88.48 | 88.06 | 76.36 | 98.87 | 98.82 | 96.63 |
| Compact true | 376.39 | 374.18 | 358.64 | 403.22 | 404.09 | 392.88 |
| Timed true | 378.73 | 377.53 | 364.40 | 401.95 | 407.43 | 400.34 |
| uname -s | 457.84 | 455.68 | 417.06 | 480.02 | 481.68 | 483.33 |
| Full-text uname -s | 457.36 | 455.23 | 417.66 | 481.90 | 481.74 | 477.70 |
| Shell, 256-byte output | 478.36 | 474.11 | 436.26 | 502.19 | 505.67 | 494.99 |
| Shell running uname | 728.95 | 725.21 | 688.77 | 767.52 | 764.43 | 752.39 |
| Shell echo | 478.12 | 474.50 | 439.36 | 516.50 | 510.47 | 507.64 |
| Existing shell echo | 98.37 | 97.36 | 87.11 | 108.18 | 106.86 | 133.49 |

The serial improvement did not carry over to this path. Firecracker led
all nine vsock medians. The gap for ping was 11.70 µs. For the timed true
command the gap was 13.13 µs.

## Boot and snapshot medians

[Boot](boot.json) and [snapshot](snapshot.json) used a warm-up and 12
measured rounds for each condition on tmpfs with warm caches. Boot ends
at the initramfs marker. Full save starts after pause. API restore runs
from the load request on a ready socket to the first verified serial ping.
These tests exclude durable storage latency.

| Operation | Bloodboxer (ms) | Firecracker (ms) |
| --- | ---: | ---: |
| Boot | 51.21 | 48.93 |
| Boot with transparent huge pages | 44.45 | 37.41 |
| First Full save | 82.39 | 139.66 |
| First Full save with transparent huge pages | 18.13 | 69.00 |
| Repeated Full save, idle | 15.34 | 63.62 |
| Repeated Full save, 208 MiB fill | 76.51 | 74.08 |
| API restore of first save | 10.19 | 11.66 |

Bloodboxer used sparse RAM files. Dense output took 140.69 ms on first
save, close to Firecracker. As in [earlier measurements](../intel-sparse/README.md),
skipping zeros provides less benefit as the guest fills memory.

## Compatibility and reproduction

The [wake tests](../../scripts/test-wakeups.py) queued bursts of 1, 63,
64, 65, 128 and 257 serial bytes during pause and checked every response
after resume. Both VMMs also passed the four vsock cases. Bloodboxer
restored disk snapshots in both directions between the [new](disk-new.json)
and [previous](disk-old.json) writers. The version 1 state file stayed at
16,224 bytes on this host. The [disk test](../../scripts/test-snapshot.py)
left 65 bytes in the host pipe while saving. Only the original VM consumed
them on resume. Each VMM restored its own snapshot format.

Prepare the [milestone fixture](../intel-owners/README.md#reproduce) and
build the minimal kernel. From the fixture on a dedicated Intel x86-64
KVM host, run the following commands sequentially with a local Firecracker
v1.19.0 executable. Supply the previous Bloodboxer executable as
`./before` or omit the final argument to both benchmark scripts.

```sh
export BLOODBOXER_CPU=intel-no-pmu
./scripts/test-wakeups.py --kernel build/vmlinux-mini --firecracker ./firecracker
./scripts/benchmark-serial.sh ./firecracker results ./before
./scripts/benchmark-lifecycle.sh ./firecracker results ./before
```
