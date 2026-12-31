# Multiple vCPUs on Intel KVM

Bloodboxer ran pinned guest workers on every CPU count from one through
eight, paused the whole VM and restored the workers from a full snapshot.
At four vCPUs Bloodboxer saved faster, while Firecracker started the
disk-backed agent and executed warm commands faster. At eight vCPUs both
VMMs showed substantial variation across boots. Start with two or four
when testing latency-sensitive workloads on this host class.

The host was a four-core, eight-thread Intel Core i7-7700 running Linux
7.1.6. Both VMMs used the [pinned SMP kernel](../../tests/kernel.sha256)
(Linux 6.1.155), 256 MiB of RAM and one guest thread per core. Bloodboxer
used the Intel no-PMU profile and compatible hardware. Firecracker v1.19.0
used its default CPU configuration with SMT disabled. The mini kernel used
in earlier reports was built without SMP. Compare within this experiment.

## Pause, save and resume under CPU load

Each cell is **Bloodboxer / Firecracker** in milliseconds. The
[load test](../../scripts/benchmark-smp.py) alternated order for one
warm-up and three measured trials per VMM. Each trial booted a fresh
initramfs guest and verified the online CPU count. One worker per CPU
checked its affinity and, for SMP, its CPUID core level and APIC ID.
Every worker incremented an independent counter until explicitly stopped.

| vCPUs and samples | Start request to ready | Pause | Full snapshot | Resume to reply |
| --- | ---: | ---: | ---: | ---: |
| [1](load-1.json) | 101.90 / 109.86 | 0.363 / 0.417 | 110.38 / 135.97 | 5.58 / 8.92 |
| [2](load-2.json) | 121.73 / 110.12 | 0.392 / 0.482 | 112.24 / 144.23 | 6.63 / 7.78 |
| [4](load-4.json) | 157.38 / 134.09 | 0.387 / 0.487 | 103.89 / 153.86 | 8.75 / 8.05 |
| [8](load-8.json) | 183.69 / 163.61 | 0.462 / 1.242 | 113.35 / 146.75 | 187.58 / 10.52 |
| [8, nine more trials](repeat-load-8.json) | 171.46 / 167.22 | 0.701 / 1.811 | 113.52 / 149.28 | 11.11 / 11.95 |

Pause times cover the API request. The harness checked host CPU use
during the pause and verified all counters advanced again after resume.
The snapshot column covers the create request on an already paused guest
using ordinary pages and tmpfs. Bloodboxer used sparse files. CPU load
leaves many zero pages, so expect smaller savings on memory-heavy guests.

The last column starts **after loading** into a fresh, paused VM. It
measures the resume request through the first serial ping response under
load. The harness then verified counter progress twice in the restored VM.
The first eight-vCPU run had delays of 199 and 188 ms on Bloodboxer.
In the nine additional trials, the slowest response was 193 ms on
Bloodboxer and 87 ms on Firecracker. The cause remains open.

## Disk-backed commands

The [command test](../../scripts/benchmark-commands.py) boots a fresh
writable Ubuntu ext4 image with transparent huge pages requested. It
measures startup from process launch until the vsock agent is ready.
There are no pinned load workers in this test. Each boot discards ten
warm-ups per operation, then times 40 sequential requests per operation
on the same connection. Startup is the median of three boots. Command
columns are pooled nearest-rank p50 values from 120 samples, or 360 for
the repeat. Each pair is **Bloodboxer / Firecracker**.

| vCPUs and summary | Ready (ms) | Ping (µs) | /bin/true (µs) | Persistent shell echo (µs) | Raw |
| --- | ---: | ---: | ---: | ---: | --- |
| [1](commands-1.json) | 68.99 / 77.17 | 90.98 / 83.20 | 505.73 / 500.59 | 107.31 / 136.82 | [samples](raw-1.json) |
| [2](commands-2.json) | 83.36 / 73.44 | 98.83 / 91.44 | 561.97 / 540.15 | 170.89 / 148.84 | [samples](raw-2.json) |
| [4](commands-4.json) | 88.04 / 79.10 | 117.52 / 99.45 | 616.60 / 585.10 | 210.14 / 162.45 | [samples](raw-4.json) |
| [8](commands-8.json) | 93.23 / 85.31 | 314.90 / 135.19 | 1,560.11 / 658.55 | 483.19 / 239.75 | [samples](raw-8.json) |
| [8, nine more boots](repeat-commands-8.json) | 96.05 / 88.11 | 269.71 / 299.37 | 1,512.43 / 1,510.23 | 480.00 / 480.18 | [samples](repeat-raw-8.json) |

The eight-vCPU repeat had two groups of per-boot medians for /bin/true
on both VMMs, around 0.6 ms and 1.5–1.7 ms. The relative mix changes
the pooled median considerably. These samples do not establish a stable
lead at eight vCPUs. A useful follow-up is to measure scheduler waits
and the cost of sending exits to the device loop with spare host cores.

## Verification and reproduction

The [four-vCPU disk test](disk-4.json) used 4 GiB, verified writable disk
clones and checked CPU count and capacity on paused restore. Additional
checks exercised serial and vsock bursts through pause in all notification
modes, headless operation, a TAP exchange and file-backed disk growth.
Version 1 single-vCPU snapshots restored in both directions with the
[earlier build](https://github.com/Shelter41/bloodboxer/commit/1b82a0974ddda26fc63f8f70ea03df298b40d23c).

Run `./scripts/prepare-milestones.sh` from the project root with Docker,
curl, cpio, patch and gzip. Use the resulting `build/boot-fixture`
directory on an isolated Intel KVM host with a local Firecracker v1.19.0,
Python 3, procps, coreutils, e2fsprogs, tar and space on tmpfs. The
[extra checks](../../scripts/test-smp.sh) take the previous Bloodboxer
binary as an optional second argument. The network test needs iproute2,
a TAP device and permission to create a private network namespace.

```sh
TMPDIR=/tmp ./scripts/benchmark-smp.sh ./firecracker results
TMPDIR=/tmp ./scripts/test-smp.sh ./firecracker ./before
export BLOODBOXER_CPU=intel-no-pmu BLOODBOXER_VCPUS=4
./scripts/test-net.sh
./scripts/test-disk.sh --file
```
