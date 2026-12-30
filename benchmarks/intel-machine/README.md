# Minimal hardware and populated RAM on Intel KVM

**Keep compatible hardware as the default.** Disabling serial and keyboard
controller emulation saved 42 returns to userspace during startup. It had
little effect on median launch time, continuous CPU use or process memory. Firecracker
led all nine continuous command medians on this guest.

## What changed

- The [minimal profile](../../docs/guide.md#machine-profiles) requires vsock.
  It removes COM1 from ACPI and skips UART and keyboard controller emulation
  except for the reset command. Timer and interrupt routing stay intact.
- [CPU policy](../../machine.blood) now runs in Blood. The default host
  profile and the Intel no-PMU profile keep their existing meanings.
- The [sparse writer](../../snapshot.blood) checks the first eight bytes of
  each page to identify contiguous runs of populated pages. At 64 KiB
  or more, it writes the run directly from paused guest RAM. A zero
  prefix always falls back to the full scan. The on-disk format is unchanged.

**Host and guest.** Intel Core i7-7700, Linux 7.1.6, KVM, one vCPU, 256 MiB
RAM, Linux 6.1.155 guest. Bloodboxer used Blood 0.0.25 release builds with
the Intel PMU masked. Firecracker v1.19.0 used its default CPU settings.
Previous is the [notification build](../intel-notify/README.md). Both new
profiles share the same binary. SHA-256 hashes are in the JSON summaries.

## From process launch to a ready vsock agent

The [continuous run](warm.json) used 12 boots per variant in rotating
order. Every boot got a fresh copy of the same Ubuntu ext4 image.
All variants requested transparent huge pages, used the same command
line including `console=ttyS0` and reported readiness over vsock.
The minimal profile discards serial output. Bloodboxer used signal
delivery. No vCPU was pinned.

Ready time ends at the guest agent marker. PSS is proportional memory
200 ms later. CPU time per request sums the process threads' Linux
schedstat runtime over all nine cases, including guest execution.
Values are medians across boots. The range shows the fastest and slowest
launch. KVM exit counts come from four [separate traced boots](trace.json)
per variant, from launch to the same marker. Traces are excluded from
the timing data.

| Variant | Ready (ms) | Range (ms) | PSS (KiB) | CPU (µs/request) | KVM userspace exits | Port I/O exits | MMIO exits |
| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Previous | 38.953 | 35.49–43.58 | 29555.5 | 393.42 | 598 | 226 | 372 |
| Compatible | 38.291 | 35.17–41.35 | 29557.5 | 393.70 | 598 | 226 | 372 |
| Minimal | 38.495 | 36.43–47.66 | 29561.0 | 391.78 | 556 | 184 | 372 |
| Firecracker | 37.626 | 33.49–39.41 | 33766.0 | 397.91 | 933 | 653 | 280 |

The minimal profile eliminated 7% of the compatible build's startup exits.
The difference came from port I/O. It left the virtio registers, MMIO
traffic and guest work in place. The traces count events. They cannot tell
how much time was spent in each exit.

## Command latency

The host timer runs from request write through receipt of the complete
reply on one connection. The benchmark checks each response and rotates
case order. It drops ten warm-ups per case on every boot. Each cell shows
**p50 / p95 in µs** pooled across boots. Raw samples are host and guest
elapsed nanoseconds. One-byte replies omit the guest timer.

### Continuous

[Summary](warm.json) · [Raw samples](raw-warm.json) · 12 boots × 60 requests per case per variant.

| Command | Previous | Compatible | Minimal | Firecracker |
| --- | ---: | ---: | ---: | ---: |
| `ping` | 87.04 / 94.35 | 87.06 / 93.78 | 87.42 / 93.79 | 66.77 / 102.32 |
| `true_short` | 371.95 / 397.47 | 372.89 / 399.25 | 373.16 / 405.00 | 355.71 / 395.32 |
| `true` | 374.72 / 400.48 | 374.96 / 401.11 | 374.11 / 401.05 | 359.77 / 396.36 |
| `uname` | 450.04 / 472.08 | 453.09 / 478.82 | 451.49 / 477.17 | 413.66 / 467.40 |
| `uname_text` | 450.63 / 473.67 | 451.98 / 480.02 | 451.04 / 478.42 | 414.63 / 470.09 |
| `shell_256` | 470.09 / 497.36 | 471.70 / 495.22 | 470.82 / 495.40 | 431.76 / 499.09 |
| `shell_uname` | 718.11 / 751.36 | 720.55 / 750.44 | 716.42 / 752.76 | 686.48 / 752.29 |
| `shell_echo` | 470.01 / 501.15 | 472.63 / 507.93 | 471.25 / 504.31 | 435.15 / 497.08 |
| `worker_echo` | 95.94 / 108.25 | 96.27 / 108.01 | 95.49 / 107.33 | 85.33 / 134.76 |

### 5 ms between requests

[Summary](spaced.json) · [Raw samples](raw-spaced.json) · 4 boots × 30 requests per case per variant.

The 5 ms gap is excluded from the timer.

| Command | Previous | Compatible | Minimal | Firecracker |
| --- | ---: | ---: | ---: | ---: |
| `ping` | 390.11 / 438.94 | 377.80 / 430.19 | 406.79 / 459.19 | 516.00 / 579.09 |
| `true_short` | 1527.50 / 1768.43 | 1458.32 / 1702.92 | 1561.50 / 1717.38 | 1540.07 / 1752.16 |
| `true` | 1524.76 / 1779.72 | 1473.09 / 1701.02 | 1582.64 / 1729.79 | 1552.13 / 1773.40 |
| `uname` | 1705.74 / 2016.38 | 1661.88 / 1906.74 | 1777.57 / 1968.36 | 1691.51 / 1955.70 |
| `uname_text` | 1716.69 / 1989.25 | 1627.86 / 1934.93 | 1753.44 / 1963.85 | 1658.80 / 1900.83 |
| `shell_256` | 1810.20 / 2491.80 | 1708.25 / 2022.21 | 1851.30 / 2166.16 | 1664.57 / 1982.71 |
| `shell_uname` | 2698.81 / 3178.36 | 2516.63 / 2984.30 | 2704.14 / 3393.12 | 2507.76 / 2851.63 |
| `shell_echo` | 1788.14 / 2406.62 | 1686.69 / 2024.44 | 1831.92 / 2209.04 | 1634.64 / 1942.43 |
| `worker_echo` | 435.68 / 508.05 | 415.12 / 484.64 | 451.47 / 532.24 | 555.21 / 616.44 |

With the 5 ms gap, the compatible profile led six of nine medians
against Firecracker. It led the minimal profile in all nine. Median
ping took 26.8% less time than Firecracker on this workload. The
spaced comparison has only four boots per variant. Host scheduling
and idle state can affect these results.

## Full snapshots

[Snapshot data](snapshot.json) use a separate serial guest with an
initramfs and the compatible machine. Each condition has one warm-up
and 12 measured rounds in rotating order. Storage is tmpfs with warm
caches. Times exclude pausing the guest and durable storage latency.
Each first save starts a fresh VM. For repeated saves, guest PID 1
writes a nonzero pattern to the indicated amount of extra RAM. At each
level the current sparse and dense writers use the same paused guest.
The previous sparse writer and Firecracker use their own guests.

### Save latency

Median milliseconds from API request to completion.

| Operation | Previous sparse | Current sparse | Current dense | Firecracker |
| --- | ---: | ---: | ---: | ---: |
| First save, default pages | 82.61 | 81.97 | 141.02 | 140.45 |
| First save, transparent huge pages | 17.95 | 17.47 | 68.88 | 67.49 |
| Repeat, 0 MiB fill | 15.15 | 15.01 | 63.68 | 64.31 |
| Repeat, 64 MiB fill | 32.75 | 30.61 | 67.06 | 66.53 |
| Repeat, 160 MiB fill | 61.92 | 56.91 | 72.00 | 71.80 |
| Repeat, 208 MiB fill | 76.43 | 69.69 | 74.25 | 74.51 |

### Restore latency

Median milliseconds from a load request on a ready API socket to the
first verified serial ping. Each VMM restored its own files. This metric
does not include subsequent page faults from touching the entire guest.

| Saved state | Previous sparse | Current sparse | Current dense | Firecracker |
| --- | ---: | ---: | ---: | ---: |
| Repeat, 0 MiB fill | 12.05 | 12.66 | 12.26 | 13.74 |
| Repeat, 64 MiB fill | 9.71 | 10.33 | 10.11 | 11.90 |
| Repeat, 160 MiB fill | 9.24 | 10.45 | 10.54 | 11.10 |
| Repeat, 208 MiB fill | 10.57 | 11.86 | 10.07 | 11.49 |

The largest improvement came at 208 MiB of additional guest data.
The current sparse writer saved 8.8% versus the previous build and
6.5% versus Firecracker. The 256 MiB guest's sparse RAM file occupied
227.68 MiB at this level, compared with 25.91 MiB when idle. Restore
after the 208 MiB save took 0.37 ms longer than Firecracker at the median.
The test fills memory with a nonzero byte, so it favors the prefix check.
Pages starting with zeros can still require a full scan. This test does
not predict performance with arbitrary memory contents or persistent disks.

## Validation and reproduction

The [queue wrap test](wrap.json) verified 65,537 consecutive round trips
per variant. The [wake tests](../../scripts/test-wakeups.py) exercised
pause and resume with buffered traffic and rejected a minimal serial boot.
For repeated snapshots, the harness compared the logical RAM bytes of
the current sparse and dense saves except the generation IDs. Restored
guests verified a counter and all populated bytes. Separate disk tests
restored snapshots in both directions between the [current writer](disk-new.json)
and the [previous writer](disk-old.json).

Prepare the [milestone fixture](../intel-owners/README.md#reproduce) with
`./scripts/prepare-milestones.sh`. On an isolated Intel KVM host with
writable tracefs instances, readable task schedstat and enough free tmpfs,
run the following in the fixture directory. Supply Firecracker v1.19.0
and the previous Bloodboxer binary locally.

```sh
./scripts/build-kernel.sh
TMPDIR=/tmp ./scripts/benchmark-machine.sh ./firecracker results ./before
```

The [runner](../../scripts/benchmark-machine.sh) accepts the previous
executable as an optional third argument. Omitting it drops both previous
columns and the cross-version checks. To repeat the separate disk restore
checks, use the [lifecycle runner](../../scripts/benchmark-lifecycle.sh)
with the same arguments and a separate output directory.
