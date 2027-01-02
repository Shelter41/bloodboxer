<h1 align="center">
  <img src=".github/assets/bloodboxer.png" alt="Bloodboxer" width="520">
</h1>

<p align="center">
  <b>MicroVMs for AI agent sandboxes, written in <a href="https://blood-lang.org/">Blood</a>.</b><br>
  Each VM can grow when it works, shrink when it rests and hibernate when it's idle.
</p>

<p align="center">
  <a href="https://github.com/Shelter41/bloodboxer/releases/latest"><img src="https://img.shields.io/github/v/release/Shelter41/bloodboxer" alt="Latest release"></a>
  <a href="https://github.com/Shelter41/bloodboxer/actions/workflows/test.yml"><img src="https://github.com/Shelter41/bloodboxer/actions/workflows/test.yml/badge.svg?branch=main" alt="Tests"></a>
  <a href="LICENSE"><img src="https://img.shields.io/github/license/Shelter41/bloodboxer" alt="Apache 2.0 license"></a>
</p>

Bloodboxer boots Linux directly on KVM. One executable of about 1 MB runs the VM,
serves a [Firecracker-style API](docs/api-compatibility.md) and saves or
restores snapshots. You don't need a cluster or another VMM.

## Try it

On x86-64 Linux with read and write access to `/dev/kvm`:

```sh
curl -fsSL https://github.com/Shelter41/bloodboxer/releases/latest/download/bloodboxer-linux-x86_64.tar.gz | tar xz
./bloodboxer-linux-x86_64/bloodboxer hello
```

This starts a tiny built-in guest, which prints `Hello from Bloodboxer!`
and exits. It needs no kernel or disk image. Next, [boot Linux](#boot-linux).

> [!WARNING]
> **Developer alpha.** Use trusted guests on an isolated test host.
> Bloodboxer has had no independent security review, and the Blood compiler is pre-alpha.

## Compared with Firecracker

Medians against Firecracker v1.19.0 on the same Intel i7-7700. **Bold** is better.

| | Bloodboxer | Firecracker |
| --- | ---: | ---: |
| [Host memory for 50 sandboxes, 5 of them busy](benchmarks/intel-reservation/README.md) ¹ | **8.40 GiB** | 15.14 GiB |
| [Pause while saving a running 1 GiB VM](benchmarks/intel-latency/README.md) ² | **11.2 ms** | 38.4 ms |
| [Time until that save is complete](benchmarks/intel-latency/README.md) ² | 57.5 ms | **37.1 ms** |
| [Restore 25 VMs at once, to the first command reply](benchmarks/intel-clones/README.md) | **51.3 ms** | 72.3 ms |
| [Restore a 16 GiB VM, to the first reply](benchmarks/intel-memory/README.md) | 13.2 ms | **10.4 ms** |
| [Run `/bin/true` in a warm VM](benchmarks/intel-linux/README.md) | 445 µs | **437 µs** |

¹ Bloodboxer's VMs grow from 512 MiB to 4 GiB on demand. Firecracker's have a fixed 4 GiB.<br>
² Bloodboxer saves in the background while the VM keeps running. Firecracker saves its first tracked Diff while the VM is paused.

The rows come from separate experiments and builds, with snapshots on
RAM-backed storage. See the [highlights](benchmarks/highlights.md) for
charts and the [full index](benchmarks/README.md) for raw samples and
steps to reproduce them.

![Host memory across 10, 25 and 50 live sandboxes, with Bloodboxer's elastic VMs and Firecracker's fixed 4 GiB VMs](.github/assets/intel-reservation.png)

## What it does

- **Elastic memory.** [Grow and shrink](docs/guide.md#resize-guest-memory-live) a running VM,
  [automatically](docs/guide.md#optional-memory-autoscaling) if you like, and
  [share one budget](docs/guide.md#share-a-host-memory-budget) between VMs.
- **Hibernation.** [Idle VMs](docs/guide.md#automatic-hibernation) save themselves and exit,
  then wake on the next API call or serial input.
- **Snapshots.** [Background](docs/guide.md#asynchronous-snapshots) and
  [incremental](docs/guide.md#incremental-snapshots) saves, and experimental
  [moves between Intel and AMD hosts](docs/portable.md).
- **Fast clones.** [Copy-on-write disks](docs/guide.md#copy-on-write-disks),
  [paired disk and RAM checkpoints](docs/guide.md#paired-disk-and-ram-checkpoints) and
  [prepared clones](docs/guide.md#single-use-prepared-clones) with fresh metadata.
- **Isolation.** Seccomp filters are always on. An [optional launcher](SECURITY.md#run-a-jailed-api)
  adds an unprivileged user, private namespaces and resource limits.
- **The usual devices.** Up to 8 vCPUs and 16 GiB of RAM, with a virtio disk,
  network, vsock and serial console.

[Features and limits](docs/features.md) has the details, including which
features don't work together yet.

## Boot Linux

With Docker, curl and cpio installed on a KVM host, clone the repository
and run the smoke test. It verifies a pinned kernel, builds a small
initramfs, boots the guest and checks that it reaches userspace.

```sh
git clone https://github.com/Shelter41/bloodboxer.git
cd bloodboxer
./scripts/test-linux.sh --kvm
```

To boot your own kernel and initramfs, run this from the repository. Here
and below, `bloodboxer` is the downloaded executable on your `PATH`.

```sh
bloodboxer linux ./vmlinux ./init.cpio "$(cat tests/cmdline)"
```

Linux gets one vCPU and 256 MiB unless you set `BLOODBOXER_VCPUS` and
`BLOODBOXER_MEMORY_MIB`. The [running guide](docs/guide.md#boot-linux) covers
kernel requirements, writable disks, networking and live resizing.

## Control API

The built-in HTTP server manages one VM through a Unix socket. It implements
a [subset of the Firecracker v1.19.0 API](docs/api-compatibility.md).
Clients can supply host file paths, so only give trusted callers access.

```sh
bloodboxer --api-sock ./api.sock
```

In a second terminal in the same directory, query the VM state.

```sh
curl --unix-socket ./api.sock http://localhost/
```

```json
{"id":"anonymous-instance","app_name":"Bloodboxer","vmm_version":"0.2.0","state":"Not started"}
```

Set the machine and boot source, then send `InstanceStart` to `PUT /actions`.
See the [request guide](docs/guide.md#snapshots-and-the-control-api) for the
full sequence, including snapshots and restore.

## Supported systems

The release needs x86-64 Linux with KVM and glibc 2.28 or newer.
[Tested](docs/development.md#release) on Ubuntu 20.04 to 24.04, Debian 11
to 13 and AlmaLinux 8 and 9. On Ubuntu 20.04 and 22.04 and Debian 11,
set [`BLOODBOXER_PAUSE_CLOCK=elapsed`](docs/guide.md#guest-time-while-paused)
to use the control API. Their kernels cannot freeze guest time.

## Build from source

Building requires glibc, Clang 16 or newer, Linux UAPI and libc development
headers, curl, tar and coreutils. The script downloads and verifies the
pinned Blood 0.0.25 compiler.

```sh
./scripts/build.sh
./build/bloodboxer hello
```

Run `./scripts/test.sh` for the build, lint and unit tests. Without KVM,
`./scripts/test-linux.sh --tcg` checks a software-emulated boot.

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

## Learn more

[Running guide](docs/guide.md) · [Features and limits](docs/features.md) · [Security](SECURITY.md) · [Roadmap](ROADMAP.md) · [Development](docs/development.md) · [Contributing](CONTRIBUTING.md)

Looking for hosted sandboxes? Visit **[guplet.com](https://guplet.com)**.

## Star history

<a href="https://www.star-history.com/?repos=Shelter41%2Fbloodboxer&amp;type=date&amp;legend=top-left">
  <picture>
    <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=Shelter41/bloodboxer&amp;type=date&amp;legend=top-left&amp;theme=dark">
    <img alt="Cumulative GitHub stars for Bloodboxer over time" src="https://api.star-history.com/chart?repos=Shelter41/bloodboxer&amp;type=date&amp;legend=top-left">
  </picture>
</a>
