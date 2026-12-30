<h1 align="center">
  <img src=".github/assets/bloodboxer.png" alt="Bloodboxer" width="520">
</h1>

**Bloodboxer** is a standalone microVM monitor for x86-64 Linux, written in
[Blood](https://blood-lang.org/) with a C layer for the Linux ABI. It boots
Linux directly on KVM. One executable runs the VM, serves the control API
and saves or restores snapshots. No cluster or other VMM is required.

[Quickstart](#quickstart) · [Benchmarks](#benchmarks) · [Control API](#control-api) · [How it works](#how-it-works) · [Roadmap](ROADMAP.md)

> [!WARNING]
> **Developer alpha.** Use trusted guests on an isolated test host.
> Bloodboxer has no production isolation guarantee. The Blood compiler is pre-alpha.

## What runs today

| Component | Current support |
| --- | --- |
| Machine | One x86-64 vCPU and 256 MiB of RAM. Tested on Intel KVM. |
| Linux boot | Uncompressed ELF kernel with an [initramfs](docs/guide.md#boot-linux) or a [writable ext4 root disk](docs/guide.md#boot-a-writable-root-disk). |
| Storage | One virtio-block drive with read, write, flush and online capacity growth. |
| Guest I/O | Serial console or one guest-initiated [virtio-vsock stream](docs/guide.md#persistent-virtio-vsock-stream) to host port 5000. |
| Networking | One [virtio-net interface](docs/guide.md#guest-networking) backed by a host TAP device. |
| Snapshots | Full snapshots of a paused serial guest, sparse RAM files and private file-backed restore. Live TAP and vsock connections cannot be saved. |

## Quickstart

On x86-64 Linux, check that your user can read and write `/dev/kvm`.
Building requires glibc, Clang 16 or newer, Linux UAPI and libc development
headers, curl, tar and coreutils. The build script downloads and verifies
the pinned Blood 0.0.25 compiler.

```sh
git clone https://github.com/Shelter41/bloodboxer.git
cd bloodboxer
./scripts/build.sh
./build/bloodboxer probe
./build/bloodboxer hello
```

The built-in guest prints `Hello from Bloodboxer!` and exits. It needs
no kernel or disk image.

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

See the [running guide](docs/guide.md) for kernel requirements, container
builds, writable disks and networking.

## Benchmarks

These selected workloads had lower median latency on Bloodboxer than on
Firecracker v1.19.0. Both VMMs ran on an Intel Core i7-7700 with Linux
7.1.6, one vCPU, 256 MiB of RAM and a Linux 6.1.155 guest. Bloodboxer
used its Intel no-PMU profile. Firecracker used its default CPU settings.

### Snapshots and restore

![An idle guest's repeated full snapshot took 15.34 ms on Bloodboxer and 63.62 ms on Firecracker. The chart also compares first saves and API restore.](.github/assets/intel-snapshots.png)

Bloodboxer scans guest RAM and skips zero pages when writing a full
snapshot. **Repeated saves of an idle guest took 76% less time.** The
advantage disappeared when the guest filled 208 MiB with nonzero data.
These tests used RAM-backed storage with warm caches. Save timing starts
after pause. Restore timing runs from the API request to the first verified ping.

### Guest requests

![With 5 ms between requests, vsock ping and persistent shell echo each took 24% less time on Bloodboxer. A continuous 256-byte serial reply took 15.2% less time.](.github/assets/intel-round-trips.png)

The host measured each request through the complete reply, excluding the
5 ms gap. The echo test reused a running shell. With continuous vsock
traffic, Firecracker led all nine medians against Bloodboxer's default
signal delivery. The [experimental Blood worker](docs/guide.md#experimental-vsock-notifications)
reduced continuous ping latency but increased CPU use and p95 latency.

<details>
<summary>Exact medians and time saved relative to Firecracker</summary>

| Workload | Bloodboxer | Firecracker v1.19.0 | Time saved |
| --- | ---: | ---: | ---: |
| Repeat full snapshot, idle guest | **15.34 ms** | 63.62 ms | 75.9% |
| First full snapshot, transparent huge pages | **18.13 ms** | 69.00 ms | 73.7% |
| First full snapshot, default pages | **82.39 ms** | 139.66 ms | 41.0% |
| API restore to first ping, default pages | **10.19 ms** | 11.66 ms | 12.6% |
| Vsock ping, 5 ms gap | **375.53 µs** | 494.27 µs | 24.0% |
| Vsock shell echo, persistent shell, 5 ms gap | **410.00 µs** | 539.46 µs | 24.0% |
| Serial shell output, 256 bytes | **2893.10 µs** | 3410.50 µs | 15.2% |

</details>

The [snapshot and serial tests](benchmarks/intel-serial/README.md) ran
before the optional vsock worker was added. The [vsock tests](benchmarks/intel-notify/README.md)
used the newer build with signal delivery. See [all benchmark reports](benchmarks/README.md)
for raw samples, build hashes and reproduction steps. Regenerate the charts
with [uv](https://docs.astral.sh/uv/) and `./scripts/plot-benchmarks.py`.

## Control API

The built-in HTTP server manages one VM through a Unix socket. It implements
a [subset of the Firecracker API](docs/guide.md#snapshots-and-the-control-api).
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
{"app_name":"Bloodboxer","state":"Not started"}
```

Configure the machine and boot source, then send `InstanceStart` to
`PUT /actions`. Use `PATCH /vm` to pause or resume. The
[snapshot integration test](scripts/test-snapshot.py) shows a complete
save and restore sequence. Bloodboxer uses its own snapshot format.
For disk guests, copy the backing disk while paused and give each restored
VM a private writable copy.

## How it works

- [Linear types](ownership.blood) make the compiler check that each KVM
  handle, memory mapping and device file has an owner responsible for cleanup.
- [Blood services](device_io.blood) let the same virtio queue code run
  against Linux or in-memory test devices. [Queue tests](queue_tests.blood)
  enforce zero Blood heap allocations during request processing.
- The [vCPU loop](linux.blood) routes device events. The optional
  [vsock task](notify.blood) polls the host socket and transmit queue.
  [C bindings](kvm_linux.c) handle KVM ioctls and Linux file descriptors.

## Testing and contributing

Run `./scripts/test.sh` for the build, lint and unit tests. On Linux x86-64
it also checks the native API and simulated KVM calls. Without KVM, use
`./scripts/test-linux.sh --tcg` for a separate software-emulated boot check.

[Development guide](docs/development.md) · [Contributing](CONTRIBUTING.md) · [Roadmap](ROADMAP.md) · [Apache 2.0 license](LICENSE)
