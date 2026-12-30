<h1 align="center">
  <img src=".github/assets/bloodboxer.png" alt="BloodBoxer" width="600">
</h1>

Bloodboxer is a standalone microVM monitor for x86-64 Linux. It boots Linux
directly on [KVM](https://docs.kernel.org/virt/kvm/api.html). The VM lifecycle,
Linux loader and virtio devices are written in [Blood](https://blood-lang.org/),
with a C layer for the Linux ABI. No cluster or other VMM is required to run it.

**Developer alpha.** The single-vCPU prototype has booted Linux 6.1.155 on
Intel KVM. Use an isolated development host and trusted fixtures only.
The compiler is pre-alpha and the VMM has no production isolation guarantee.

[Quickstart](#build-and-run) · [Boot Linux](#boot-linux) · [Control API](#snapshots-and-the-control-api) · [Benchmarks](#benchmark-reports) · [Roadmap](ROADMAP.md)

## What runs today

Boot a Linux guest with one vCPU and 256 MiB of RAM from an initramfs or
a [writable ext4 disk](#boot-a-writable-root-disk). The guest can use
[TAP networking](#guest-networking) and open a [vsock stream](#persistent-virtio-vsock-stream)
to the host. The built-in HTTP API can pause, resume and
[snapshot a serial guest](#snapshots-and-the-control-api). Snapshots
preserve RAM in a sparse file and require a separate copy of the disk.

Bloodboxer implements a [subset of the Firecracker API](#compatibility-reference).
Snapshot files are specific to Bloodboxer. Live TAP and vsock connections
cannot be saved.

## Command latency compared with Firecracker

We ran the same Linux 6.1.155 guest and ext4 image on an Intel Core i7-7700
with Linux 7.1.6 and KVM. Each cell shows **median / p95 in microseconds**
over five boots per configuration. Lower is faster.

| Request over vsock | Bloodboxer default | Bloodboxer worker | Firecracker v1.19.0 |
| --- | ---: | ---: | ---: |
| Ping, continuous | 87.84 / 96.36 | 71.98 / 110.77 | 71.29 / 114.56 |
| `/bin/true`, continuous | 376.26 / 403.96 | 360.24 / 391.11 | 366.51 / 420.13 |
| Ping, 5 ms gap | 375.53 / 437.33 | 503.02 / 559.14 | 494.27 / 567.04 |
| `/bin/true`, 5 ms gap | 1455.41 / 1728.61 | 1611.34 / 1809.02 | 1528.60 / 1687.48 |

The [experimental Blood worker](#experimental-vsock-notifications) reduced
median ping latency by 18% under continuous traffic. Its median came within
1 µs of Firecracker, well inside the variation across boots. **Signal
delivery remains the default.** It had lower ping p95, used less CPU per
request and delivered lower medians on all nine workloads with a 5 ms gap.

The timer excludes the gap. Each continuous case has 400 samples per
configuration and each spaced case has 150. See the [full results, raw
samples and reproduction steps](benchmarks/intel-notify/README.md) for
guest execution times, KVM exits and the IRQ-only comparison.

## Build and run

Use x86-64 Linux with a CPU supported by Blood 0.0.25, glibc, Clang 16 or newer,
Linux UAPI and libc development headers, curl, tar and coreutils. The process
needs read/write access to /dev/kvm to run a guest. Ubuntu 24.04 is the reference
build environment in the [Dockerfile](Dockerfile).

```sh
./scripts/build.sh
./build/bloodboxer probe
./build/bloodboxer hello
```

Expected guest output

```text
Hello from Bloodboxer!
```

The build fetches the compiler pinned in [package.blood](package.blood), verifies
its archive against [the checksums](scripts/toolchains.sha256) and caches it under
`$XDG_CACHE_HOME/bloodboxer` or `~/.cache/bloodboxer`. No global install is needed.
The executable runs directly against KVM. The `hello` command needs
no guest files.

For a container build on an x86-64 Linux host with Docker and KVM access

```sh
./scripts/build-image.sh
docker run --rm --device /dev/kvm bloodboxer:local hello
```

## Boot Linux

To boot a trusted, uncompressed, little-endian x86-64 Linux ELF on a KVM host,
supply its path, an initramfs containing /init and one quoted command line.

```sh
./build/bloodboxer linux ./vmlinux ./init.cpio "$(cat tests/cmdline)"
```

The kernel needs a physical ELF entry inside a file-backed executable segment,
initramfs support and a built-in 8250 serial console. Use an initramfs that can
run without a root disk or network. The default console is output-only.
For a trusted test process with a dedicated stdin pipe, `linux-stdio` also
forwards input to COM1. The process must be able to reopen the read end
through `/proc/self/fd/0`. This gives the VM private nonblocking and signal
settings. The [Blood receiver](serial.blood) reads up to 64 bytes at a time
on the vCPU thread and shares IRQ4 with the transmitter.
The console implements the FIFO status bits used by Linux for transmit
bursts. It does not model exact UART timing, receive thresholds or flow
control. A keyboard controller reset request from `reboot=k` terminates the VM. Compressed bzImage
kernels are unsupported.

For a reproducible smoke test, use Docker, curl and cpio. The script verifies
the [pinned kernel](tests/kernel.sha256), builds a static [PID 1](tests/init.c)
and checks the serial log for the RAM map, userspace marker and reboot.
On Apple Silicon, Docker needs amd64 emulation for the build.

```sh
./scripts/test-linux.sh --tcg
```

The TCG test exports the simulator's RAM and register inputs just before
the first vCPU run. A [test-only reset ROM](tests/reset.asm) switches the
emulated CPU to long mode using the supplied GDT, page tables, entry and
boot parameters. QEMU provides CPU execution and devices in this test.
The separate hardware test exercises Bloodboxer's own KVM and serial paths.

## Boot a writable root disk

Use a trusted, disposable raw filesystem image or an unmounted Linux block
device dedicated to the guest. **This command writes directly to its backing
store.** The file must be nonempty and a multiple of 512 bytes. A relative
symlink is supported. The kernel needs ACPI, virtio-MMIO, virtio-blk and
ext4 built in. The device appears as `/dev/vda` without a partition table or
initramfs. The guest must provide its own init.

```sh
./build/bloodboxer linux-block ./vmlinux ./rootfs "$(cat tests/disk-cmdline)"
```

[block.blood](block.blood) implements a single synchronous queue with
read, write and flush. It validates descriptor chains and sector bounds
before transferring data between guest RAM and the opened disk. Storage
provisioning and copy-on-write snapshots belong to the host. After growing
the backing store, the host can send `SIGUSR1` to the VMM to recheck its
capacity. A configuration interrupt announces growth to Linux. The guest
can then expand ext4 with `resize2fs /dev/vda`. Shrinking the live disk or
replacing its backing file is unsupported. A failed rescan stops the VM.
The Firecracker HTTP drive refresh endpoint is still pending.

### Reproduce the disk checks

From the project root, use Docker, curl and cpio to prepare a bundle with
a [pinned Ubuntu 24.04 base](tests/disk-image), a [test PID 1](tests/disk-init.c)
and the command agent. Keep generated artifacts local. Run these tests from
`build/boot-fixture/` on an isolated Linux x86-64 KVM host with Bash,
GNU coreutils, tar, gzip and e2fsprogs.

```sh
./scripts/prepare-disk.sh
cd build/boot-fixture
./scripts/test-disk.sh --file
```

Run the file test as a user with KVM access. Look for `BB_RESIZED 402653184`
on the first boot, `BB_PERSISTED` on the second and `Disk test passed (--file)`.

The optional LVM test (`sudo ./scripts/test-disk.sh --lvm`) also
needs LVM2, thin provisioning, util-linux and root to create and remove a
temporary loop-backed pool. It restricts LVM commands to that loop device
and runs the VMM as `nobody` with group `kvm`. Use a bundle and temporary
directory reachable by that account. Use only trusted test bundles.

Both tests boot from the relative path `rootfs`, write and flush a 64 KiB
pattern, grow the mounted root from 256 to 384 MiB, reboot and check the
pattern. They run `e2fsck -fn` after each shutdown. The LVM test also checks
that the original thin volume is byte-identical to its initial image. Both
passed on Intel KVM. The simulator checks that a failed flush and a write
extending beyond the disk return I/O errors to the guest.

### Commands from an ext4 root

To run the [disk-backed comparison](benchmarks/intel-disk.json) with
Python 3 and a local Firecracker v1.19.0 binary, use the same bundle.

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

![Warm commands on ext4 took less than 0.7 ms at the median for both VMMs.](.github/assets/intel-disk.png)

| Request | Bloodboxer p50 | Firecracker p50 | Bloodboxer p95 | Firecracker p95 |
| --- | ---: | ---: | ---: | ---: |
| `/bin/true`, timed reply | 0.532 | 0.528 | 0.568 | 0.597 |
| `uname -s`, full text | 0.635 | 0.640 | 0.672 | 0.684 |
| `sh -c 'echo hello'` | 0.674 | 0.682 | 0.709 | 0.733 |
| Shell printf, 256 bytes | 0.672 | 0.675 | 0.707 | 0.727 |

## Verify

| Command | What it proves |
| --- | --- |
| `./scripts/test.sh` | Release build, Blood checks, lint, unit tests and CLI behavior. On Linux x86-64 it also runs the Python 3 API checks and a simulator with mock KVM calls. |
| `./scripts/test-kvm.sh` | Requires a real KVM device, probes the API and runs five fresh guests with timeouts. Missing hardware is a failure. |
| `./scripts/test-linux.sh --tcg` | Boot the prepared image under software emulation. The simulator separately checks serial interrupts, input, output and reset. |
| `./scripts/test-linux.sh --kvm` | Boot the same Linux fixture directly through the production VMM on x86-64 Linux with /dev/kvm. |

On Apple Silicon with Xcode Command Line Tools, the portable suite runs on
macOS 15 or newer. The native macOS binary rejects VM execution. An emulated
Linux build cannot establish hardware compatibility or performance.

### Resource ownership and snapshot compatibility

The [ownership checks](tests/check-ownership.sh) remove and duplicate each
cleanup call in disposable source copies. They cover KVM, device, eventfd
and snapshot resources. The compiler must reject every variant. The Linux
simulator checks the order of descriptor closes and unmaps, including
after partial setup.

Use the [lifecycle benchmark](scripts/benchmark-lifecycle.sh) with a local
Firecracker executable on an isolated Intel KVM host. The optional third
argument adds an earlier Bloodboxer build for regression checks and
two-way disk snapshot tests. See the [fixture instructions](benchmarks/intel-owners/README.md#reproduce).

### Virtio queue checks

The [portable queue tests](queue_tests.blood) exercise the production disk,
vsock and network queue handlers with in-memory Blood layers. They check
descriptor bounds, cyclic chains, 16-bit cursor wrap and the maximum disk
chain. Test wrappers enforce zero Blood heap allocations during queue
processing. Setup, Linux calls and the wider VM lifecycle are outside that
measurement. See the [Intel comparison](benchmarks/intel-queues/README.md)
for the before and after results.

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
This measures the minimal boot path only. Bloodboxer lacks most of Firecracker's
devices and isolation controls.

### First Intel measurements

[Raw samples and build hashes](benchmarks/intel-boot.json) from an Intel Core
i7-7700 running Linux 7.1.6, with a Linux 6.1.155 guest. Each binary ran one
warm-up and 12 measured boots. Times are host wall-clock milliseconds from
process launch to the userspace marker. The guest's subsequent one-second
wait and reboot are excluded.

![Median boot time fell from 894.7 to 346.2 ms with i8042 support. Firecracker took 343.4 ms.](.github/assets/intel-boot.png)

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

The [KVM performance report](benchmarks/intel-profile/README.md) includes
matched boot settings, first-entry traces, guest initialization, memory,
disk I/O, command latency and a Firecracker snapshot reference. The Intel
CPU experiment originally ran in a separate build. Set
`BLOODBOXER_CPU=intel-no-pmu` on Intel to hide the architectural performance
monitoring unit from the guest. This zeros CPUID leaf 0xA. Guest performance
counters may be unavailable. The default `host` uses KVM's supported CPUID.
Keep the profile unchanged across snapshot and restore.

To build the [minimal test kernel](tests/kernel-mini.config), run
`./scripts/build-kernel.sh` on x86-64 Linux. This checks the Linux 6.1.155
archive, starts with tinyconfig and writes `build/vmlinux-mini` and
`build/mini.config`. It requires a kernel build toolchain including make,
GCC, binutils, flex, bison, bc, Perl, libelf and OpenSSL development headers,
curl and xz. The kernel is for trusted fixtures. Review the generated config
before relying on any driver or security feature.

[Reproduce all milestone tests](benchmarks/intel-milestones/README.md#reproduce)
to compare both kernels and measure the optional `--worker` case. This case
reuses one shell for a fixed builtin. It shares shell state and does not
accelerate arbitrary programs.

## Compare warm command latency

Run `./scripts/prepare-commands.sh` with the boot test prerequisites and
`patch`. The bundle in `build/boot-fixture/` now includes a separate
[command guest](tests/command-init.c) and the [pre-FIFO build](tests/no-fifo.patch).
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
a raw serial console. The [runner](scripts/benchmark-commands.py) rotates
launch order, records one second of idle CPU use per boot, then warms up
each case ten times. It rotates the case order and checks output, exit
status and reboot. Requests are sequential. The optional pause is outside
the timer. The [command line](tests/command-cmdline) allows ACPI discovery.
With the boot smoke test's `acpi=off` flag, the reference VM consumed a full
logical CPU while idle on this host, changing the cost of wakeups.

Host time starts at the pipe write and includes reading the complete reply.
The full-text case sends `uname -s` and a newline. Other cases use one-byte
selectors for a fixed allowlist. PID 1 measures from before `fork` through
`waitpid`, including output to the terminal. A ten-byte completion record
carries that duration. Ping and compact `true` return a single byte instead.
Boot, remote clients, network transport and orchestration are excluded.

### Intel command results

On an Intel Core i7-7700 with Linux 7.1.6, the [back-to-back run](benchmarks/intel-commands.json)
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

![Both VMMs took longer to run true and uname over serial after a 5 ms pause, even excluding the pause.](.github/assets/intel-commands.png)

With [5 ms between requests](benchmarks/intel-commands-spaced.json), each
case ran 300 times per binary. Median full-text `uname -s` took 2.509 ms on
Bloodboxer and 2.740 ms on Firecracker. The p95s were nearly equal at
2.886 and 2.880 ms. Timed `true` took 1.837 and 1.938 ms at the median,
with p95s of 2.140 and 2.050 ms. The longer guest times after pauses make
host power management relevant when reproducing the comparison. Neither
the serial results nor the minimal device set establish a general speed
advantage for one language or VMM.

### Persistent virtio-vsock stream

The same PID 1 fixture can connect once to host CID 2, port 5000 and handle
all requests on that stream. The host listens on `UDS_BASE_5000` in a private
directory. Bloodboxer opens this one backend at startup and answers the
guest's connection request when it arrives. Firecracker opens its backend
on the guest request. The runner waits for the guest's ready message before
timing either path. No host network, kernel vhost device or shell service is
needed.

From the prepared bundle, compare both transports on the same KVM host.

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

[ACPI tables](acpi.blood) describe the device to kernels without command-line
MMIO discovery. The [Blood device](vsock.blood) negotiates modern virtio-MMIO
with split rings, copies bounded descriptor chains and signals IRQ5. The
default path uses a Unix socket and wakes KVM on input. The guest has CID 3.
Blood remembers readable input until the socket reports EAGAIN. It retries
when the guest posts buffers or returns credit. The default path requests
refill notifications only when the receive queue runs out of buffers.
Each read fits the space left in the guest buffers after the 44-byte
header. The [pause and resume test](scripts/test-wakeups.py) queues bursts
across buffer boundaries on both Bloodboxer and Firecracker.

This first implementation supports one guest-initiated stream per boot,
with at most 4096 bytes per packet. The event queue is reserved for future
transport resets. Reconnection, multiple ports, host-initiated connections
and sustained backpressure are unsupported. Invalid packets or a blocked
host write can stop the test VM. Use trusted fixtures only.

### Experimental vsock notifications

Select a path with `BLOODBOXER_VSOCK` on a vsock boot. The API child
inherits this setting. The same binary supports all three modes.

| Value | Input and queue handling | Guest interrupt |
| --- | --- | --- |
| `signal` (default) | SIGIO and MMIO on the vCPU thread | KVM_IRQ_LINE |
| `irqfd` | SIGIO and MMIO on the vCPU thread | KVM_IRQFD |
| `eventfd` | Blood task polling the host socket and a KVM_IOEVENTFD for transmit queue 1 | KVM_IRQFD |

For `eventfd`, use `BLOOD_THREADS=2` as in the benchmark. The worker
requires at least two task slots. An unsupported registration or insufficient
task capacity fails startup. The [worker](notify.blood) shares the device
with the vCPU through a Blood mutex. Receive refills still exit to the
vCPU, and the guest must leave posted buffers stable until completion.
The worker releases the mutex before waiting. Pause takes the same mutex
through resume, and shutdown wakes and joins the worker before releasing
the socket or RAM. Live vsock snapshot support remains out of scope.

See the [latency, CPU, memory and exit measurements](benchmarks/intel-notify/README.md)
and the [comparison runner](scripts/benchmark-notify.sh). Both experimental
modes are for isolated tests with trusted guests.

### Intel transport comparison

The [continuous run](benchmarks/intel-vsock-warm.json) used six boots and
600 timed requests per case for each VMM and transport. The binaries and
guest archive were identical across transports. The vsock launch enables
device discovery in Bloodboxer and selects the agent's socket mode on both
VMMs. Values are median host round trips in milliseconds on the same
i7-7700 and Linux 7.1.6 host.

![For a 256-byte reply, switching from serial to vsock cut median latency from 3.040 to 0.664 ms on Bloodboxer and from 3.529 to 0.662 ms on Firecracker.](.github/assets/intel-transport.png)

| Request | Bloodboxer serial | Bloodboxer vsock | Firecracker serial | Firecracker vsock |
| --- | ---: | ---: | ---: | ---: |
| Ping | 0.208 | 0.095 | 0.184 | 0.101 |
| `/bin/true`, timed reply | 0.650 | 0.529 | 0.639 | 0.524 |
| `uname -s`, full text | 0.924 | 0.633 | 0.988 | 0.632 |
| `sh -c 'echo hello'` | 0.860 | 0.665 | 0.886 | 0.666 |
| Shell printf, 256 bytes | 3.040 | 0.664 | 3.529 | 0.662 |

The two VMMs produced similar vsock results. Bloodboxer saved 78% on the
256-byte case compared with its serial path. With [5 ms between requests](benchmarks/intel-vsock-spaced.json)
and 200 samples per case, that saving was 72%. Spaced timed `true` regressed
slightly from 1.841 to 1.879 ms. The idle delay itself is excluded. A separate
test completed 65,537 ping exchanges per VMM on a single stream followed by
the command checks and a clean reboot. These measurements cover local,
sequential requests on a warm guest with a fixed set of programs.

## Guest networking

Set `BLOODBOXER_TAP` to the name of a dedicated TAP device for a Linux
guest with ACPI, virtio-MMIO and virtio-net. The caller provides permissions,
addressing, routes and isolation. The device uses one receive and one
transmit queue, a standard Ethernet MTU and no offloads. There is no built-in
DHCP, NAT or metadata server.

Run `./scripts/prepare-net.sh` on the Docker build machine. From the resulting
`build/boot-fixture` directory on the KVM test host, run
`./scripts/test-net.sh` with Python 3, iproute2, unshare, /dev/net/tun and
permission to create a network namespace and TAP. The test exchanges 256
checked UDP datagrams in each direction without an external route. Set
`TEST_API=1` to configure the guest through the native API instead of the CLI.

## Snapshots and the control API

The [native HTTP supervisor](api.blood) is built into Bloodboxer. It runs
one VM and requires no Python installation. On Linux, run the following
from a private directory with a trusted client. The socket must be unused.

```sh
bloodboxer --api-sock ./api.sock
```

For a local build the executable is `./build/bloodboxer`. Add
`--config-file FILE` after the socket path to boot immediately from JSON.
The supervisor starts a separate copy of the executable via /proc/self/exe.
The child inherits standard streams and exits with the supervisor. The
supervisor exits after guest shutdown. Only trusted callers should have
access to the socket. They can supply host file paths.

Use one HTTP/1.0 or HTTP/1.1 request per Unix socket connection. Send a
Content-Length for a JSON body. Headers are limited to 8 KiB, bodies and
config files to 64 KiB, and JSON nesting to 32 levels. Chunked requests
are unsupported. The supervisor handles one request at a time. It allows
five seconds to read each request and 20 seconds for a VM acknowledgement.
A failed launch can be retried. Losing an acknowledgement after startup
ends the instance because the supervisor cannot establish its state.

| Operation | Current subset |
| --- | --- |
| Configure | PUT /machine-config with one vCPU and 256 MiB, PUT /boot-source with a kernel and boot arguments, plus an initrd or one writable /drives/rootfs |
| Attach | PUT /vsock with CID 3 or PUT /network-interfaces/{id} with a TAP name. The vsock backend supports one guest-initiated connection to port 5000. |
| Run | PUT /actions with InstanceStart, PATCH /vm with Paused or Resumed, GET / for state |
| Save | Pause, then PUT /snapshot/create with Full, snapshot_path and mem_file_path. Choose two unused paths. |
| Load | On a fresh instance, PUT /snapshot/load with snapshot_path, a File mem_backend and optional resume_vm. Pass a private rootfs copy in drive_overrides for disk guests. |
| Metadata | PUT and GET /mmds store JSON in the supervisor for host access only. |

See [the integration test](scripts/test-snapshot.py) for complete requests.
The pre-boot machine query mirrors the reference default of 128 MiB. Only
256 MiB is supported at launch. Configure it explicitly for portability.

Pause can return a busy error until the guest consumes bytes already in
the serial receiver. Input sent while paused remains in the host pipe for
resume and is excluded from saved state.

Full snapshots support a single serial guest with an initramfs or one
virtio-block root disk. Disconnecting a live TAP or vsock stream is outside
this format. Use the same host, VMM build and CPU profile. The native
[KVM state](snapshot.h) includes CPU, clocks, interrupt controllers, serial,
keyboard controller and block queue state. The reader supports the original
4 KiB XSAVE layout. These files are incompatible with Firecracker snapshots.

Full snapshots default to sparse RAM files. The [Blood writer](snapshot.blood)
checks 4 KiB pages in 64 KiB batches and writes adjacent populated pages
together. Zero pages read back as zeros, including at the end of RAM.
Logical size stays at 256 MiB plus a 4 KiB header. Allocated storage depends
on the filesystem and can grow when copying or mapping a sparse file.
The optional Bloodboxer field `memory_mode` on `PUT /snapshot/create`
accepts `"Sparse"` or `"Dense"`. Dense can save time on nearly full guests.
Both use the same version 1 format and load request.

Keep the state and RAM files private, trusted and immutable. The reader
checks sizes, format, a shared generation ID and selected CPU properties.
These checks cannot authenticate contents. Each restore privately maps
the RAM file and faults pages in on demand. The original files must remain
intact for the life of the VM. For disk guests, copy or snapshot the
external disk **while paused** and provide each clone a writable copy of
that exact image. The reader checks capacity only. Quiesce applications
before saving and account for cloned identities, secrets and randomness.

For a direct resume without HTTP, run
`./build/bloodboxer restore STATE MEMORY [ROOTFS]` with a dedicated stdin
pipe. For the end-to-end tests, prepare the command and disk fixtures,
then run `./scripts/test-snapshot.py` and `./scripts/test-snapshot.py --disk`
from the fixture directory on Linux KVM. Add `--measure-api` to include fresh
supervisor processes.

## Compatibility reference

With Python 3 and a local Firecracker v1.19.0 binary, run
`./scripts/check-reference.py /path/to/firecracker`. It starts two disposable
instances, sends [eight pre-boot requests](tests/preboot.json) over Unix sockets
and compares the normalized results with [the fixture](tests/firecracker-1.19.0.json).
Repeat with `./scripts/check-reference.py ./build/bloodboxer`.
Run `./scripts/test-api.py ./build/bloodboxer` to check HTTP framing,
validation, failed launches and socket cleanup on Linux without KVM.
The test never boots a guest or opens a disk. Matching these eight cases
covers a small part of the Firecracker API. Unsupported configurations and
endpoints can return different errors.

## Benchmark reports

Each report describes its own guest and timing boundaries. Compare VMMs
within a run, since kernels, CPU settings and fixtures vary across runs.

| Experiment | Measurements |
| --- | --- |
| [Vsock notification modes](benchmarks/intel-notify/README.md) | Signal delivery, IRQFD and a Blood polling task under continuous and spaced traffic |
| [Serial input](benchmarks/intel-serial/README.md) | Command latency, pause and resume, snapshots and API changes |
| [Device wakeups](benchmarks/intel-events/README.md) | Vsock round trips, KVM exits, disk-backed commands and boot |
| [Resource ownership](benchmarks/intel-owners/README.md) | Linear KVM handles, typed device state and restores across builds |
| [Sparse snapshots](benchmarks/intel-sparse/README.md) | Save time, allocated storage and restore at four memory loads |
| [Native API](benchmarks/intel-api/README.md) | Cold startup and restore with the Blood and Python supervisors |
| [Guest kernel and lifecycle](benchmarks/intel-milestones/README.md) | Boot, disk readiness, full snapshots and API requests |

## How it works

[main.blood](main.blood) owns the guest program, VM lifecycle, x86 initialization
parameters and resource lifetimes. [ownership.blood](ownership.blood)
uses linear types for the KVM device, VM, vCPU, guest RAM, run page,
root disk, TAP, vsock, serial pipe and snapshot files.
The Linux ABI still receives raw descriptor numbers and addresses.
[events.blood](events.blood) defines wakeup priorities and routes MMIO.
The [vCPU loop](linux.blood) drains pending pause, serial or vsock input,
network and disk events before reentering KVM. Serial and vsock are
mutually exclusive input modes. Both use SIGIO by default. The C
adapter handles the Linux signal mask and nonblocking reads.
[snapshot.blood](snapshot.blood) validates the shared file header and
generation, requests a private RAM mapping and writes the snapshot pair.
[snapshot.h](snapshot.h) handles the native register layout, CPU checks
and KVM ioctl ordering.
[device_state.blood](device_state.blood) and [block.blood](block.blood)
validate the fixed-width version 1 device record before applying it.
[linux.blood](linux.blood) validates ELF
segments, prepares the [Linux boot protocol](https://docs.kernel.org/arch/x86/boot.html)
structures and handles COM1 and reset requests. [virtio.blood](virtio.blood)
provides the shared MMIO registers and split-ring handling for disk, network and
socket devices. [device_io.blood](device_io.blood) installs the guest memory
and device I/O services once per task. The queue handlers work with guest
offsets and fixed scratch space. [kvm_linux.c](kvm_linux.c) translates
Linux ioctl definitions, mapped memory and register structures into a small C ABI.
The kernel headers define the layouts.
[api_linux.h](api_linux.h) handles Unix sockets, fork, exec, waitpid and poll.
[api.blood](api.blood) handles HTTP framing, JSON, deadlines, startup
retry, lost acknowledgements and VM state transitions. The VMM reads the reported run-page size,
bounds-checks I/O and closes the vCPU and VM before unmapping guest RAM.

[The simulator](tests/simulated.c) substitutes the device and ioctls only in a
test binary. It decodes the fixture from guest memory and shares a run page with
the production loop. It exercises interrupted calls and failure cleanup, but
cannot verify CPU execution, guest register validity or host isolation.

See the [roadmap](ROADMAP.md) and [development guide](CONTRIBUTING.md).

## License

Bloodboxer is licensed under the [Apache License, Version 2.0](LICENSE).
