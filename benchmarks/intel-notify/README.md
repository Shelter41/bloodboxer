# Intel KVM vsock notifications

**Keep signal delivery as the default.** On this host the Blood worker
reduced median ping latency by 18% under continuous load. Its p95 rose
from 96.36 to 110.77 µs. With 5 ms between requests, all nine medians
were slower with the worker. Switching only the interrupt to IRQFD
didn't improve the median ping in either workload.

The worker and Firecracker were close on continuous traffic. Per-boot
ping medians ranged from 68.89 to 72.35 µs for the worker and 66.36 to
98.26 µs for Firecracker. The 0.69 µs difference in pooled medians is
too small to call a winner. These results cover a single host and one
outstanding request on a single guest-initiated connection.

## Test setup

Intel Core i7-7700, Linux 7.1.6, KVM, one vCPU, 256 MiB RAM, Linux
6.1.155 guest and Ubuntu ext4 root disk. Each launch got a fresh copy
of the same disk. Both VMMs requested transparent huge pages. There
was no CPU pinning. Bloodboxer used the Intel no-PMU profile and
`BLOOD_THREADS=2`. Firecracker v1.19.0 used its default CPU settings.

- **Previous** is the build from the [serial comparison](../intel-serial/README.md).
- **Signal** uses SIGIO, vCPU queue processing and KVM_IRQ_LINE.
- **IRQ only** keeps SIGIO and switches to KVM_IRQFD.
- **Worker** uses a [Blood task](../../notify.blood) to poll the socket
  and transmit queue via KVM_IOEVENTFD, with KVM_IRQFD for delivery.
  Receive queue refills and control registers stay on the vCPU.

The three current modes use the same Blood 0.0.25 release binary.
The executable grew from 469,480 to 756,200 bytes, including the task
runtime. Each summary includes SHA-256 hashes for the binaries and fixtures.

## Command latency

Each cell gives **p50 / p95 in µs**, from the host write through the
complete validated response. The harness rotates launch order across
five boots per variant and rotates case order within a boot. It discards
ten warm-ups per case per boot, then pools the remaining samples.
Raw pairs are host and guest elapsed nanoseconds. A one-byte response
carries no guest timing. The `worker_echo` case uses a persistent guest
process on every VMM. It is independent of the host notification worker.

### Continuous

80 samples per case per boot, 400 per cell.
[Summary](warm.json) · [Raw samples](raw-warm.json)

| Case | Previous | Signal | IRQ only | Worker | Firecracker |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ping` | 87.58 / 95.29 | 87.84 / 96.36 | 95.77 / 103.22 | 71.98 / 110.77 | 71.29 / 114.56 |
| `true_short` | 373.51 / 408.84 | 374.35 / 400.42 | 380.66 / 406.20 | 359.73 / 389.22 | 367.45 / 416.17 |
| `true` | 375.38 / 399.16 | 376.26 / 403.96 | 377.55 / 403.16 | 360.24 / 391.11 | 366.51 / 420.13 |
| `uname` | 453.51 / 484.58 | 455.14 / 486.48 | 471.43 / 496.04 | 434.72 / 460.24 | 432.97 / 502.66 |
| `uname_text` | 452.66 / 482.06 | 454.89 / 480.31 | 472.02 / 493.78 | 439.12 / 483.94 | 424.18 / 500.34 |
| `shell_256` | 472.28 / 493.82 | 474.33 / 504.50 | 493.10 / 514.14 | 439.60 / 510.38 | 441.81 / 524.77 |
| `shell_uname` | 721.42 / 750.27 | 723.47 / 757.59 | 741.05 / 776.47 | 700.88 / 773.86 | 699.52 / 792.83 |
| `shell_echo` | 474.18 / 509.94 | 474.98 / 509.20 | 494.42 / 524.99 | 456.00 / 516.93 | 455.50 / 530.15 |
| `worker_echo` | 96.08 / 106.10 | 96.44 / 109.31 | 104.72 / 114.12 | 86.11 / 156.47 | 85.47 / 138.39 |

### Spaced

30 samples per case per boot, 150 per cell. The 5 ms sleep before each request is outside the timer.
[Summary](spaced.json) · [Raw samples](raw-spaced.json)

| Case | Previous | Signal | IRQ only | Worker | Firecracker |
| --- | ---: | ---: | ---: | ---: | ---: |
| `ping` | 396.46 / 456.26 | 375.53 / 437.33 | 387.36 / 479.12 | 503.02 / 559.14 | 494.27 / 567.04 |
| `true_short` | 1612.04 / 1743.86 | 1453.95 / 1684.60 | 1465.45 / 1750.90 | 1622.86 / 1771.29 | 1495.21 / 1665.12 |
| `true` | 1614.64 / 1748.09 | 1455.41 / 1728.61 | 1461.04 / 1764.54 | 1611.34 / 1809.02 | 1528.60 / 1687.48 |
| `uname` | 1835.27 / 1986.50 | 1628.71 / 1921.32 | 1683.06 / 1988.20 | 1774.92 / 1966.70 | 1637.42 / 1837.32 |
| `uname_text` | 1837.29 / 1948.85 | 1628.66 / 1922.13 | 1651.81 / 1989.43 | 1746.94 / 1981.86 | 1609.25 / 1867.68 |
| `shell_256` | 1911.28 / 2051.01 | 1690.94 / 1985.71 | 1722.56 / 2087.89 | 1809.82 / 2505.82 | 1600.73 / 1850.22 |
| `shell_uname` | 2816.14 / 3006.14 | 2472.14 / 2913.22 | 2509.34 / 3030.80 | 2666.44 / 3252.25 | 2419.87 / 2750.93 |
| `shell_echo` | 1859.98 / 2149.00 | 1648.76 / 1986.40 | 1682.64 / 2116.65 | 1804.13 / 2368.69 | 1565.81 / 1890.51 |
| `worker_echo` | 443.51 / 528.25 | 410.00 / 482.33 | 435.47 / 555.17 | 539.39 / 623.72 | 539.46 / 619.49 |

## Where the time went

For `/bin/true`, the [guest](../../tests/command-init.c) times command
execution between request parsing and response formatting. For each
sample we subtract that duration from the host elapsed time. The
remainder includes transport, scheduling and framing. It cannot isolate
the cost of a particular syscall. Both columns are separate medians in
µs and need not add up to the median wall time.

| Variant | Continuous guest | Continuous remainder | Spaced guest | Spaced remainder |
| --- | ---: | ---: | ---: | ---: |
| Previous | 280.90 | 94.28 | 1175.37 | 434.75 |
| Signal | 281.02 | 94.59 | 1037.28 | 414.25 |
| IRQ only | 287.20 | 86.50 | 1043.99 | 428.24 |
| Worker | 283.01 | 77.46 | 1072.37 | 535.88 |
| Firecracker | 288.05 | 79.86 | 1002.12 | 534.86 |

Continuous `true` got about 16 µs faster with the worker even though
guest execution took about 2 µs longer. Most of the command still ran
inside the guest. A transport improvement has less impact on a full
command than on a one-byte ping.

### Host work

Medians across continuous boots. Ready time runs from process launch
through the guest agent marker. PSS is proportional memory measured
200 ms later. The task count is the number of Linux tasks visible under
`/proc/PID/task`. CPU time sums their schedstat runtime during the
measured mix of 720 requests per boot, including guest execution,
then divides by the request count.

| Variant | Ready (ms) | PSS (KiB) | Tasks | CPU (µs/request) |
| --- | ---: | ---: | ---: | ---: |
| Previous | 40.597 | 29341 | 2 | 391.14 |
| Signal | 36.879 | 29567 | 2 | 394.40 |
| IRQ only | 37.852 | 29566 | 2 | 387.42 |
| Worker | 41.579 | 29738 | 4 | 407.22 |
| Firecracker | 36.132 | 33804 | 3 | 411.11 |

### KVM trace

[Separate trace runs](trace.json) captured three boots of 256 pings
per variant. Counts below are totals for 768 pings. MMIO exits count
returns to userspace. KVM can also trace MMIO accesses it handles in
the kernel. Restarts are interrupted KVM runs.

| Variant | Userspace exits | MMIO exits | Restarts | rt_sigtimedwait |
| --- | ---: | ---: | ---: | ---: |
| Previous | 3590 | 2822 | 768 | 768 |
| Signal | 3598 | 2830 | 768 | 768 |
| IRQ only | 3090 | 2322 | 768 | 768 |
| Worker | 1586 | 1586 | 0 | 0 |
| Firecracker | 3072 | 3072 | 0 | 0 |

The worker eliminated the observed KVM restarts and cut userspace
exits by 56% versus signal delivery. It also added two host tasks and
increased scheduled CPU time per request by 3.3%. Fewer exits alone
didn't predict tail latency or performance after a gap.

## Correctness and reproduction

All five variants completed [65,537 consecutive ping exchanges](wrap.json)
on one connection per variant, crossing the 16-bit ring index boundary.
[Pause and resume tests](../../scripts/test-wakeups.py) passed for each
current mode and Firecracker. The worker rejected a single task slot and
stopped the VM on disconnect. Disk snapshots restored in both directions
between [current writer](disk-new.json) and [previous writer](disk-old.json).
These restores use serial I/O. Live vsock snapshots remain unsupported.

Prepare the [milestone fixture](../intel-owners/README.md#reproduce) with
`./scripts/prepare-milestones.sh`. On an isolated Intel KVM host with
writable tracefs instances and readable task schedstat, run the following
from the fixture directory with a local Firecracker v1.19.0 binary.

```sh
./scripts/build-kernel.sh
TMPDIR=/tmp ./scripts/benchmark-notify.sh ./firecracker results ./before
```

The [runner](../../scripts/benchmark-notify.sh) accepts the previous
Bloodboxer executable as an optional third argument. Omitting it rotates
the four remaining variants across four boots per timing workload.
