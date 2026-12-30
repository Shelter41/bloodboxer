<h1 align="center">
  <img src=".github/assets/bloodboxer.png" alt="BloodBoxer" width="600">
</h1>

Bloodboxer is a standalone x86-64 Linux microVM monitor written in
[Blood](https://blood-lang.org/) with a C layer for the Linux ABI.
It boots Linux directly on KVM with one vCPU and 256 MiB of RAM.

**Developer alpha.** Use trusted guests on an isolated test host.
Bloodboxer supports a [subset of the Firecracker API](docs/guide.md#snapshots-and-the-control-api)
and uses its own snapshot format.

## Benchmark highlights

Bloodboxer took **76% less time than Firecracker** to repeat a full
snapshot of an idle guest. It skips zero pages when saving RAM, so the
benefit shrinks as guest memory fills.

Selected median times on an Intel Core i7-7700 with Linux 7.1.6 and a
Linux 6.1.155 guest. Lower is better.

| Workload | Bloodboxer | Firecracker v1.19.0 | Time saved |
| --- | ---: | ---: | ---: |
| Repeat full snapshot, idle guest | **15.34 ms** | 63.62 ms | 75.9% |
| First full snapshot, transparent huge pages | **18.13 ms** | 69.00 ms | 73.7% |
| First full snapshot, default pages | **82.39 ms** | 139.66 ms | 41.0% |
| API restore to first ping, default pages | **10.19 ms** | 11.66 ms | 12.6% |
| Vsock ping, 5 ms gap | **375.53 µs** | 494.27 µs | 24.0% |
| Vsock shell echo, persistent shell, 5 ms gap | **410.00 µs** | 539.46 µs | 24.0% |
| Serial shell output, 256 bytes | **2893.10 µs** | 3410.50 µs | 15.2% |

The [earlier build](benchmarks/intel-serial/README.md) supplied the serial
and snapshot results. Snapshots used RAM-backed storage. The [newer
build](benchmarks/intel-notify/README.md) used default vsock signal delivery.
The timer excludes the 5 ms gap. Firecracker led on continuous vsock
traffic. [See all results and raw samples](benchmarks/README.md).

## Quickstart

On x86-64 Linux with read/write access to `/dev/kvm`, install
[the build prerequisites](docs/guide.md#build-and-run). The build script
fetches and verifies the pinned Blood compiler.

```sh
./scripts/build.sh
./build/bloodboxer probe
./build/bloodboxer hello
```

The built-in guest prints `Hello from Bloodboxer!` without a disk or kernel image.

## Documentation

- [Boot Linux](docs/guide.md#boot-linux) with an initramfs or a [writable ext4 root disk](docs/guide.md#boot-a-writable-root-disk).
- Connect over [virtio-vsock](docs/guide.md#persistent-virtio-vsock-stream) or [TAP networking](docs/guide.md#guest-networking).
- [Pause, snapshot and restore a VM](docs/guide.md#snapshots-and-the-control-api) through the built-in HTTP API.
- [Explore the implementation and tests](docs/development.md) or [contribute](CONTRIBUTING.md).

[Roadmap](ROADMAP.md) · [Apache 2.0 license](LICENSE)
