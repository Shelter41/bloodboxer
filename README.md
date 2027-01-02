<h1 align="center">
  <img src=".github/assets/bloodboxer.png" alt="Bloodboxer" width="520">
</h1>

**Bloodboxer** is a standalone microVM monitor for x86-64 Linux, written in
[Blood](https://blood-lang.org/) with a [small native layer](docs/development.md#linux-abi-checks-and-remaining-native-code). It boots
Linux directly on KVM. One executable runs the VM, serves the control API
and saves or restores snapshots. No cluster or other VMM is required.

For hosted AI agent sandboxes, visit **[guplet.com](https://guplet.com)**.

[Quickstart](#quickstart) · [Benchmarks](#benchmarks) · [Control API](#control-api) · [How it works](#how-it-works) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md) · [Star history](#star-history)

> [!WARNING]
> **Developer alpha.** Use trusted guests on an isolated test host.
> Bloodboxer has no production isolation guarantee. The Blood compiler is pre-alpha.

## What runs today

| Component | Current support |
| --- | --- |
| Host isolation | Linux seccomp filters are on by default. The [optional systemd launcher](SECURITY.md#run-a-jailed-api) adds unprivileged execution, private namespaces, resource limits and TAP filtering. [Tests and timings](benchmarks/intel-security/README.md). Independent review pending. |
| Machine | [1–8 vCPUs and 256 MiB to 16 GiB of RAM](docs/guide.md#boot-linux). Tested on Intel Core i7-7700 and [AMD Ryzen 7 3700X](docs/amd-kvm.md) with KVM. Multiple vCPUs require an SMP guest with ACPI. |
| CPU scheduling | [Opt-in host CPU bursts](docs/guide.md#adaptive-host-cpu-budget) for a delegated cgroup with a finite ceiling, plus boot-time sizing and guest CPU hotplug. |
| Live memory resize | [Grow and shrink](docs/guide.md#resize-guest-memory-live) Linux guests with virtio-mem. Tested [growth to 16 GiB](benchmarks/intel-hotplug/README.md) and [8 → 4 → 2 → 8 GiB](benchmarks/intel-memory-resize/README.md) without a reboot. |
| Free-page reporting | [Opt in](docs/guide.md#return-free-pages-to-the-host) to let Linux return unused pages to the host while keeping the same guest RAM size. [Host PSS fell from 823 to 141 MiB](benchmarks/intel-reclaim/README.md) after the guest freed 704 MiB. |
| Automatic hibernation | [Idle, suspend and hibernate](docs/guide.md#automatic-hibernation) on configurable timers. Release the VM process and wake through the API or serial input pipe. Opt-in for non-jailed guests without vsock or dirty tracking. |
| Elastic reservations | [One profile](docs/guide.md#elastic-sandbox-reservations) combines the boot guarantee, burst limit, autoscaling and free-page reporting. [Continuous growth and 50 concurrent bursts](benchmarks/intel-bursts/README.md). |
| Host memory pool | [Share a budget](docs/guide.md#share-a-host-memory-budget) across standalone VMs. Reserve minimums, admit bursts and reclaim idle capacity under pressure. [Four-VM comparison](benchmarks/intel-pool/README.md). |
| Memory autoscaling | [Opt in](docs/guide.md#optional-memory-autoscaling) to grow under pressure and release RAM after a quiet period. Requires a guest reporter. [Test results](benchmarks/intel-autoscale/README.md). |
| Linux boot | Uncompressed ELF kernel with an [initramfs](docs/guide.md#boot-linux) or a [writable ext4 root disk](docs/guide.md#boot-a-writable-root-disk). |
| Storage | One virtio-block drive with read, write, flush and online capacity growth. [Copy-on-write disk clones](docs/guide.md#copy-on-write-disks) on reflink-capable filesystems. |
| Guest I/O | Serial console or one guest-initiated [virtio-vsock stream](docs/guide.md#persistent-virtio-vsock-stream) to host port 5000. [Optional request multiplexing](docs/guide.md#persistent-command-channel) for trusted agents. |
| Networking | One [virtio-net interface](docs/guide.md#guest-networking) with a host TAP, optional fixed MAC and [V2 guest metadata](docs/guide.md#networked-clones). |
| Prepared clones | [Claim a paused jail once](docs/guide.md#single-use-prepared-clones) with fresh V2 metadata, a private writable disk and disposable storage. Optional [combined identity and metadata delivery](docs/guide.md#combined-activation-and-batch-clients) and batched claims. |
| Paired checkpoints | [Capture RAM and disk together](docs/guide.md#paired-disk-and-ram-checkpoints) and restore with a fresh writable disk. [50 networked elastic clones](benchmarks/intel-checkpoint/README.md) reached a verified reply in 141 ms median versus 166 ms on Firecracker. |
| Snapshots | [Portable Intel ↔ AMD snapshots](docs/portable.md) (experimental), sparse full snapshots, [bounded background copy finalization](docs/guide.md#finalizing-a-background-copy), [incremental saves](docs/guide.md#incremental-snapshots) and private file-backed restore for paused serial guests. [Resized VMs](benchmarks/intel-hotplug-snapshots/README.md) support synchronous saves. Networked guests support synchronous Full saves with a replacement TAP on restore. Vsock saves remain unsupported. |

## Quickstart

On x86-64 Linux, check that your user can read and write `/dev/kvm`.
Then download the latest release and start the built-in guest.

```sh
curl -fsSL https://github.com/Shelter41/bloodboxer/releases/latest/download/bloodboxer-linux-x86_64.tar.gz | tar xz
./bloodboxer-linux-x86_64/bloodboxer hello
```

It prints `Hello from Bloodboxer!` and exits. It needs no kernel or disk
image. The binary needs glibc 2.28 or newer.
[Tested](docs/development.md#release) on Ubuntu 20.04 to 24.04, Debian 11
to 13 and AlmaLinux 8 and 9. On Ubuntu 20.04 and 22.04 and Debian 11,
set [`BLOODBOXER_PAUSE_CLOCK=elapsed`](docs/guide.md#guest-time-while-paused)
to use the control API. Their kernels cannot freeze guest time.

### Build from source

Building requires glibc, Clang 16 or newer, Linux UAPI and libc development
headers, curl, tar and coreutils. The build script downloads and verifies
the pinned Blood 0.0.25 compiler. Running the Linux binary requires seccomp
filter support with thread synchronization.

```sh
git clone https://github.com/Shelter41/bloodboxer.git
cd bloodboxer
./scripts/build.sh
./build/bloodboxer probe
./build/bloodboxer hello
```

### Boot Linux

With Docker, curl and cpio installed, run the Linux smoke test on a KVM
host. The script verifies a pinned kernel, builds a small initramfs, boots
the guest and checks that it reaches userspace and reboots.

```sh
./scripts/test-linux.sh --kvm
```

To boot your own kernel and initramfs from the repository root, run

```sh
./build/bloodboxer linux ./vmlinux ./init.cpio "$(cat tests/cmdline)"
```

Linux defaults to one vCPU and 256 MiB. For four vCPUs and 4 GiB, use
an SMP kernel with ACPI enabled and the following command.

```sh
BLOODBOXER_VCPUS=4 BLOODBOXER_MEMORY_MIB=4096 ./build/bloodboxer linux ./vmlinux ./init.cpio "$(cat tests/smp-cmdline)"
```

The API accepts `vcpu_count` and `mem_size_mib` in `PUT /machine-config` and pre-boot `PATCH /machine-config`.
Restore recovers both values. Set `BLOODBOXER_ONLINE_VCPUS=auto` to size
the initial Linux CPU set from affinity and visible cgroup v2 quotas.
A [guest helper](docs/guide.md#cpu-budgets-and-bursts) can bring existing
CPUs online for one command. The hardware CPU maximum stays fixed. For [live memory resize](docs/guide.md#resize-guest-memory-live),
boot at the minimum RAM you want to keep and configure a virtio-mem pool.
Use `./scripts/resize-memory.py --api-sock ./api.sock --total-mib 4096 --wait 10`
to request 4 GiB total. Shrink depends on Linux releasing the pages.

See the [running guide](docs/guide.md) for kernel requirements, container
builds, writable disks and networking.

## Benchmarks

[Activation and snapshot results](benchmarks/intel-latency/README.md)
compare Bloodboxer, the previous build and Firecracker v1.19.0 on the
same Intel i7-7700 with RAM-backed storage. At 50 prepared guests the
batched client reached a first verified command in **86.19 ms** median,
versus 85.04 ms on the previous build with the same staged helper and
100.41 ms on Firecracker. Preparing the jails took another 1.26 seconds
per guest at the median, outside the activation timer.

On a separate 1 GiB guest, the new synchronous Full writer took **39.57 ms**
versus 325.40 ms previously. Firecracker's directly restorable first Diff
took **37.09 ms**. The chart uses synchronous saves for completion and
Bloodboxer's optional asynchronous writer for interruption. Its base save
interrupted the guest for **11.23 ms** and finished in **57.46 ms**.

![First verified commands, synchronous save time and guest interruption compared with Firecracker's tracked first Diff](.github/assets/intel-latency.png)

[Hibernation on Intel KVM](benchmarks/intel-hibernate/README.md) reduced
process PSS from **107.17 MiB to 1.22 MiB** for a guest holding 64 MiB
of extra data. Wake through the first verified command took **34.71 ms**
at the median versus 37.74 ms for a scripted Firecracker restore.
The snapshot itself used 97.07 MiB on RAM-backed storage, outside PSS.

The [original isolated cloning tests](benchmarks/intel-isolated/README.md)
also cover cold launches and repeated commands at up to 100 guests.

See the [initial seccomp comparison](benchmarks/intel-security/README.md)
for the previous launcher. The older results below predate built-in filters.

The [Linux rewrite](benchmarks/intel-linux/README.md) kept the median
warm `/bin/true` round trip at **445 µs** on one vCPU with vsock and an
initramfs. Firecracker v1.19.0 measured 437 µs. At p99 the rewrite took
479 µs, the previous build took 483 µs and Firecracker took 523 µs.
The earlier experiments below use different guests and workloads.

[Copy-on-write Ubuntu disks](benchmarks/intel-cow/README.md) took **3.91 ms**
to create individually, compared with 90.13 ms for a regular copy on the
same RAM-backed XFS test volume. With 50 networked guests restoring together,
the median time from disk creation through the first command and synced
write was **197.29 ms** on Bloodboxer and **232.23 ms** on Firecracker.
Both used reflinks. Each clone used 84 KiB of private file data after shutdown.

![Time from VMM launch to the first network command reply for 1, 10 and 25 simultaneous restores](.github/assets/intel-clones.png)

With 25 [networked clones](benchmarks/intel-clones/README.md) starting together,
the median time from VMM launch to first command reply was **51.33 ms**
for Bloodboxer and **72.29 ms** for Firecracker. Each guest fetched fresh
metadata before running a fixed executable. Firecracker ran the command
itself slightly faster. These results cover a warm template on one Intel host.

In the [CPU burst tests](benchmarks/intel-cpu/README.md), a busy four-vCPU
VM borrowed two extra CPUs on an otherwise idle host. Its warm command
p95 fell from **54.69 to 14.91 ms**, close to Firecracker's 14.94 ms
with the same policy. With nine busy neighbors, restricting the background
group increased p95 for a separate interactive VM. Bursting stays opt-in.

In the [CPU budget and density tests](benchmarks/intel-density/README.md),
a busy guest with a two-CPU quota ran `/bin/true` at **9.93 ms p95** with
automatic sizing, down from 206.62 ms with all eight CPUs online.
Firecracker with two online measured 9.92 ms. At eight concurrent VMs,
automatic sizing increased latency for a quiet neighbour.

With eight vCPUs, [batching CPU exits](benchmarks/intel-scheduling/README.md)
cut median serial ping from **213 to 149 µs**. Firecracker measured 165 µs
and ran `/bin/true` faster over serial. Over vsock, the same command took
1.54 ms on Bloodboxer and 1.56 ms on Firecracker. Results varied across boots.

With eight busy vCPUs, Linux sometimes charged paused time to the guest
agent. [Freezing the guest clock](docs/guide.md#guest-time-while-paused)
cut the slowest first reply after resume from **189.2 to 28.2 ms** in
[24 trials](benchmarks/intel-resume/README.md). The median fell from
12.94 to 10.51 ms. Firecracker measured 11.83 ms with a 94.9 ms maximum.

The earlier [memory comparison](benchmarks/intel-memory/README.md) covers six
sizes from 256 MiB to 16 GiB on one Intel Core i7-7700. At **16 GiB**,
Bloodboxer saved a mostly idle VM in **84.3% less time**. Firecracker
restored it faster and led warm commands.

| Median at 16 GiB | Bloodboxer | Firecracker v1.19.0 |
| --- | ---: | ---: |
| Launch to disk-backed agent ready | 101.25 ms | 100.19 ms |
| Warm `/bin/true` over vsock | 375.11 µs | 365.17 µs |
| First full snapshot | 675.83 ms | 4,304.59 ms |
| Restore request to first serial reply | 13.23 ms | 10.39 ms |

Both VMMs requested transparent huge pages. The snapshot tests used
RAM-backed storage and a separate serial guest. Bloodboxer's sparse file
occupied 251 MiB. Savings depend on how much guest memory contains data.

The charts below show selected workloads from earlier builds where
Bloodboxer had lower median latency than Firecracker v1.19.0. Both VMMs
ran on an Intel Core i7-7700 with Linux 7.1.6, one vCPU, 256 MiB of RAM
and a Linux 6.1.155 guest. Bloodboxer used its Intel no-PMU profile.
Firecracker used its default CPU settings.

### Snapshot interruption

[Asynchronous saves](docs/guide.md#asynchronous-snapshots) let a paused VM
resume while a writer saves its frozen memory. With two vCPUs and 1 GiB
of RAM, the guest replied **10.23 ms** after the pause request. Publication
took **56.82 ms** from the save request. A 64 MiB delta interrupted the
guest for less time but took longer to finish than a synchronous delta.
See the [comparison and recovery tests](benchmarks/intel-persist/README.md).

![Guest interruption and save completion for both Bloodboxer modes and Firecracker](.github/assets/intel-persist.png)

### First command after restore

With a 1 GiB guest and the RAM file evicted from the host page cache,
[working set prefetch](benchmarks/intel-prefetch/README.md) cut the
median time from load request to completed `/bin/true` from **24.57 ms
to 20.02 ms**. Firecracker measured 25.35 ms. The same profile option
slowed warm 1 GiB restores, so demand paging remains the default.
Tests used RAM-backed storage.

### Incremental snapshots

![Incremental saves on a 1 GiB guest took 0.72 ms after one ping and 19.77 ms after rewriting 64 MiB.](.github/assets/intel-dirty.png)

After one ping, [saving only changed pages](benchmarks/intel-dirty/README.md)
cut Bloodboxer's median save from **57.56 ms to 0.72 ms**. Firecracker's
incremental save took **1.09 ms**. Tracking is opt-in. It raised the guest's
64 MiB rewrite time from 2.04 to 5.01 ms. Bloodboxer loaded four deltas
directly and replied in 12.32 ms. Firecracker replied in 10.26 ms after
a separate merge. These measurements used tmpfs.

### Earlier Full snapshots and restore

These historical runs use Firecracker Full. For fresh guests also see
the [tracked first Diff comparison](benchmarks/intel-latency/README.md).

![An idle guest's repeated full snapshot took 15.01 ms on Bloodboxer and 64.31 ms on Firecracker. The chart also compares first saves and API restore.](.github/assets/intel-snapshots.png)

Bloodboxer skips zero pages and writes long runs of populated pages
directly from paused RAM. **Repeated saves took 76.7% less time than
Firecracker when idle and 6.5% less with 208 MiB of nonzero data.**
The fill pattern favors the fast path. These tests used RAM-backed
storage with warm caches. Save timing starts after pause. Restore
timing runs from the API request to the first verified ping.

### Guest requests

![With 5 ms between requests, vsock ping took 26.8% less time and persistent shell echo took 25.2% less time on Bloodboxer. A continuous 256-byte serial reply took 15.2% less time.](.github/assets/intel-round-trips.png)

The host measured each request through the complete reply, excluding the
5 ms gap. The echo test reused a running shell. With continuous vsock
traffic, Firecracker led all nine medians against Bloodboxer's default
signal delivery. The [experimental Blood worker](docs/guide.md#experimental-vsock-notifications)
reduced continuous ping latency but increased CPU use and p95 latency.

<details>
<summary>Exact medians and time saved relative to Firecracker</summary>

| Workload | Bloodboxer | Firecracker v1.19.0 | Time saved |
| --- | ---: | ---: | ---: |
| Repeat full snapshot, idle guest | **15.01 ms** | 64.31 ms | 76.7% |
| Repeat full snapshot, 208 MiB fill | **69.69 ms** | 74.51 ms | 6.5% |
| First full snapshot, transparent huge pages | **17.47 ms** | 67.49 ms | 74.1% |
| First full snapshot, default pages | **81.97 ms** | 140.45 ms | 41.6% |
| API restore to first ping, default pages | **10.57 ms** | 11.48 ms | 8.0% |
| Vsock ping, 5 ms gap | **377.80 µs** | 516.00 µs | 26.8% |
| Vsock shell echo, persistent shell, 5 ms gap | **415.12 µs** | 555.21 µs | 25.2% |
| Serial shell output, 256 bytes | **2893.10 µs** | 3410.50 µs | 15.2% |

</details>

The [machine profile comparison](benchmarks/intel-machine/README.md) covers snapshots,
vsock, startup and CPU time. The minimal machine cut startup exits by 7%
without improving median time to readiness. The compatible machine remains
the default. The [serial measurements](benchmarks/intel-serial/README.md)
come from an earlier build. See [all reports](benchmarks/README.md) for raw
samples, hashes and reproduction steps. Regenerate the charts with
[uv](https://docs.astral.sh/uv/) and `./scripts/plot-benchmarks.py`.

## Control API

The built-in HTTP server manages one VM through a Unix socket. It implements
a [subset of the Firecracker v1.19.0 API](docs/api-compatibility.md).
See the [request guide](docs/guide.md#snapshots-and-the-control-api) and
[live comparison](benchmarks/intel-live-api/README.md) for tested behavior.
Start it in a private checkout with a free socket path. Clients can supply
host file paths, so restrict access to trusted callers.

```sh
./build/bloodboxer --api-sock ./api.sock
```

In a second terminal in the same directory, query the VM state.

```sh
curl --unix-socket ./api.sock http://localhost/
```

```json
{"id":"anonymous-instance","app_name":"Bloodboxer","vmm_version":"0.2.0","state":"Not started"}
```

Use `--id` to set the instance ID. `GET /version` reports the API target.
`GET /vm/config` exports the configured machine and devices.
Configure the machine and boot source, then send `InstanceStart` to
`PUT /actions`. Use `PATCH /vm` to pause or resume. By default, Bloodboxer
[freezes guest time](docs/guide.md#guest-time-while-paused) during pauses.
Set `BLOODBOXER_PAUSE_CLOCK=elapsed` to keep guest time advancing or
to run on a host without KVM vCPU TSC offset support. The
[snapshot integration test](scripts/test-snapshot.py) shows a complete
save and restore sequence. Bloodboxer uses its own snapshot format.
Restore reads the saved CPU profile and TSC rate automatically. For a new
VM that can move between Intel and AMD, pass the target's
[`probe-portable` report](docs/portable.md) as `BLOODBOXER_PEER` before
boot. A fresh VM without a peer uses the native CPU unless overridden.
Writable ext4 guests resumed in both directions at 1, 2 and 8 vCPUs.
Capture the disk while paused and give every clone its own writable
[reflink or private copy](docs/guide.md#copy-on-write-disks).

For vector workloads, opt in with [`BLOODBOXER_CPU=portable-avx2`](docs/portable.md#opt-in-to-avx2)
when both hosts report AVX2 support. See the
[four-way comparison](benchmarks/intel-avx2/README.md) with portable v2,
native Bloodboxer and Firecracker.

## How it works

- The [machine profile](docs/guide.md#machine-profiles) controls legacy
  devices. Blood also selects the CPU features exposed to the guest.
- [Linear types](ownership.blood) make the compiler check that each KVM
  handle, memory mapping and device file has an owner responsible for cleanup.
- [Blood services](device_io.blood) let the same virtio queue code run
  against Linux or in-memory test devices. [Queue tests](queue_tests.blood)
  enforce zero Blood heap allocations during request processing.
- The [device loop](linux.blood) serializes exits from all vCPUs. The optional
  [vsock task](notify.blood) polls the host socket and transmit queue.
  Blood issues [KVM requests](kvm.blood), [decodes exits](run.blood),
  manages [RAM mappings](mappings.blood) and [restores CPU state](cpu_snapshot.blood).
- The [Linux rewrite](benchmarks/intel-linux/README.md) cut host C code
  by 75%. The report compares nine stages with earlier builds and Firecracker.

## Testing and contributing

Run `./scripts/test.sh` for the build, lint and unit tests. On Linux x86-64
it also checks the native API and simulated KVM calls. Without KVM, use
`./scripts/test-linux.sh --tcg` for a separate software-emulated boot check.

[Development guide](docs/development.md) · [Contributing](CONTRIBUTING.md) · [Roadmap](ROADMAP.md) · [Apache 2.0 license](LICENSE)

## Star history

<a href="https://www.star-history.com/?repos=Shelter41%2Fbloodboxer&amp;type=date&amp;legend=top-left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=Shelter41/bloodboxer&amp;type=date&amp;legend=top-left&amp;theme=dark">
    <img alt="Cumulative GitHub stars for Bloodboxer over time" src="https://api.star-history.com/chart?repos=Shelter41/bloodboxer&amp;type=date&amp;legend=top-left">
  </picture>
</a>
