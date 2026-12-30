# Where the boot time goes

Intel Core i7-7700, Linux 7.1.6, KVM, one vCPU, 256 MiB, Linux 6.1.155 guest.
The host used the powersave governor and transparent huge pages (THP) set to
`madvise`. No host-wide settings were changed. All results are from one machine.
The reference is Firecracker v1.19.0. These comparisons measure two VMMs and their
guest configurations. They cannot isolate Rust or Blood language costs.

## Booting from an initramfs

Host monotonic time starts immediately before launching a fresh VMM and stops
when the test PID 1 reports the RAM map and writes its serial marker. The guest
then sleeps a second and reboots outside the timer. Each binary gets one
untimed warm-up. File caches are warm. The launcher rotates order each round.

| Median time to userspace, 12 boots (ms) | Original Bloodboxer | Direct ELF reads | Firecracker |
| --- | ---: | ---: | ---: |
| [Verbose console](verbose-plain.json) | 338.81 | 317.81 | 343.33 |
| [Quiet, no early serial](quiet-plain.json) | 136.21 | 111.02 | 98.93 |

Switching console settings saved 206.8 ms on the direct loader. The two
settings change both the early console and kernel verbosity. They don't isolate
the cost of each flag. Verbose output is still useful for debugging.

The original Bloodboxer read the entire ELF into a vector, then copied the
loadable segments into guest RAM. The new loader checks the ELF header and
program headers in Blood, bounds-checks the file ranges and issues positional
reads directly into the guest mapping. On [quiet traces](quiet-trace.json)
time to first KVM entry fell from 35.0 to 10.9 ms. Median peak RSS observed at
the marker fell from 67.5 to 48.1 MiB. The temporary allocation disappears
before userspace, so the steady-state savings are smaller.

The following comparison uses a separate build with the THP switch, the same
binary for both Bloodboxer modes, and `loglevel=1` without early serial.
Both VMMs request THP through MADV_HUGEPAGE when enabled.

| Configuration | Boot, ms | Setup, ms | Entry to marker, ms | PSS at marker, MiB |
| --- | ---: | ---: | ---: | ---: |
| Bloodboxer | 106.64 | 12.03 | 97.72 | 46.71 |
| Firecracker | 95.00 | 17.68 | 77.92 | 49.13 |
| Bloodboxer with THP | 83.44 | 7.36 | 71.83 | 54.48 |
| Firecracker with THP | 66.66 | 9.28 | 53.13 | 56.79 |

Boot is the median of [12 untraced boots](matched-plain.json). The other
columns are independent medians from [six diagnostic boots](matched-trace.json).
They need not add to the boot median. Setup ends at the first host
`kvm_entry` tracepoint. The next interval includes Linux execution, VM exits,
device emulation, scheduling and receiving the marker. PSS includes resident
guest RAM. Both THP runs had 54 MiB of anonymous huge pages at the median.
THP is opt-in because it cost Bloodboxer about 7.8 MiB per guest here.
The [verbose traces](verbose-trace.json) show substantial tracing overhead,
so use the untraced samples for performance comparisons.

Firecracker's [Rust builder](https://github.com/firecracker-microvm/firecracker/blob/v1.19.0/src/vmm/src/builder.rs#L215-L266)
creates the vCPU before loading the kernel. Bloodboxer does it afterwards.
Comparing their vCPU creation timestamps as if they represented the same work
would be misleading. Both have entered KVM within 10 ms at the median with THP.
Most elapsed time is after that point.

## Guest initialization

A separate [three-boot diagnostic](calls.json) enables `initcall_debug` and
reads the guest log after the marker. The test reports Linux initcalls lasting
at least 100 µs. Linux's early clock has coarse resolution and calls can
overlap. These times are diagnostic estimates and must not be summed.
`jent_mod_init` took about 12–13 ms on both VMMs. Leave entropy initialization
intact. `loop_init` fell from about 6 ms to 1.1–1.2 ms with THP. The Intel
performance counter initialization showed about 8 ms on Bloodboxer.

Firecracker [zeros CPUID leaf 0xA](https://github.com/firecracker-microvm/firecracker/blob/v1.19.0/src/vmm/src/cpu_config/x86_64/cpuid/intel/normalize.rs#L242-L257)
and [sets the fast-string bit](https://github.com/firecracker-microvm/firecracker/blob/v1.19.0/src/vmm/src/arch/x86_64/msr.rs#L422).
We tested both changes independently in an [Intel-only test build](../../tests/profile-cpu.patch).

| [Minimal console, THP, 10 boots](cpu.json) | Median ms |
| --- | ---: |
| Bloodboxer test build, unchanged CPU | 82.32 |
| Only mask architectural performance monitoring (PMU) | 63.99 |
| Only enable fast strings | 82.85 |
| Both changes | 64.50 |
| Firecracker | 67.53 |

Masking the PMU changes guest-visible CPU features. It saved 18.3 ms end to end
in this run. That includes downstream effects beyond the individual initcall.
The fast-string setting alone gave no clear improvement. Neither change ships
in the default VMM. These timings do not establish a general performance lead.

## Disk, commands and snapshots

Six boots per configuration with an Ubuntu base, a test PID 1, writable ext4
and a single persistent vsock stream. Readiness ends at the agent handshake.
Warm timings cover 600 sequential local requests per case after warm-up.
PSS is sampled 200 ms after readiness and includes resident guest memory.

| Configuration | Agent ready, ms | Idle PSS, MiB | true p50, µs | true p95, µs |
| --- | ---: | ---: | ---: | ---: |
| [Bloodboxer](disk-standard.json) | 122.16 | 47.27 | 530.36 | 570.97 |
| [Firecracker](disk-standard.json) | 104.91 | 50.66 | 526.34 | 572.41 |
| [Bloodboxer with THP](disk-thp.json) | 88.96 | 54.50 | 525.46 | 561.24 |
| [Firecracker with THP](disk-thp.json) | 75.78 | 58.95 | 523.04 | 575.10 |

The [PMU experiment with THP](disk-cpu.json) reached the agent in 68.27 ms
vs 75.49 ms for Firecracker. Warm true remained close at 524.99 vs 523.63 µs.
With THP, Bloodboxer's guest timer measured 425 µs inside fork, exec and wait
for a 525 µs round trip. This suggests investigating guest process creation
before further VMM tuning for command latency. The remaining time includes
the guest protocol, both transports' endpoints, scheduling and host code.
A persistent worker changes command semantics and needs separate evaluation.

[Block test](block.json), median MiB/s over six measured boots after one
warm-up per VMM. Each case streams 8 MiB on a fresh disposable ext4 root.
Guest O_DIRECT bypasses the guest page cache. Writes include one fdatasync
at the end of the stream. Each read is checked against the pattern written.
Both VMMs use a tmpfs-backed file. Firecracker uses Writeback to support
flush. These results measure the virtual block path with host caching.
They give no physical storage throughput or power-loss durability guarantees.

| Guest request | Bloodboxer | Firecracker |
| --- | ---: | ---: |
| 4 KiB write + final sync | 90.0 | 80.6 |
| 4 KiB read | 105.8 | 92.0 |
| 128 KiB write + final sync | 1949.4 | 1852.0 |
| 128 KiB read | 2263.3 | 2113.9 |

[Firecracker restore](restore.json) used a fresh process for each of 12
restores from one local 256 MiB full snapshot. One inspection run warmed caches.
The file backend uses [private mappings](https://github.com/firecracker-microvm/firecracker/blob/v1.19.0/src/vmm/src/vstate/memory.rs#L1103-L1116).
The snapshot took 135.3 ms to create once on tmpfs. Median load and resume API
time was 12.8 ms. Median process launch through a verified serial ping was
24.9 ms, including the API call. The first true took an additional 9.2 ms.
In the separate inspection run, process PSS rose from 3.3 MiB paused to
15.2 MiB after ping and 19.3 MiB after true. These figures exclude the cost
of keeping the snapshot itself. [Running true before saving](restore-warm.json)
gave 20.3 ms to ping and 8.2 ms for the first true in a second series.
One snapshot per series is insufficient to establish a prewarming effect.
Bloodboxer has no restore or networking implementation to compare yet.

## Reproduce

Use the [boot and disk prerequisites](../../docs/guide.md) on a dedicated x86-64
Linux KVM host. Use trusted inputs only. The shell commands below assume a
local Firecracker v1.19.0 binary supplied through FC and an earlier Bloodboxer
binary supplied through BASE for the two legacy comparisons. BASE was the
pre-loader build. Omit that flag to compare only current binaries. The
initramfs builder now includes optional initcall diagnostics. Its hash can
differ from the original smoke fixture. Each JSON file records the exact
input hashes used within that comparison.

```sh
./scripts/prepare-commands.sh
./scripts/prepare-disk.sh
./scripts/prepare-cpu.sh
cd build/boot-fixture
for line in cmdline quiet-cmdline; do
    ./scripts/benchmark-boot.py --bloodboxer ./bloodboxer --baseline "$BASE" \
        --firecracker "$FC" --kernel vmlinux --initramfs init.cpio --cmdline "tests/$line" --runs 12
done
./scripts/benchmark-boot.py --bloodboxer ./bloodboxer --firecracker "$FC" \
    --kernel vmlinux --initramfs init.cpio --cmdline tests/minimal-cmdline --thp --runs 12
./scripts/benchmark-boot.py --bloodboxer ./cpu-profile --firecracker "$FC" \
    --kernel vmlinux --initramfs init.cpio --cmdline tests/minimal-cmdline --cpu-experiment --runs 10
./scripts/benchmark-commands.py --firecracker "$FC" --transport vsock --disk --boots 6 --count 100
./scripts/benchmark-commands.py --firecracker "$FC" --transport vsock --disk --boots 6 --count 100 --thp
BB_TEST_CPU=pmu-off ./scripts/benchmark-commands.py --bloodboxer ./cpu-profile \
    --firecracker "$FC" --transport vsock --disk --boots 6 --count 100 --thp
./scripts/benchmark-block.py --firecracker "$FC" --runs 6
./scripts/benchmark-restore.py --firecracker "$FC" --runs 12
./scripts/benchmark-restore.py --firecracker "$FC" --runs 12 --prewarm
```

For separate phase measurements, add `--profile` and use `--runs 6` on the
boot comparisons. This requires tracefs access, function tracing, the listed
kernel functions and the KVM entry event. The harness uses a temporary trace
instance limited to the launcher and descendants. For guest initcalls use
`--profile --cmdline tests/initcalls-cmdline --thp --runs 3`. The CPU test
build and its two experiments are for Intel hardware only.
