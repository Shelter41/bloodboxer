# Live memory growth on Intel KVM

Bloodboxer grew a running two-vCPU Linux guest from 2 to 8 GiB in a
median **115.9 ms**. With 1408 MiB already touched by the test process,
the median was **117.9 ms**. Both measurements end when the device
reports that all requested blocks are plugged. Linux can take longer
to make those blocks available to applications.

## Comparison

An Intel Core i7-7700 with 39 physical address bits ran Linux 7.1.6.
Both VMMs used the same Linux 6.1.155 guest, static initramfs,
`memhp_default_state=online`, 2048 MiB boot memory and a 14336 MiB pool.
Bloodboxer used Blood 0.0.25, the host CPU profile and two Blood threads.

**The reference is a patched Firecracker v1.19.0 build.** The stock
release returned HTTP 400 on the resize with an inactive device. Its
512 GiB region starts outside this CPU's address space. The reference
build reduces the 64-bit MMIO window from 256 to 128 GiB so the pool
starts at 384 GiB. Bloodboxer places it at 32 GiB. The reference used
Rust 1.100.1, the GNU target, release optimization and thin LTO. This
target uses an empty seccomp policy. Use it only on an isolated test host.
These measurements do not establish a speedup over the stock release on
machines where the stock layout works.

| 2 → 8 GiB, median | Bloodboxer | Patched Firecracker | Reduction |
| --- | ---: | ---: | ---: |
| Device plugged | 115.9 ms | 133.5 ms | 13.2% |
| Device plugged with 1408 MiB held | 117.9 ms | 140.8 ms | 16.3% |
| Guest capacity and worker checked | 122.2 ms | 139.3 ms | 12.3% |
| Guest checked with 1408 MiB held | 124.7 ms | 146.9 ms | 15.1% |

[Raw timings and hashes](paired.json) include eight fresh boots per
VMM per case, alternating VMM order between rounds. Each timer starts
before PATCH. The median time to HTTP acknowledgement was 0.176 ms for
Bloodboxer and 0.242 ms for the reference without pressure. The device
timer includes GET polling with 1 ms sleeps. The guest check uses a
serial round trip, waits for the worker counter to advance, and allows
64 MiB of variation in the increase in Linux MemTotal. It retries every
5 ms. The timer excludes boot, preparation of the working set, and later
verification writes. Device time ranged from 106.2 to 143.2 ms for
Bloodboxer and 123.8 to 213.8 ms for the reference without pressure.
The earlier Bloodboxer build had no memory device to benchmark.

## Correctness

In a [separate run](verified.json), the same process kept counting at
2, 4, 8 and 16 GiB. Linux reported 1991, 4039, 8135 and 16327 MiB on
both VMMs. At 8 GiB, PID 1 wrote a pattern to every 4 KiB page in a
6 GiB allocation. It checked the pattern at 8 GiB, again at 16 GiB and
after pause and resume. The driver also checks invalid targets and retries.
The [one-vCPU pressure test](single.json) and [eight-vCPU direct growth
test](smp.json) passed on both VMMs. These are individual checks.

The Bloodboxer config-file test requested 512 MiB, then zero. Linux
retained 4 MiB after three seconds. The next request for 1024 MiB
succeeded. A rollback must observe the actual plugged amount before
releasing host capacity. This build predates [snapshot support for resized
VMs](../intel-hotplug-snapshots/README.md).

## Reproduce

Run `./scripts/prepare-hotplug.sh` from the checkout with Docker, curl
and cpio. On a host that can address Firecracker's stock region use the
release binary and record that difference. To repeat the 39-bit test,
run `./scripts/build-hotplug-reference.sh /path/to/firecracker` with a
local upstream checkout containing v1.19.0. The helper builds from the
pinned commit in a temporary directory. It needs a Linux GNU Rust build
environment, the pinned toolchain, libclang, libseccomp 2.6 development
files, Git, Python 3 and binutils.

From the prepared `build/boot-fixture` on an isolated x86-64 KVM host
with Python 3 and sufficient free RAM, run the following.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/test-hotplug.py --case timings --firecracker ./firecracker-384 --runs 8 >paired.json
./scripts/test-hotplug.py --case steps --firecracker ./firecracker-384 >verified.json
./scripts/test-hotplug.py --case pressure --firecracker ./firecracker-384 --vcpus 1 >single.json
./scripts/test-hotplug.py --case direct --firecracker ./firecracker-384 --vcpus 8 >smp.json
```

See the [API guide](../../docs/guide.md#resize-guest-memory-live) and
[test driver](../../scripts/test-hotplug.py).
