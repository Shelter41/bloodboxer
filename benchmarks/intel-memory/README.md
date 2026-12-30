# Guest memory on Intel KVM

Both VMMs exposed the same Linux System RAM ranges from 256 MiB through
16 GiB. Bloodboxer reached the verbose initramfs marker sooner at every
size. Firecracker had lower medians for disk-backed command readiness and
all nine continuous vsock operations at every size.

The host was an Intel Core i7-7700 running Linux 7.1.6. Both machines
used one vCPU and Linux 6.1.155. Bloodboxer used compatible hardware,
signal delivery and the Intel no-PMU CPU profile. Firecracker v1.19.0
used its default CPU settings. The files linked below include the command
lines, executable hashes and guest input hashes. These results describe
one host and a small number of boots.

## Startup and idle memory

Each pair is **Bloodboxer / Firecracker**. Times and proportional set
sizes (PSS) are medians. The [boot fixture](../../tests/init.c) prints
the RAM map before its marker. The [runner](../../scripts/benchmark-boot.py)
checks total guest RAM on every boot and records inclusive byte ranges.
The 16 GiB map ends at 17 GiB because of the 3–4 GiB MMIO gap.

| RAM and boot log | Initramfs marker (ms) | Disk agent ready (ms) | Disk idle PSS (MiB) |
| --- | ---: | ---: | ---: |
| [256 MiB](boot-256.json) | 172.16 / 199.04 | 40.26 / 38.20 | 28.89 / 32.97 |
| [1 GiB](boot-1024.json) | 182.57 / 212.09 | 40.11 / 39.29 | 42.88 / 45.02 |
| [2 GiB](boot-2048.json) | 195.24 / 222.62 | 44.24 / 41.49 | 56.89 / 59.00 |
| [4 GiB](boot-4096.json) | 288.67 / 322.55 | 60.51 / 60.31 | 154.88 / 156.98 |
| [8 GiB](boot-8192.json) | 354.16 / 376.23 | 73.97 / 73.87 | 218.88 / 222.99 |
| [16 GiB](boot-16384.json) | 462.25 / 489.29 | 101.25 / 100.19 | 344.88 / 348.99 |

The initramfs test uses a verbose serial console, ACPI off and ordinary
pages. It rotates the launch order for one warm-up and five measured boots
per VMM. The subsequent one-second wait and reboot are excluded. Serial
output contributes to this measurement.

The disk test times launch through the first ready message on vsock.
It uses a fresh writable Ubuntu ext4 image, quiet console, ACPI and
transparent huge pages requested on both VMMs. Each ran five times in
alternating order. PSS was sampled 200 ms after readiness and includes
guest pages resident in the VMM process. It excludes kernel allocations.
The different fixtures measure separate workloads. For a guest that runs
commands, use the disk column. The median gap was under 3 ms at every size.

## Warm vsock commands

Each pair is **Bloodboxer / Firecracker** in microseconds. The
[command runner](../../scripts/benchmark-commands.py) rotates operation
order on a persistent connection with no deliberate gaps between requests.
It discards ten warm-ups per operation per boot, then records 40 per boot.
The table uses the pooled nearest-rank p50 of 200 responses per operation.
The linked summaries include p95, p99 and per-boot medians.

| RAM and summary | Ping | /bin/true | New shell echo | Persistent shell echo | Raw |
| --- | ---: | ---: | ---: | ---: | --- |
| [256 MiB](commands-256.json) | 87.17 / 77.02 | 376.90 / 365.61 | 473.95 / 440.61 | 95.71 / 86.11 | [samples](raw-256.json) |
| [1 GiB](commands-1024.json) | 87.65 / 77.16 | 374.26 / 364.14 | 474.87 / 440.84 | 96.46 / 87.11 | [samples](raw-1024.json) |
| [2 GiB](commands-2048.json) | 87.34 / 77.94 | 377.20 / 366.88 | 479.70 / 445.99 | 96.36 / 89.36 | [samples](raw-2048.json) |
| [4 GiB](commands-4096.json) | 87.77 / 77.31 | 378.33 / 365.35 | 480.28 / 440.01 | 96.80 / 86.69 | [samples](raw-4096.json) |
| [8 GiB](commands-8192.json) | 87.46 / 77.47 | 375.62 / 370.09 | 476.51 / 445.95 | 96.19 / 87.37 | [samples](raw-8192.json) |
| [16 GiB](commands-16384.json) | 87.75 / 76.29 | 375.11 / 365.17 | 473.92 / 439.36 | 96.98 / 86.61 | [samples](raw-16384.json) |

Increasing RAM had little effect on warm execution. At 16 GiB reusing a
shell brought Bloodboxer's echo from 474 to 97 µs. Firecracker completed
the same persistent-shell request in 87 µs. The roughly 11 µs difference
is close to the ping gap. That makes the vsock round trip worth profiling
before changing how the guest starts processes.

## Full snapshots

The [snapshot benchmark](../../scripts/benchmark-snapshot.py) times the
create request on a paused serial guest. Each first save uses a fresh VM.
The table reports the median of three measured trials after one warm-up,
rotating the order. Both VMMs used the same initramfs, CPU settings as
above and RAM-backed storage. A save completes when the API responds.
There is no durable storage flush in these timings.

| RAM | Requested pages | Bloodboxer sparse (ms) | Bloodboxer dense (ms) | Firecracker Full (ms) | Sparse allocated (MiB) |
| --- | --- | ---: | ---: | ---: | ---: |
| [256 MiB](snapshot-256.json) | Ordinary | 82.27 | 139.05 | 140.03 | 25.91 |
| [256 MiB](snapshot-256.json) | THP | 17.47 | 68.53 | 69.22 | 25.91 |
| [4 GiB](snapshot-4096.json) | Ordinary | 1,288.09 | 2,331.44 | 2,328.78 | 81.20 |
| [4 GiB](snapshot-4096.json) | THP | 179.55 | 1,074.33 | 1,071.68 | 81.20 |
| [16 GiB](snapshot-16384.json) | Ordinary | 5,222.85 | 9,422.35 | 9,410.88 | 251.20 |
| [16 GiB](snapshot-16384.json) | THP | 675.83 | 4,318.57 | 4,304.59 | 251.20 |

At 16 GiB with THP requested, sparse save took 84.3% less time than
Firecracker Full and allocated 251 MiB for a mostly idle VM. Restore to
the first reply took 2.84 ms longer. A densely populated guest may save
less time and occupy more space.

The sparse writer still reads untouched memory. At 4 GiB the first scan
recorded 1,009,612 minor faults with ordinary pages and 1,977 with
transparent huge pages (THP) requested. This helps explain why the first
save is sensitive to page policy. THP remains opt-in because it can also
increase the resident footprint. Firecracker and the dense writer allocated
approximately the entire configured RAM size in each file.

Restore times below start at the load request to an already running
supervisor and end at the first verified serial reply. The same guest
counter and memory checks run after the timed interval.

| RAM | Requested pages | Bloodboxer sparse (ms) | Bloodboxer dense (ms) | Firecracker Full (ms) |
| --- | --- | ---: | ---: | ---: |
| [256 MiB](snapshot-256.json) | Ordinary | 11.94 | 10.97 | 12.38 |
| [256 MiB](snapshot-256.json) | THP | 8.38 | 8.07 | 14.54 |
| [4 GiB](snapshot-4096.json) | Ordinary | 7.43 | 8.98 | 11.02 |
| [4 GiB](snapshot-4096.json) | THP | 14.62 | 13.72 | 12.49 |
| [16 GiB](snapshot-16384.json) | Ordinary | 8.81 | 9.99 | 11.20 |
| [16 GiB](snapshot-16384.json) | THP | 13.23 | 8.18 | 10.39 |

At 256 MiB and 4 GiB the harness also saved the same paused guest in
sparse and dense form, comparing every logical RAM byte except the
generation ID. It repeated this after filling 0, 64, 160 and 208 MiB
with a fixed nonzero pattern. At 4 GiB the last fill produced 53,248
matching 4 KiB pages in the high slot and the restored guest verified
the data. The 16 GiB comparison uses one full image at a time and
covers first saves only.

The 256 MiB run restored version 1 images in both directions between
the previous and current Bloodboxer builds. The
[4 GiB writable disk](disk-4096.json) and [16 GiB initramfs](restore-16384.json)
checks also exercised paused restore, saved capacity, rejected invalid
images and private clones. Firecracker uses its own snapshot format.

## Reproduce

Build the [milestone fixture](../intel-owners/README.md#reproduce) with
`./scripts/prepare-milestones.sh`. Supply a local Firecracker v1.19.0 binary
in the fixture directory on an isolated Intel x86-64 KVM test machine.
This run used a 64 GiB host and a 32 GiB tmpfs. Leave space for at least
one 16 GiB snapshot file and the guest working set.
The optional third argument is the earlier 256 MiB Bloodboxer binary
for cross-build snapshot checks. Run from the fixture directory.

```sh
./scripts/build-kernel.sh
TMPDIR=/tmp ./scripts/benchmark-memory.sh ./firecracker results ./before
```

The [runner](../../scripts/benchmark-memory.sh) also exercises serial and
vsock traffic across pause and resume at 1025, 3072, 3073 and 16384 MiB.
Bloodboxer passed all three vsock notification modes. Separate device
tests used a private network namespace and a disposable file-backed disk.

```sh
export BLOODBOXER_CPU=intel-no-pmu
BLOODBOXER_MEMORY_MIB=16384 KERNEL=build/vmlinux-mini ./scripts/test-net.sh
BLOODBOXER_MEMORY_MIB=4096 ./scripts/test-disk.sh --file
```
