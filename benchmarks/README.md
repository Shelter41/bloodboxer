# Benchmark reports

Each report describes its own guest and timing boundaries. Compare VMMs
within a run, since kernels, CPU settings and fixtures vary across runs.

| Experiment | Measurements |
| --- | --- |
| [Activation and snapshot latency](intel-latency/README.md) | Batched claims and guest setup, synchronous saves, tracked Firecracker first Diff, background copy and final pause |
| [Prepared jails](intel-isolated/README.md) | Cold launch, preparation, activation, first synced command and repeated exec at 1–100 simultaneous clones |
| [Security and isolation](intel-security/README.md) | Cold launch under the same systemd policy, seccomp checks and first verified command at 1–50 concurrent restores |
| [Paired elastic checkpoints](intel-checkpoint/README.md) | First network command, disk and RAM pairing, crash recovery and shared memory across 1–50 clones |
| [Linux and KVM rewrite](intel-linux/README.md) | Nine stages, port reads, boot, commands, SMP pause and snapshot compatibility against the previous VMM and Firecracker |
| [Copy-on-write Ubuntu disks](intel-cow/README.md) | Reflinks and regular copies, networked restore through a synced guest write, private file data at up to 50 clones |
| [Networked clones](intel-clones/README.md) | Concurrent restore, fresh guest metadata, first command, p95 and per-clone memory |
| [Snapshots after live growth](intel-hotplug-snapshots/README.md) | Full saves, storage, paused load, first reply and further growth after restore |
| [Continuous growth and concurrent bursts](intel-bursts/README.md) | Growth from 512 MiB to 4 GiB, guest free pages, shared demand and 50 simultaneous gzip jobs |
| [Elastic reservations](intel-reservation/README.md) | Concurrent gzip jobs, reservations and host PSS across 10, 25 and 50 live guests |
| [Shared host memory budget](intel-pool/README.md) | Four simultaneous guests, admission limits, burst transfer and measured process memory |
| [Free-page reporting](intel-reclaim/README.md) | Host memory after freeing 704 MiB, guest reuse latency and a Full → Diff restore check |
| [Optional memory autoscaling](intel-autoscale/README.md) | Staged allocation, guest capacity, host RSS, idle release and fixed-size controls |
| [Live memory shrink](intel-memory-resize/README.md) | Growth, release to the boot floor, host RSS, memory pressure and regrowth |
| [Live memory growth](intel-hotplug/README.md) | 2 to 16 GiB with virtio-mem, guest capacity, memory pressure and best-effort rollback |
| [Live Unix API](intel-live-api/README.md) | Instance and configuration query latency, restore options and disk growth |
| [CPU budgets and VM density](intel-density/README.md) | Online CPUs, quota throttling, neighbour latency and counter throughput under load |
| [Asynchronous persistence](intel-persist/README.md) | Guest interruption, time to completion, sync controls and writer crash tests |
| [Working set prefetch](intel-prefetch/README.md) | First command after restore, cache residency, major faults and I/O |
| [Incremental snapshots](intel-dirty/README.md) | Dirty tracking overhead, saves after rewriting or zeroing RAM, direct restore and full snapshot compatibility |
| [Guest time while paused](intel-resume/README.md) | First serial reply under load, guest thread CPU accounting and two pause lengths |
| [CPU scheduling and device exits](intel-scheduling/README.md) | Three-way serial and vsock timings, CPU wait time and first reply after a loaded restore |
| [Portable AVX2](intel-avx2/README.md) | Byte search, gzip, boot, save and resume with portable AVX2, portable v2, native and Firecracker |
| [Portable workload throughput](intel-throughput/README.md) | Guest gzip and libc searches with portable-v2, native Bloodboxer and Firecracker |
| [Portable deadline timer](intel-deadline/README.md) | Same binary with portable-v2 and portable-v1 against Firecracker at 1, 2 and 8 vCPUs |
| [Portable snapshot profile](intel-portable/README.md) | Same-host startup, save and resume with portable and native CPU profiles against Firecracker |
| [CPU topology](intel-topology/README.md) | Intel regression checks across all eight vCPU counts with the previous build and Firecracker |
| [Multiple vCPUs](intel-smp/README.md) | Pinned workers through pause and restore, disk startup and warm vsock latency |
| [Guest memory](intel-memory/README.md) | Linux RAM maps, startup, vsock commands and snapshot restore across guest sizes |
| [Machine profiles and snapshots](intel-machine/README.md) | Startup exits, command latency, memory, CPU time and sparse saves at four RAM loads |
| [Vsock notification modes](intel-notify/README.md) | Signal delivery, IRQFD and a Blood polling task under continuous and spaced traffic |
| [Serial input](intel-serial/README.md) | Command latency, pause and resume, snapshots and API changes |
| [Device wakeups](intel-events/README.md) | Vsock round trips, KVM exits, disk-backed commands and boot |
| [Resource ownership](intel-owners/README.md) | Linear KVM handles, typed device state and restores across builds |
| [Sparse snapshots](intel-sparse/README.md) | Save time, allocated storage and restore at four memory loads |
| [Native API](intel-api/README.md) | Cold startup and restore with the Blood and Python supervisors |
| [Guest kernel and lifecycle](intel-milestones/README.md) | Boot, disk readiness, full snapshots and API requests |
| [Queue processing](intel-queues/README.md) | Allocation checks, command latency and block I/O |
| [KVM profiling](intel-profile/README.md) | Guest initialization, startup traces, CPU settings and memory |

## Reading the highlights

The older charts in the [highlights](highlights.md) show selected cases
where Bloodboxer had a lower median than Firecracker v1.19.0. Both series ran on an Intel
Core i7-7700 with Linux 7.1.6, KVM, one vCPU, 256 MiB of guest RAM and
Linux 6.1.155. Bloodboxer used the Intel no-PMU profile and Firecracker
used its default CPU profile. Each reduction is the difference between
the two medians divided by Firecracker's median, before rounding.

- The [snapshot samples](intel-machine/snapshot.json)
  cover 12 rounds per condition on tmpfs with warm caches. Full saves
  start after pause. Restore starts at the API request and ends at the
  first verified ping.
- The earlier [continuous serial samples](intel-serial/serial-0-raw.json)
  cover 200 requests per case across four boots.
- [Vsock](intel-machine/README.md) used the compatible profile with default
  signal delivery, an ext4 guest and transparent huge pages requested.
  The [spaced samples](intel-machine/raw-spaced.json) cover 120 requests
  per case across four boots. Each 5 ms sleep falls outside the timer.
  The echo case reuses a guest shell. Firecracker led all nine continuous
  medians against default signal delivery.

## Earlier comparison of vsock notification modes

We ran the same Linux 6.1.155 guest and ext4 image on an Intel Core i7-7700
with Linux 7.1.6 and KVM. Each cell shows **median / p95 in microseconds**
over five boots per configuration. Lower is faster.

| Request over vsock | Bloodboxer default | Bloodboxer worker | Firecracker v1.19.0 |
| --- | ---: | ---: | ---: |
| Ping, continuous | 87.84 / 96.36 | 71.98 / 110.77 | 71.29 / 114.56 |
| `/bin/true`, continuous | 376.26 / 403.96 | 360.24 / 391.11 | 366.51 / 420.13 |
| Ping, 5 ms gap | 375.53 / 437.33 | 503.02 / 559.14 | 494.27 / 567.04 |
| `/bin/true`, 5 ms gap | 1455.41 / 1728.61 | 1611.34 / 1809.02 | 1528.60 / 1687.48 |

The [experimental Blood worker](../docs/guide.md#experimental-vsock-notifications) reduced
median ping latency by 18% under continuous traffic. Its median came within
1 µs of Firecracker, well inside the variation across boots. **Signal
delivery remains the default.** It had lower ping p95, used less CPU per
request and delivered lower medians on all nine workloads with a 5 ms gap.

The timer excludes the gap. Each continuous case has 400 samples per
configuration and each spaced case has 150. See the [full results, raw
samples and reproduction steps](intel-notify/README.md) for
guest execution times, KVM exits and the IRQ-only comparison.


## Reproduce the earlier comparisons

Use the [build and Linux guest prerequisites](../docs/guide.md#build-and-run)
on an isolated test host. The following runs used earlier builds and
different guest fixtures from the highlights above.

## Compare boot latency

`./scripts/test-linux.sh --prepare` creates a local `build/boot-fixture/` directory
with the Linux x86-64 binary, pinned kernel, initramfs, command line and comparison
script. The test host needs KVM, compatible glibc, Python 3 and a local Firecracker
v1.19.0 executable. The benchmark runs without Docker on that host.

```sh
cd build/boot-fixture
./scripts/benchmark-boot.py --bloodboxer ./bloodboxer --firecracker /path/to/firecracker \
    --kernel ./vmlinux --initramfs ./init.cpio --runs 12
```

Each sample starts a fresh process and ends at the first serial marker from PID 1.
The runner warms the file cache once per binary, rotates launch order and checks
the memory map and reboot before accepting a sample. Add `--baseline` with a
previous Bloodboxer executable to compare changes. Both VMMs use the same
single-vCPU, 256 MiB, initramfs-only workload. Firecracker runs with its API off.
This historical comparison measures the minimal boot path only and
predates the [security milestone](intel-security/README.md).

### First Intel measurements

[Raw samples and build hashes](intel-boot.json) from an Intel Core
i7-7700 running Linux 7.1.6, with a Linux 6.1.155 guest. Each binary ran one
warm-up and 12 measured boots. Times are host wall-clock milliseconds from
process launch to the userspace marker. The guest's subsequent one-second
wait and reboot are excluded.

![Median boot time fell from 894.7 to 346.2 ms with i8042 support. Firecracker took 343.4 ms.](../.github/assets/intel-boot.png)

| Binary | Minimum | Median | Maximum |
| --- | ---: | ---: | ---: |
| Bloodboxer before i8042 controller support | 887.8 | 894.7 | 907.8 |
| Bloodboxer with controller support | 332.8 | 346.2 | 353.7 |
| Firecracker v1.19.0 | 337.1 | 343.4 | 349.6 |

Linux previously waited for a keyboard controller configuration byte until its
probe timed out. Answering that probe removed the wait. The two current ranges
overlap, and this small test does not demonstrate a speed advantage over
Firecracker or predict the cost of a disk-backed guest.

## Profile startup and memory

The Linux loader reads validated ELF segments and the initramfs directly
into guest RAM. For latency experiments, set `BLOODBOXER_THP=1` to request
transparent huge pages for guest RAM. This is a per-process hint. It can
increase resident memory and the host may ignore it. The default leaves the
host policy unchanged. The verbose boot fixture remains the default for
diagnostics.

The [KVM performance report](intel-profile/README.md) includes
matched boot settings, first-entry traces, guest initialization, memory,
disk I/O, command latency and a Firecracker snapshot reference. The Intel
CPU experiment originally ran in a separate build. Set
`BLOODBOXER_CPU=intel-no-pmu` on Intel to hide the architectural performance
monitoring unit from the guest. This zeros CPUID leaf 0xA. Guest performance
counters may be unavailable. The default `host` uses KVM's supported CPUID.
Keep the profile unchanged across snapshot and restore.

To build the [minimal test kernel](../tests/kernel-mini.config), run
`./scripts/build-kernel.sh` on x86-64 Linux. This checks the Linux 6.1.155
archive, starts with tinyconfig and writes `build/vmlinux-mini` and
`build/mini.config`. It requires a kernel build toolchain including make,
GCC, binutils, flex, bison, bc, Perl, libelf and OpenSSL development headers,
curl and xz. The kernel is for trusted fixtures. Review the generated config
before relying on any driver or security feature.

[Reproduce all milestone tests](intel-milestones/README.md#reproduce)
to compare both kernels and measure the optional `--worker` case. This case
reuses one shell for a fixed builtin. It shares shell state and does not
accelerate arbitrary programs.

## Compare warm command latency

Run `./scripts/prepare-commands.sh` with the boot test prerequisites and
`patch`. The bundle in `build/boot-fixture/` now includes a separate
[command guest](../tests/command-init.c) and the [pre-FIFO build](../tests/no-fifo.patch).
The guest includes local copies of Ubuntu tools for testing. Keep the generated
archive local. On the isolated Linux KVM host with Firecracker v1.19.0, run

```sh
cd build/boot-fixture
./scripts/benchmark-commands.py --firecracker ./firecracker --baseline ./serial-baseline \
    --boots 9 --count 100 --raw warm.json
./scripts/benchmark-commands.py --firecracker ./firecracker --baseline ./serial-baseline \
    --boots 6 --count 50 --idle-ms 5 --raw spaced.json
```

Each VMM uses the same Linux 6.1.155 image, 256 MiB of RAM, one vCPU and
a raw serial console. The [runner](../scripts/benchmark-commands.py) rotates
launch order, records one second of idle CPU use per boot, then warms up
each case ten times. It rotates the case order and checks output, exit
status and reboot. Requests are sequential. The optional pause is outside
the timer. The [command line](../tests/command-cmdline) allows ACPI discovery.
With the boot smoke test's `acpi=off` flag, the reference VM consumed a full
logical CPU while idle on this host, changing the cost of wakeups.

Host time starts at the pipe write and includes reading the complete reply.
The full-text case sends `uname -s` and a newline. Other cases use one-byte
selectors for a fixed allowlist. PID 1 measures from before `fork` through
`waitpid`, including output to the terminal. A ten-byte completion record
carries that duration. Ping and compact `true` return a single byte instead.
Boot, remote clients, network transport and orchestration are excluded.

### Intel command results

On an Intel Core i7-7700 with Linux 7.1.6, the [back-to-back run](intel-commands.json)
measured 900 requests per case per binary. Times below are host milliseconds.
The baseline has the same stdin reader and reports an 8250 without a FIFO.

| Request | Baseline p50 | Bloodboxer p50 | Firecracker p50 | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: | ---: |
| Ping | 0.133 | 0.207 | 0.185 | 0.218 | 0.224 |
| `/bin/true`, compact reply | 0.533 | 0.599 | 0.575 | 0.661 | 0.613 |
| `/bin/true`, timed reply | 0.910 | 0.643 | 0.634 | 0.705 | 0.685 |
| `uname -s`, selector | 1.099 | 0.819 | 0.837 | 0.879 | 0.897 |
| `uname -s`, full text | 1.131 | 0.912 | 0.980 | 0.974 | 1.034 |
| `sh -c '/bin/uname -s'` | 1.457 | 1.228 | 1.269 | 1.294 | 1.326 |
| `sh -c 'echo hello'` | 1.066 | 0.852 | 0.885 | 0.917 | 0.934 |
| Shell printf, 256 bytes | 7.946 | 3.034 | 3.490 | 3.087 | 3.559 |

Advertising a transmit FIFO lets Linux send several bytes per interrupt.
The 256-byte case dropped 62% against the baseline. One-byte replies got
slower. Guest time for `/bin/true` stayed near 0.40 ms across builds, so most
of the gain for that timed case came from delivering the completion record.
Direct `uname` saved 0.41 ms over invoking a shell with the same selector
size. For commands that need no shell expansion, this is a larger saving
than switching VMMs.

![Both VMMs took longer to run true and uname over serial after a 5 ms pause, even excluding the pause.](../.github/assets/intel-commands.png)

With [5 ms between requests](intel-commands-spaced.json), each
case ran 300 times per binary. Median full-text `uname -s` took 2.509 ms on
Bloodboxer and 2.740 ms on Firecracker. The p95s were nearly equal at
2.886 and 2.880 ms. Timed `true` took 1.837 and 1.938 ms at the median,
with p95s of 2.140 and 2.050 ms. The longer guest times after pauses make
host power management relevant when reproducing the comparison. Neither
the serial results nor the minimal device set establish a general speed
advantage for one language or VMM.

### Compare serial and vsock

From the prepared command bundle, compare [vsock](../docs/guide.md#persistent-virtio-vsock-stream)
and serial on the same KVM host.

```sh
for transport in serial vsock; do
    ./scripts/benchmark-commands.py --firecracker ./firecracker --transport "$transport" \
        --boots 6 --count 100
    ./scripts/benchmark-commands.py --firecracker ./firecracker --transport "$transport" \
        --boots 4 --count 50 --idle-ms 5
done
./scripts/benchmark-commands.py --firecracker ./firecracker --transport vsock \
    --boots 1 --count 1 --wrap-test
```

### Intel transport comparison

The [continuous run](intel-vsock-warm.json) used six boots and
600 timed requests per case for each VMM and transport. The binaries and
guest archive were identical across transports. The vsock launch enables
device discovery in Bloodboxer and selects the agent's socket mode on both
VMMs. Values are median host round trips in milliseconds on the same
i7-7700 and Linux 7.1.6 host.

![For a 256-byte reply, switching from serial to vsock cut median latency from 3.040 to 0.664 ms on Bloodboxer and from 3.529 to 0.662 ms on Firecracker.](../.github/assets/intel-transport.png)

| Request | Bloodboxer serial | Bloodboxer vsock | Firecracker serial | Firecracker vsock |
| --- | ---: | ---: | ---: | ---: |
| Ping | 0.208 | 0.095 | 0.184 | 0.101 |
| `/bin/true`, timed reply | 0.650 | 0.529 | 0.639 | 0.524 |
| `uname -s`, full text | 0.924 | 0.633 | 0.988 | 0.632 |
| `sh -c 'echo hello'` | 0.860 | 0.665 | 0.886 | 0.666 |
| Shell printf, 256 bytes | 3.040 | 0.664 | 3.529 | 0.662 |

The two VMMs produced similar vsock results. Bloodboxer saved 78% on the
256-byte case compared with its serial path. With [5 ms between requests](intel-vsock-spaced.json)
and 200 samples per case, that saving was 72%. Spaced timed `true` regressed
slightly from 1.841 to 1.879 ms. The idle delay itself is excluded. A separate
test completed 65,537 ping exchanges per VMM on a single stream followed by
the command checks and a clean reboot. These measurements cover local,
sequential requests on a warm guest with a fixed set of programs.

### Commands from an ext4 root

To run the [disk-backed comparison](intel-disk.json) with
Python 3 and a local Firecracker v1.19.0 binary, use the [disk test bundle](../docs/guide.md#reproduce-the-disk-checks).

```sh
./scripts/benchmark-commands.py --transport vsock --disk --firecracker ./firecracker \
    --boots 4 --count 100 --raw disk-raw.json
```

Each boot starts from a fresh copy of the same Ubuntu filesystem with
the fixed command agent as PID 1. Times below are host round trips in
milliseconds, 400 requests per case per VMM on an i7-7700 with Linux 7.1.6.
The guest uses Linux 6.1.155, one vCPU and 256 MiB. Warm command timings
exclude boot and mostly hit the guest page cache. They do not measure disk
throughput or the startup time of a full distribution with systemd.

![Warm commands on ext4 took less than 0.7 ms at the median for both VMMs.](../.github/assets/intel-disk.png)

| Request | Bloodboxer p50 | Firecracker p50 | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: |
| `/bin/true`, timed reply | 0.532 | 0.528 | 0.568 | 0.597 |
| `uname -s`, full text | 0.635 | 0.640 | 0.672 | 0.684 |
| `sh -c 'echo hello'` | 0.674 | 0.682 | 0.709 | 0.733 |
| Shell printf, 256 bytes | 0.672 | 0.675 | 0.707 | 0.727 |
