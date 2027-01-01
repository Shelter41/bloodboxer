# Running Bloodboxer

[Build](#build-and-run) · [Linux](#boot-linux) · [Root disk](#boot-a-writable-root-disk) · [Vsock](#persistent-virtio-vsock-stream) · [Networking](#guest-networking) · [HTTP API](#snapshots-and-the-control-api)

Use an isolated x86-64 Linux host and trusted inputs. Run commands from the
project root unless the instructions specify a fixture directory.

## Build and run

Use x86-64 Linux with a CPU supported by Blood 0.0.25, glibc, Clang 16 or newer,
Linux UAPI and libc development headers, curl, tar and coreutils. The process
needs read/write access to /dev/kvm to run a guest. Ubuntu 24.04 is the reference
build environment in the [Dockerfile](../Dockerfile).

```sh
./scripts/build.sh
./build/bloodboxer probe
./build/bloodboxer hello
```

Expected guest output

```text
Hello from Bloodboxer!
```

The build fetches the compiler pinned in [package.blood](../package.blood), verifies
its archive against [the checksums](../scripts/toolchains.sha256) and caches it under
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

The default is one vCPU. Set `BLOODBOXER_VCPUS` to a
decimal digit from 1 through 8. For multiple vCPUs, use a kernel built
with SMP, ACPI and enough enabled CPUs. The pinned test kernel supports
this configuration. The mini kernel is single-CPU. The original
`tests/cmdline` disables ACPI, so use [the SMP command line](../tests/smp-cmdline)
for a multicore guest.

```sh
BLOODBOXER_VCPUS=4 ./build/bloodboxer linux ./vmlinux ./init.cpio "$(cat tests/smp-cmdline)"
```

The 1–8 vCPU layout has been tested on an Intel Core i7-7700 and an
[AMD Ryzen 7 3700X](amd-kvm.md). AMD SMP targets Zen and newer CPUs.
For native AMD guests use `BLOODBOXER_CPU=host`. The `intel-no-pmu` profile
is Intel-only. AMD needs KVM to expose extended cache and processor
topology leaves through `0x8000001e`. Bloodboxer rejects unsupported
multi-vCPU configurations during CPUID setup.

The guest sees one package with one thread per core. SMT and adding new
vCPU devices after boot are unsupported. The device loop shares the host
CPU budget with the vCPUs. Check the online CPU count inside the guest
because kernel limits can prevent a CPU from coming online.

### CPU budgets and bursts

On an eight-vCPU VM with two CPUs of host quota, eight runnable workers
can use a full period's allowance early. The whole VM then waits, including
the device loop. To keep all eight vCPUs available for future use and
start with a smaller Linux worker pool, opt in at launch.

```sh
BLOODBOXER_VCPUS=8 BLOODBOXER_ONLINE_VCPUS=auto ./build/bloodboxer linux ./vmlinux ./init.cpio "$(cat tests/smp-cmdline)"
```

- Unset or empty keeps the original boot arguments. A number from 1
  through the configured maximum selects the initial online count.
- `auto` takes the smallest of the configured maximum, the calling
  thread's CPU affinity count and each visible cgroup v2 `cpu.max` ratio.
  It rounds down, with a minimum of one CPU. It requires procfs and a
  unified hierarchy at `/sys/fs/cgroup`. Missing controllers have no
  local limit. Malformed or unreadable settings fail the launch.
- Bloodboxer prepends Linux's `maxcpus=` option on a fresh boot. Avoid
  combining it with `maxcpus=`, `nr_cpus=` or `nosmp`. The unmodified
  vCPU maximum remains in CPUID, ACPI and the machine API. Restore
  retains the snapshot's online set. No host quota or affinity is changed.

Automatic sizing runs once. It cannot infer an individual VM's share of
a shared parent, see limits outside a cgroup namespace or react to later
quota changes. Set a numeric count when you know the expected share.
CPU availability is a scheduling hint. Use a host cgroup for enforcement.

For live changes, [guest-cpus.sh](../scripts/guest-cpus.sh) runs **inside
the guest only** as root with writable sysfs, Linux CPU hotplug and
exclusive control of the online mask. The benchmark initramfs includes
it in `/bin`. Run the following in a guest that includes the helper.

```sh
/bin/guest-cpus.sh 2
/bin/guest-cpus.sh 4 /bin/uname -s
```

The first call keeps CPUs 0 and 1 online. The second runs a command
with CPUs 0 through 3 online and restores the previous mask even if the
command fails. The change is guest-wide. A forced kill or failed sysfs
write can require recovery. To grant extra host capacity, raise the host
quota before increasing the guest count and reduce it after the guest
shrinks. See the [density tests](../benchmarks/intel-density/README.md).

### Adaptive host CPU budget

The optional [Blood controller](../cpu_burst.blood) manages one delegated
cgroup v2 subtree. Give it exclusive ownership of `cpu.max` and
`cpu.weight`. Start it on the host outside the group. Keep interactive
VMs in a sibling group if the controller manages background work.

```sh
./build/bloodboxer cpu-burst "$BACKGROUND_CGROUP" 200 25
```

Use an existing absolute path below `/sys/fs/cgroup/` with the CPU
controller enabled and a finite `cpu.max`. For example, with `40000 10000`
the group may use up to four CPUs. The example drops that cap to two
CPUs under contention and sets relative weight 25 for the duration.
One CPU is 100 percent. The base must be strictly below the initial cap
and give at least 1 ms per period. The period stays unchanged. Weight
ranges from 1 to 10000. Both limits are shared across descendants.
A cap is an upper bound. Weight controls proportional scheduling among
busy siblings. Neither guarantees CPU time or reserves a physical core.

The controller samples the runnable count in `/proc/loadavg` every 107 ms,
subtracting itself. Two consecutive samples above the controller's initial
CPU affinity count lower the cap. Six below it restore the ceiling. Samples
at equality break a streak. Use full host affinity because the signal is
host-wide. It can miss brief stalls, include unrelated tasks and react to
its own throttling. This is separate from guest CPU hotplug and startup
sizing. It leaves guest topology unchanged. Compare [latency and throughput
under load](../benchmarks/intel-cpu/README.md) before choosing a period.

The controller holds a nonblocking advisory lock on the directory. SIGTERM
or SIGINT restores the original settings. An observed external edit stops
replacement of that value and causes a nonzero exit. These checks cannot
serialize an unrelated writer. Never run two budget managers for one
group. A crash or SIGKILL requires the host supervisor to reconcile the
settings before restarting. No permission to write cgroups is needed in
the VM process.

### Persistent command channel

[command_channel.py](../scripts/command_channel.py) is an optional Python
asyncio helper for applications with an established, trusted byte stream.
It does not open a listener, authenticate peers or execute commands.
The caller supplies the connected streams and the guest handler. A single
guest-initiated vsock connection carries up to 32 outstanding requests.
The guest may answer out of order. Both directions use `!`, a big-endian
64-bit request ID, a big-endian 32-bit body size and up to 64 KiB of data.
Request bodies must be nonempty. The ID is only for matching replies.

```python
# Host, after accepting the guest and checking its identity
import asyncio
from command_channel import CommandChannel

channel = CommandChannel(reader, writer)
try:
    results = await asyncio.gather(channel.call(b"one"), channel.call(b"two"))
finally:
    await channel.close()
```

In a guest agent, use `await serve_channel(reader, writer, handle)` from the
same module with an async bytes-to-bytes handler. The KVM benchmark uses
a smaller [fixed guest](../tests/command-init.c) accepting only a no-op
and `/bin/true` in this format. Its handler runs commands serially.

Stop submitting commands, await existing calls, then call `channel.pause()`
before requesting a VM pause. It refuses to pause with outstanding work.
Call `channel.resume()` after the same VM resumes. A timeout (default five
seconds), cancellation, disconnect or invalid reply invalidates the
connection. An interrupted command might already have executed. Do not
retry it automatically. Close the channel before replacing a VM and create
a new one only on a fresh, verified stream. The helper does not monitor VM
lifecycle events. Live vsock sessions cannot be restored from a snapshot.

### Memory size

A Linux guest boots with 256 MiB by default. Set `BLOODBOXER_MEMORY_MIB`
to a whole number from 256 to 16384 for direct Linux commands. For example,
to boot with 4 GiB, run

```sh
BLOODBOXER_MEMORY_MIB=4096 ./build/bloodboxer linux ./vmlinux ./init.cpio "$(cat tests/cmdline)"
```

Size the host for the guest working set plus VMM overhead. RAM is mapped
on demand. Boot capacity stays fixed. An optional [virtio-mem pool](#resize-guest-memory-live) can add and release memory later. The kernel and initramfs
must fit below the [3 GiB device boundary](development.md#guest-memory).

The kernel needs a physical ELF entry inside a file-backed executable segment,
initramfs support and a built-in 8250 serial console. Use an initramfs that can
run without a root disk or network. The default console is output-only.
For a trusted test process with a dedicated stdin pipe, `linux-stdio` also
forwards input to COM1. The process must be able to reopen the read end
through `/proc/self/fd/0`. This gives the VM private nonblocking and signal
settings. The [Blood receiver](../serial.blood) reads up to 64 bytes at a time
on the device loop and shares IRQ4 with the transmitter.
The console implements the FIFO status bits used by Linux for transmit
bursts. It does not model exact UART timing, receive thresholds or flow
control. A keyboard controller reset request from `reboot=k` terminates the VM. Compressed bzImage
kernels are unsupported.

For a reproducible smoke test, use Docker, curl and cpio. The script verifies
the [pinned kernel](../tests/kernel.sha256), builds a static [PID 1](../tests/init.c)
and checks the serial log for the RAM map, userspace marker and reboot.
On Apple Silicon, Docker needs amd64 emulation for the build.

```sh
./scripts/test-linux.sh --tcg
```

The TCG test exports the simulator's RAM and register inputs just before
the first vCPU run. A [test-only reset ROM](../tests/reset.asm) switches the
emulated CPU to long mode using the supplied GDT, page tables, entry and
boot parameters. QEMU provides CPU execution and devices in this test.
The separate hardware test exercises Bloodboxer's own KVM and serial paths.

## Resize guest memory live

**Boot RAM sets the minimum.** To run at 8 GiB but later shrink to 2 GiB,
boot with 2 GiB and add 6 GiB through virtio-mem. A guest booted with
8 GiB of fixed RAM cannot release that RAM through this device.

Enable [virtio-mem](../hotplug.blood) before starting a VM. Use a Linux
kernel with ACPI, virtio-MMIO and `CONFIG_VIRTIO_MEM`. The pinned x86-64
Linux 6.1.155 test kernel includes the driver. Choose one kernel argument
before boot. Bloodboxer leaves the guest's choice unchanged.

- For growth and shrink, use `memhp_default_state=online_movable`. Linux can
  migrate movable pages away from blocks it wants to release. Boot RAM
  must still accommodate the kernel and non-movable allocations.
- For growth alone, `memhp_default_state=online` also works. Non-movable
  allocations can leave some added memory plugged indefinitely.

Leave enough physical memory on the host for the intended working set.
Manual growth checks host capacity only when a [host memory pool](#share-a-host-memory-budget) is configured.

For a 2 GiB boot and a 16 GiB ceiling, include these fields alongside
`boot-source` in the boot configuration.

```json
{
  "machine-config": {"vcpu_count": 2, "mem_size_mib": 2048},
  "memory-hotplug": {"total_size_mib": 14336, "block_size_mib": 2, "slot_size_mib": 128}
}
```

With the [HTTP API](#snapshots-and-the-control-api), send the inner
`memory-hotplug` object to `PUT /hotplug/memory` before `InstanceStart`.
The two optional size fields default to the only supported values, 2 MiB
blocks and 128 MiB slots. The pool must be a positive multiple of 128 MiB.
Boot RAM plus the pool cannot exceed 16384 MiB. Without this configuration
the VM has no hotplug device.

### Return free pages to the host

A VM can finish a large job and keep the same amount of RAM available for
the next one. Enable **free-page reporting** before boot to let Linux tell
Bloodboxer which unused pages the host can discard. This is off by default.
It works with a fixed memory size and does not require the autoscaling agent.

Use a Linux guest with ACPI, virtio MMIO, the virtio balloon driver and
page reporting. Send the first request before `InstanceStart`. Alternatively,
put the same object under `balloon` in the boot configuration. For direct
Linux launches set `BLOODBOXER_FREE_PAGE_REPORTING=1` on the boot process.

```sh
curl --fail-with-body --unix-socket ./api.sock -X PUT http://localhost/balloon \
  -H 'Content-Type: application/json' \
  -d '{"amount_mib":0,"deflate_on_oom":false,"free_page_reporting":true}'
curl --fail-with-body --unix-socket ./api.sock http://localhost/balloon
```

After boot, inspect the running or paused VM.

```sh
curl --fail-with-body --unix-socket ./api.sock http://localhost/memory-reclamation
```

`active` means the driver negotiated the feature and enabled its queue.
`reported_pages` counts accepted 4 KiB pages since launch or restore,
saturating at 1,073,741,823. A page may be reported repeatedly or have no
physical backing. For actual host usage, measure the VMM and supervisor
with `/proc/PID/smaps_rollup` as in the [benchmark](../benchmarks/intel-reclaim/README.md).

The guest chooses when and what to report. Reclamation can take seconds,
and fragmented memory, caches or driver settings can limit it. A workload
can immediately allocate the memory again, incurring page faults. Keep
headroom for that burst. Reporting leaves scheduler reservations unchanged.
There is no inflation, deflation, hinting or statistics polling. Snapshots
retain the device automatically. Leave the boot setting unset on restore.
A large release can increase the next incremental snapshot size.

### Optional memory autoscaling

Autoscaling is **off by default**. With the pool above, Bloodboxer can grow
and shrink memory based on the guest's available RAM and memory stalls.
The policy runs in the VMM. It needs one small reporter in each Linux guest.
There is no network connection, host daemon or orchestration dependency.

**Prepare the guest.** Use `memhp_default_state=online_movable psi=1` in
the guest kernel arguments. The reporter needs procfs and permission to
use the x86 port through `ioperm` (guest `CAP_SYS_RAWIO`). Use only inside
a trusted Bloodboxer guest. Never run the reporter on the host.

- For systemd guests, run `./scripts/prepare-memory-overlay.sh` in the
  checkout. Include the contents of `build/memory-overlay/` at the root
  of your guest image. The staged [service](../guest/bloodboxer-memory.service)
  starts at multi-user boot when the kernel command line includes
  `bloodboxer.memory_reporter=1`. This lets one image serve both use cases.
- For other init systems, `./scripts/build-memory-reporter.sh` produces
  a static `build/memory-reporter`. Include that binary in your image and
  start one copy after mounting procfs. Both build scripts use a native
  Linux x86-64 C compiler with static libc or the project's Docker builder.

**Enable the policy.** Configure boot RAM and the hotplug pool first.
Include the [example object](../examples/memory-autoscaling.json) under
`memory-autoscaling` in the boot configuration, or send it directly with
PUT before or after boot. This example uses a 2 GiB floor and 16 GiB ceiling.

```sh
curl --fail-with-body --unix-socket ./api.sock -X PUT http://localhost/memory-autoscaling \
  -H 'Content-Type: application/json' --data-binary @examples/memory-autoscaling.json
curl --fail-with-body --unix-socket ./api.sock http://localhost/memory-autoscaling
curl --fail-with-body --unix-socket ./api.sock http://localhost/hotplug/memory
```

All six settings in an enabled policy are required. The minimum and maximum
are totals including boot RAM. They must fit the configured range, align
to 2 MiB steps from boot RAM and leave room between them. The maximum must
cover both the current and requested size. The percentages must satisfy
`0 < shrink_threshold < target_utilization < grow_threshold <= 100`.
The shrink delay is 1–86,400 seconds.

With the example settings, 85% usage triggers growth. Pressure can trigger
growth early at 70%. Each increase aims for at least 50% more RAM, bounded
by the ceiling and host checks. At or below 40% without pressure for
30 continuous seconds, the policy tries one reduction toward 70% usage.
Further reductions require another quiet window. Linux decides which
blocks can be released. The target may take time to reach.

GET returns `policy` and the latest `sample` with `utilization` (percent),
`pressure` and `growth_blocked` (booleans), and a `reason` string.
A null sample means the policy is off, the VM is paused or there is
no fresh report. Check
the guest service and kernel arguments if it stays null while enabled.
Without samples the VMM issues no new automatic targets. The hotplug
endpoint reports requested and actual additional RAM.

| Sample reason | What to check |
| --- | --- |
| `pool_full` | Check free capacity and waiting demand with the [pool command](#share-a-host-memory-budget). |
| `pool_busy` | Another process was admitting a request. Bloodboxer retries on a later report, after at least 100 ms. |
| `host_or_cgroup` | Check host available memory, the reserve and visible cgroup limits. This also covers unreadable limits. |
| `guest_plug`, `guest_unplug` | The target differs from the plugged size. If progress stops, check driver logs and guest memory zones. The pool retains the charge. |
| `idle_delay`, `pressure`, `cooldown` | Reclaim needs more low-use samples, pressure is preventing reclaim, or a decision just occurred. |
| `floor`, `ceiling`, `steady` | Usage is low at the minimum, high at the maximum, or within the working range. |

The first three reasons set `growth_blocked`. The two guest reasons
describe an operation in progress. A plugged block can still be offline
in Linux. Verify usable memory inside the guest before dispatching a
large job.

**Return to manual control.** While enabled, the policy owns the target.
Disable it before sending manual PATCH requests. Disabling stops new
decisions. An already accepted resize can still finish.

```sh
curl --fail-with-body --unix-socket ./api.sock -X PUT http://localhost/memory-autoscaling \
  -H 'Content-Type: application/json' -d '{"enabled":false}'
```

Full and incremental saves preserve the policy. Pause and restore clear
telemetry and restart the idle window. Restore paused to inspect or
disable the policy before resuming on a different host.

**Limits.** Fast allocations can outrun the reporter or hotplug and cause
an out-of-memory kill. Size the boot floor for bursts. Set the ceiling to
a capacity the host can support. The VMM checks Linux available memory
and visible cgroup v2 limits before growth. Without a shared host budget,
concurrent VMs can compete for the same capacity. A guest can misreport its usage. Keep independent
host limits and admission controls. See the [measurements](../benchmarks/intel-autoscale/README.md)
and [policy details](development.md#memory-autoscaling).

### Elastic sandbox reservations

Use this profile when a sandbox usually needs less RAM than its largest
job. A 512 MiB guarantee and 4 GiB maximum start Linux with 512 MiB and
expose another 3,584 MiB through virtio-mem. At 128 MiB of configured
overhead, the host pool reserves 640 MiB at boot. It charges up to
4,224 MiB if the guest reaches its ceiling.

**Prepare the guest.** Include the [memory reporter](#optional-memory-autoscaling)
and the Linux drivers for [live resize](#resize-guest-memory-live) and
[free-page reporting](#return-free-pages-to-the-host). Run the reporter
as root inside the guest. Bloodboxer adds `memhp_default_state=online_movable`
when absent and rejects a conflicting value. Without fresh guest reports,
automatic growth will not start. Size the guarantee for startup and
unpredictable bursts. Sudden allocations can outrun hotplug and cause
an out-of-memory kill.

**Choose a guarantee for the workload.** Linux uses boot RAM for kernel
data structures as it brings movable memory online. On small elastic
guests, Bloodboxer requests growth earlier to keep some of that RAM free.
With the updated reporter a [continuous KVM job](../benchmarks/intel-bursts/README.md)
kept 3 GiB of data live after growing from a 512 MiB guarantee to 4 GiB.
A guest that fills boot RAM before a grant can still stall. Test your own
startup workload and size the guarantee for bursts that cannot wait.

**Start the supervisor.** Choose a [shared host budget](#share-a-host-memory-budget)
that fits your machine. The [example](../examples/reservation-pool.json)
allocates 8 GiB for guest commitments including overhead. Use the same
stable local file for every participant.

```sh
export BLOODBOXER_MEMORY_POOL="$PWD/examples/reservation-pool.json"
./build/bloodboxer --api-sock ./vm.sock
```

**Before InstanceStart**, send the [reservation object](../examples/memory-reservation.json)
from another terminal. You can also use it as the value of
`memory-reservation` in a boot configuration passed to `--config-file`.

```sh
curl --fail-with-body --unix-socket ./vm.sock -X PUT http://localhost/memory-reservation \
  -H 'Content-Type: application/json' --data-binary @examples/memory-reservation.json
curl --fail-with-body --unix-socket ./vm.sock http://localhost/memory-reservation
```

Set `guaranteed_mib` to at least 256 and `maximum_mib` to at most
16,384. The difference must be a positive multiple of 128 MiB. If you
configure `machine-config`, use the guarantee for `mem_size_mib`. Omit
separate balloon, hotplug and autoscaling configuration. The profile
enables reporting and uses a 70% target and 40% shrink threshold.
At up to 768 MiB total, elastic growth can start at 70% with a 100 ms
minimum interval. Above that, the normal 85% growth threshold applies,
with earlier growth on pressure. Capacity denials still back off for
500 ms. The optional `shrink_delay_seconds` defaults to 30
and accepts 1–86,400. Pool pressure can shorten the idle delay. The
profile owns the memory policy until shutdown.

**Update the reporter in existing images.** The one-byte protocol is
unchanged. The old reporter can miss a fast initial fill between 250 ms
reports. In guests with at most 768 MiB of usable RAM and 25–69% usage,
the new reporter checks free pages every 25 ms between reports.
A rapid drop triggers another read of `MemAvailable` and pressure.
This adds timer wakeups while usage stays in that range. The VM still needs
a fresh report and a successful pool grant to grow. Restoring a saved
guest also restores its original reporter.

**Inspect the VM.** GET returns the profile and a null allocation before
launch. Once running or paused, `allocation` includes the total pool
charge, overhead and extra burst capacity in MiB. A pending growth counts
immediately. A pending reduction counts until unplug completes. Use these
readings alongside guest usage, actual hotplug progress and driver status.

```sh
curl --fail-with-body --unix-socket ./vm.sock http://localhost/memory-reservation
curl --fail-with-body --unix-socket ./vm.sock http://localhost/memory-autoscaling
curl --fail-with-body --unix-socket ./vm.sock http://localhost/hotplug/memory
curl --fail-with-body --unix-socket ./vm.sock http://localhost/memory-reclamation
```

A guarantee reserves capacity in the configured pool. Physical memory is
allocated on demand. The maximum is a limit, with growth subject to
admission and guest cooperation. External schedulers still own their
reservations. Snapshot restore requires a pool on the destination and
rechecks the saved commitment there. See the [benchmark and lifecycle
checks](../benchmarks/intel-reservation/README.md).

### Share a host memory budget

By default each VM makes its own resize decisions. For several VMs on
one Linux host, use one local [pool configuration](../examples/memory-pool.json)
to bound their combined commitments. This works with direct Linux launches
and the API supervisor. No daemon or cluster is required.

```sh
export BLOODBOXER_MEMORY_POOL="$PWD/examples/memory-pool.json"
./build/bloodboxer memory-pool "$BLOODBOXER_MEMORY_POOL"
./build/bloodboxer --api-sock ./vm1.sock
```

Start each participating VM with the same environment and a distinct
socket. The API client cannot choose a different pool. The example uses
a 3,072 MiB budget, 128 MiB of overhead per VM and a 512 MiB host reserve.
For the [four-VM test](../benchmarks/intel-pool/README.md), each VM boots
with 512 MiB and has a 512 MiB hotplug region. Four boot commitments
consume 2,560 MiB, leaving room for two 256 MiB bursts. For automatic
handoff, enable the [guest reporter and autoscaler](#optional-memory-autoscaling)
with a 512 MiB minimum and 1,024 MiB maximum. Free-page reporting is optional.

- **Budget.** Choose `budget_mib` to fit the host and any shared cgroup
  after leaving room for the OS, other workloads and snapshot writers.
  Each VM costs `overhead_mib` plus the largest of the configured minimum,
  current total and requested total. Totals include boot RAM. The minimum
  reserves capacity in the pool. Actual growth still depends on host
  headroom, the guest and its driver.
- **Headroom.** Before admission or growth the VMM also checks Linux
  available memory for the increase plus `host_reserve_mib` (at least
  128 MiB) and checks visible cgroup v2 limits. This is a point-in-time
  guard. The pool neither pins physical RAM nor limits external processes.
- **Pressure.** An automatic request that cannot fit retries on later
  reports. Waiting demand or low headroom lets idle peers shrink after
  one second of continuous low usage per step. The usual minimum and
  guest-pressure checks still apply. Manual requests fail if busy or
  over budget. Retry after inspecting the pool. Requests have no FIFO
  guarantee. Missing telemetry can delay handoff.
- **Lifecycle.** Paused VMs retain capacity. A requested reduction only
  releases budget as the guest actually returns blocks. Free-page reports
  can reduce physical usage without changing the charge. Restore joins the
  destination process's pool and checks the saved sizes again. Exiting
  processes release their leases automatically.

Run `./build/bloodboxer memory-pool "$BLOODBOXER_MEMORY_POOL"` from
another terminal to read `members`, `charged_mib`, `free_mib` and
`growth_waiting` alongside the limits. `waiting_members` counts VMs with
outstanding automatic demand and `waiting_mib` sums their requested
increases. These are observations of pending demand, separate from the
charge. They can change during the scan. Older VMMs signal only the shared
flag. A busy admission lock alone no longer signals peers to reclaim.
Check each VM's `GET /memory-autoscaling` for its reason. The shared budget covers only
participating VMs. It leaves external scheduler reservations unchanged.

**Use a stable file.** All participants must see the same local Linux
inode with flock and OFD locking support. Use an absolute path on a
trusted local filesystem such as tmpfs. Keep it unchanged until every
member exits. Replacing the file creates a separate lock domain. Copies,
network filesystems and independently mounted configuration files are
unsuitable. Each pool supports up to 256 VMs. Use independent OS resource
limits for untrusted workloads.

### Set a total in MiB

After the guest driver starts, use the [Python 3 client](../scripts/resize-memory.py).
It reads boot RAM and the pool geometry from the VM. These commands grow to
8 GiB, request 4 GiB, then read the current status.

```sh
./scripts/resize-memory.py --api-sock ./api.sock --total-mib 8192 --wait 10
./scripts/resize-memory.py --api-sock ./api.sock --total-mib 4096 --wait 10
./scripts/resize-memory.py --api-sock ./api.sock
```

`plugged_total_mib` includes boot RAM. It measures device capacity. Linux
`MemTotal` and host resident memory will differ. A `settled` response means
the device reached `requested_mib`. Without `--wait` the client returns
the current state immediately. With a positive wait it exits 3 if growth
or shrink is still pending and 4 if another writer changed the target.
A timeout leaves the request active. Use `--wait 10` without a new total
to wait again, or set a different target to supersede the request.

Shrink when the workload has headroom. Linux may migrate pages, release
only part of the requested memory or retry later when allocations are
freed. Allow for memory pressure during migration. The host should keep
its reservation for the actual plugged total until release is confirmed.

### Use the API directly

The raw API takes **added** memory. For 8 GiB total, set the pool
target to 8192 minus the 2048 MiB returned by `GET /machine-config`.
Use 2048 for a 4 GiB total or zero to return to the boot floor.

```sh
curl --fail-with-body --unix-socket ./api.sock -X PATCH http://localhost/hotplug/memory \
  -H 'Content-Type: application/json' -d '{"requested_size_mib":6144}'
curl --fail-with-body --unix-socket ./api.sock http://localhost/hotplug/memory
```

A 204 accepts the target. Repeating the same request is safe. Poll GET until
`plugged_size_mib` reaches the requested amount or a caller-defined timeout
expires. Linux may take longer to online the last memory section. Verify
guest capacity before assigning work that depends on it. `GET /machine-config`
always reports the original boot memory. Targets are absolute within the
pool and must be multiples of 2 MiB.

### Save a resized VM

To save a resized VM, pause it and use the usual synchronous
`PUT /snapshot/create` request. Both Full and [Diff](#incremental-snapshots)
preserve the pool, target, plugged blocks and pending interrupts. Enable
`track_dirty_pages` at boot or load for incremental saves. A paused
`PUT /snapshot/load` restores the device automatically. Check
`GET /hotplug/memory` before resuming and use PATCH again to grow further.
A pending resize can continue after resume. To capture a settled size,
wait for the guest to online the memory before pausing.

A fixed-memory snapshot cannot gain a pool at restore. Asynchronous saves,
working set capture and prefetch are unavailable with a pool, even at a
zero target. With TAP, use a synchronous Full save. Vsock saves are unsupported.

Run `./scripts/prepare-hotplug.sh` with Docker, curl and cpio. On a dedicated
Linux x86-64 KVM machine run `./scripts/test-hotplug.py` from the generated
`build/boot-fixture` directory. The test guest writes and verifies 6 GiB of
memory. Run `./scripts/test-memory-resize.py` to check [shrink and regrowth](../benchmarks/intel-memory-resize/README.md)
and `./scripts/test-hotplug-snapshot.py` there to check restored
data and further growth. See the [resize](../benchmarks/intel-hotplug/README.md)
and [snapshot](../benchmarks/intel-hotplug-snapshots/README.md) reports for
reference builds and timings.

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

[block.blood](../block.blood) implements a single synchronous queue with
read, write and flush. It validates descriptor chains and sector bounds
before transferring data between guest RAM and the opened disk. Bloodboxer can [clone a raw file](#copy-on-write-disks).
The host manages volumes for block devices. After growing
the backing store, send `PATCH /drives/system` with the original ID and path,
for example `{"drive_id":"system","path_on_host":"/path/to/root.img"}`.
Use the ID configured during boot. The supervisor briefly pauses a running
guest and leaves an already paused guest paused. It checks the original
open file against the supplied path and rejects replacement or shrinkage.
Never shrink the backing file. The API cannot undo host writes.

A configuration interrupt announces growth to Linux. The guest can then
expand ext4 with `resize2fs /dev/vda`. For a directly launched CLI guest,
`SIGUSR1` still requests a rescan. A failed signal-driven rescan stops the VM.

### Copy-on-write disks

A reflink creates a writable raw file with its own inode. The filesystem
shares the original data blocks until either file changes them. There is
no backing-file chain. Removing a source file does not invalidate its
clones. Budget space for writes as the copies diverge.

**Use a trusted private directory on a single Linux filesystem supporting
FICLONE and O_TMPFILE.** Tested on XFS with reflinks enabled. The source
must be a nonempty regular file with a multiple of 512 bytes. Keep it
quiescent while cloning. The destination must be a new name. The command
needs no KVM access, VM process or external copy program.

```sh
./build/bloodboxer clone-disk ./template.ext4 ./worker-1.ext4
./build/bloodboxer clone-disk ./template.ext4 ./worker-2.ext4
```

For cold boots, pass the worker file as the root disk. For memory restores,
use the **matching** disk, VM state and RAM from one pause interval.

1. Pause the source with `PATCH /vm`. While it remains paused, save the
   state and RAM with `PUT /snapshot/create`. Capture the open root disk
   with the Bloodboxer extension `PUT /snapshot/disk`, for example
   `{"drive_id":"rootfs","path_on_host":"template.ext4"}`. Use the
   configured drive ID. The source keeps its original writable disk.
2. Check both responses before resuming the source. These are separate
   operations. If either fails, discard the incomplete set or retry the
   failed operation with fresh paths while the VM is still paused.
   Keep the completed template files immutable and together. Bloodboxer
   checks disk capacity on restore but cannot identify a wrong same-size disk.
3. Run `clone-disk` on the saved template for each guest. Supply that
   private disk to `PUT /snapshot/load` in the same API process that will
   manage the new VM. Include [network overrides](#networked-clones) for
   networked templates. A disk-only load can use this body.

```json
{
  "snapshot_path": "template.state",
  "mem_backend": {"backend_type": "File", "backend_path": "template.ram"},
  "drive_overrides": [{"drive_id": "rootfs", "path_on_host": "worker-1.ext4"}],
  "resume_vm": false
}
```

The CLI takes a shared nonblocking lock. It refuses a source held by
a cooperating writable VMM, including a paused Bloodboxer instance.
Other programs can ignore advisory locks. Use the paused API to capture
an attached disk. The new file is created with mode 0600 subject to umask.
Publication never replaces an existing name. A directory sync failure
after linking can leave a complete file with uncertain durability. Inspect
it before retrying. No error triggers an automatic full copy.

For a filesystem without reflinks, supply a separate private copy made
while paused. For block devices, keep using storage-layer snapshots such
as LVM thin volumes. See the [Ubuntu comparison and checks](../benchmarks/intel-cow/README.md).

### Reproduce the disk checks

From the project root, use Docker, curl and cpio to prepare a bundle with
a [pinned Ubuntu 24.04 base](../tests/disk-image), a [test PID 1](../tests/disk-init.c)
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

## Persistent virtio-vsock stream

The [command guest](../tests/command-init.c) connects once to host CID 2,
port 5000 and handles all requests on that stream. The host listens on `UDS_BASE_5000` in a private
directory. Bloodboxer opens this one backend at startup and answers the
guest's connection request when it arrives. Firecracker opens its backend
on the guest request. The runner waits for the guest's ready message before
timing either path. No host network, kernel vhost device or shell service is
needed.

[ACPI tables](../acpi.blood) describe the device to kernels without command-line
MMIO discovery. The [Blood device](../vsock.blood) negotiates modern virtio-MMIO
with split rings, copies bounded descriptor chains and signals IRQ5. The
default path uses a Unix socket and wakes KVM on input. The guest has CID 3.
Blood remembers readable input until the socket reports EAGAIN. It retries
when the guest posts buffers or returns credit. The default path requests
refill notifications only when the receive queue runs out of buffers.
Each read fits the space left in the guest buffers after the 44-byte
header. The [pause and resume test](../scripts/test-wakeups.py) queues bursts
across buffer boundaries on both Bloodboxer and Firecracker.

This first implementation supports one guest-initiated stream per boot,
with at most 4096 bytes per packet. The event queue is reserved for future
transport resets. Reconnection, multiple ports, host-initiated connections
and sustained backpressure are unsupported. Invalid packets or a blocked
host write can stop the test VM. Use trusted fixtures only.

### Machine profiles

`BLOODBOXER_MACHINE=compatible` is the default. For a trusted guest that
uses vsock for both readiness and commands, set `BLOODBOXER_MACHINE=minimal`
on a `linux-vsock` launch or a `linux-block` launch with a vsock backend.
The API child inherits this setting. Unknown values and minimal boots
without vsock fail. Leave the default in place for serial, debugging
and snapshot restore.

Minimal omits COM1 from ACPI. Reads of the serial and keyboard controller
ports return an idle bus value. Writes are ignored except for the
`reboot=k` reset command. A guest relying on the serial console will
lose its logs. The interrupt controller, timer, CPU profile and virtio
devices are unchanged. See the [Intel measurements](../benchmarks/intel-machine/README.md)
before choosing a profile.

### Experimental vsock notifications

Select a path with `BLOODBOXER_VSOCK` on a vsock boot. The API child
inherits this setting. The same binary supports all three modes.

| Value | Input and queue handling | Guest interrupt |
| --- | --- | --- |
| `signal` (default) | SIGIO and MMIO on the device loop | KVM_IRQ_LINE |
| `irqfd` | SIGIO and MMIO on the device loop | KVM_IRQFD |
| `eventfd` | Blood task polling the host socket and a KVM_IOEVENTFD for transmit queue 1 | KVM_IRQFD |

For `eventfd`, use `BLOOD_THREADS=2` as in the benchmark. The worker
requires at least two task slots. An unsupported registration or insufficient
task capacity fails startup. The [worker](../notify.blood) shares the device
with the device loop through a Blood mutex. Receive refills still exit to the
device loop, and the guest must leave posted buffers stable until completion.
The worker releases the mutex before waiting. Pause takes the same mutex
through resume, and shutdown wakes and joins the worker before releasing
the socket or RAM. Live vsock snapshot support remains out of scope.

See the [latency, CPU, memory and exit measurements](../benchmarks/intel-notify/README.md)
and the [comparison runner](../scripts/benchmark-notify.sh). Both experimental
modes are for isolated tests with trusted guests.

## Guest networking

The [optional jailed launcher](../SECURITY.md#run-a-jailed-api) creates a
private network with source checks and no external route. The direct
CLI and API below leave network setup to the caller. With a fixed guest
MAC, Bloodboxer drops frames from a different source MAC before MMDS or TAP.

Set `BLOODBOXER_TAP` to the name of a dedicated TAP device for a Linux
guest with ACPI, virtio-MMIO and virtio-net. The caller provides permissions,
addressing, routes and isolation. The device uses one receive and one
transmit queue, a standard Ethernet MTU and no offloads. There is no built-in
DHCP or NAT. Set `BLOODBOXER_MAC` at boot for a fixed unicast MAC.
The API can also enable guest metadata.

Run `./scripts/prepare-net.sh` on the Docker build machine. From the resulting
`build/boot-fixture` directory on the KVM test host, run
`./scripts/test-net.sh` with Python 3, iproute2, unshare, /dev/net/tun and
permission to create a network namespace and TAP. The test exchanges 256
checked UDP datagrams in each direction without an external route. Set
`TEST_API=1` to configure the guest through the native API instead of the CLI.

### Networked clones

Use a separate, isolated network for each copy. Clones inherit the guest
network configuration, including its IP address, MAC and neighbour cache.
Provide a consistent gateway or refresh neighbour entries in the guest.
Bloodboxer attaches the TAP you name. The caller provides network isolation.

1. Before boot, PUT `{"iface_id":"eth0","host_dev_name":"seed0","guest_mac":"02:00:00:11:22:44"}`
   to `/network-interfaces/eth0`. The unicast MAC is optional.
2. To enable guest metadata, PUT `{"version":"V2","network_interfaces":["eth0"]}`
   to `/mmds/config`. Configuration files use the same object under
   `mmds-config`. Boot a template that waits for a signal before requesting
   its identity. Avoid secrets in the template. Guest RAM and disk retain
   anything the guest already received, including cached metadata.
3. Quiesce applications and pause. Disk-backed guests can use the
   [paired checkpoint workflow](#paired-disk-and-ram-checkpoints).
   For the separate-file workflow, create a synchronous Full snapshot.
   Use [private disk clones](#copy-on-write-disks) for writable guests. The snapshot captures the
   virtqueues and device interrupt state. Frames pending on the host TAP
   and MMDS connections are discarded. Reconnect external sessions.
4. Start a fresh API process per clone. PUT a request like this one to
   `/snapshot/load` with the original interface ID and a dedicated TAP.
   A missing or mismatched override fails before any vCPU runs.

```json
{
  "snapshot_path": "template.state",
  "mem_backend": {"backend_type": "File", "backend_path": "template.ram"},
  "network_overrides": [{"iface_id": "eth0", "host_dev_name": "clone0"}],
  "resume_vm": false
}
```

5. With MMDS enabled, PUT a fresh document such as
   `{"meta-data":{"id":"clone-0"}}` to `/mmds` while paused.
   PATCH `/vm` with `{"state":"Resumed"}` and let the guest fetch its identity.
   A new supervisor starts with an empty store. Tokens from the template
   are invalid. Guest processes must refresh any identity they cached.

The guest needs an IPv4 source address and a route to `169.254.169.254`
on this interface. Request a token with HTTP PUT to `/latest/api/token`
using `X-metadata-token-ttl-seconds` (1–21600 seconds). GET `/meta-data`
with `X-metadata-token` and `Accept: application/json`. The
[example guest](../tests/clone-init.c) exercises both requests.

This experimental V2 subset serves one bootstrap connection at a time.
Issuing a token replaces the previous one. It serves JSON at the root and
object paths, accepts up to 4096 bytes of HTTP request headers and closes
after each response. It has no V1 mode, custom metadata address, directory
listing, keep-alive or TCP retransmission timer. Retry interrupted requests
on a new connection. TAP snapshots do not support dirty tracking, async
saves, working set training or prefetch. For a direct CLI restore, supply
`BLOODBOXER_TAP` and the saved `BLOODBOXER_IFACE` (default `eth0`).
Use the API to supply metadata. See the [clone comparison](../benchmarks/intel-clones/README.md)
for test setup and timings.

## Snapshots and the control API

Linux installs seccomp automatically. The direct socket accepts the
service UID or root. The [jail](../SECURITY.md) requires root peers and
private paths directly under `/vm`. Its restore workflow requires a
matching TAP, a V2 template, explicit metadata refresh and a separate
resume. See the [one-use guest identity endpoint](../SECURITY.md#restore-a-clone).

The [native HTTP supervisor](../api.blood) is built into Bloodboxer. It runs
one VM and requires no Python installation. On Linux, run the following
from a private directory with a trusted client. The socket must be unused.

```sh
bloodboxer --api-sock ./api.sock
```

For a local build the executable is `./build/bloodboxer`. Add
`--config-file FILE` to boot immediately from JSON. Set `--id ID` to override
`anonymous-instance`. Use 1–64 ASCII letters, digits, hyphens or underscores.
The supervisor starts a separate copy of the executable via /proc/self/exe.
The child inherits standard streams and exits with the supervisor. The
supervisor exits after guest shutdown. Only trusted callers should have
access to the socket. They can supply host file paths.

Use one HTTP/1.0 or HTTP/1.1 request per Unix socket connection. Send a
Content-Length for a JSON body. Headers are limited to 8 KiB, bodies and
config files to 64 KiB, and JSON nesting to 32 levels. Chunked requests
are unsupported. The supervisor handles one request at a time. It allows
five seconds to read each request and normally 20 seconds for a VM acknowledgement.
A failed launch can be retried. Losing an acknowledgement after startup
ends the instance because the supervisor cannot establish its state.

| Operation | Current subset |
| --- | --- |
| Inspect | GET / for instance details, GET /version for the API target and GET /vm/config for the current configuration |
| Configure | PUT /machine-config with 1–8 vCPUs and 256–16384 MiB. PATCH changes individual fields before boot. PUT /boot-source takes a kernel and optional boot arguments. Choose an initrd or one writable root drive. |
| Elastic reservation | [PUT /memory-reservation](#elastic-sandbox-reservations) before boot. GET reads the profile and current pool charge. |
| Reclamation | PUT /balloon before boot. GET /balloon reads the configuration and GET /memory-reclamation reports [driver activity](#return-free-pages-to-the-host). |
| Memory | PUT /hotplug/memory before boot. PATCH updates the [pool target](#resize-guest-memory-live) and GET reports progress. |
| Disk | PUT /drives/{drive_id} before boot. PATCH the same ID and path to [refresh capacity](#boot-a-writable-root-disk). |
| Attach | PUT /vsock with CID 3 or PUT /network-interfaces/{id} with a TAP name. The vsock backend supports one guest-initiated connection to port 5000. |
| Run | PUT /actions with InstanceStart, PATCH /vm with Paused or Resumed, GET / for state |
| Hibernation | [PUT /lifecycle](#automatic-hibernation) to configure idle timers, suspend, release memory and wake on demand. |
| Single-use clones | [PUT /snapshot/prepare and PUT /snapshot/activate](#single-use-prepared-clones) restore a jailed VM ahead of time and claim it once. |
| Checkpoint | [PUT /snapshot/checkpoint](#paired-disk-and-ram-checkpoints) saves a paused VM with its disk. PUT /snapshot/load with checkpoint_path creates a private disk. |
| Save | Pause, then PUT /snapshot/create with Full or [Diff](#incremental-snapshots), snapshot_path and mem_file_path. Choose two unused paths. |
| Load | On a fresh instance, PUT /snapshot/load with snapshot_path, a File mem_backend and optional resume_vm. Pass a [private rootfs](#copy-on-write-disks) in drive_overrides for disk guests. |
| Metadata | Before boot or with MMDS enabled, PUT /mmds replaces host metadata, PATCH applies a JSON merge patch and GET reads it. The serialized store is limited to 51200 bytes. |

The [compatibility matrix](api-compatibility.md) lists the restrictions for each
operation. Without a guest metadata interface, all three MMDS operations
return HTTP 400 after launch. This changes previous host-only behavior.
The VMM excludes its metadata document from configuration export and device state. Guest memory can still contain previously delivered values.

For separate files, `PUT /snapshot/load` accepts either a File `mem_backend` or the legacy
`mem_file_path`. Either `enable_diff_snapshots` or `track_dirty_pages`
can enable tracking. Use `huge_pages: "Transparent"` for a host memory hint.
`"Snapshot"` leaves the existing hint unchanged. The image does not record
the original hint. With `clock_realtime: true`, KVM advances the saved
kvm-clock by elapsed wall time since capture. This requires a snapshot with
a host realtime sample. The option defaults to false. It does not advance
the guest TSC or change the separate [pause policy](#guest-time-while-paused).

See [the integration test](../scripts/test-snapshot.py) for complete requests.
For HTTP or JSON launches, use `"machine-config": {"vcpu_count": 4, "mem_size_mib": 4096}`
for four vCPUs and 4 GiB. The supervisor takes both values from configuration, independent
of the CLI environment. For compatibility the unconfigured pre-boot query
reports 128 MiB. Omitting machine configuration boots with 256 MiB.
Set it explicitly for portability. After launch or restore, `GET /machine-config`
reports the configured vCPU maximum and RAM size. The supervisor passes
`BLOODBOXER_ONLINE_VCPUS` to fresh Linux guests. Use the guest's
`/sys/devices/system/cpu/online` to inspect the active set.

Pause can return a busy error until the guest consumes bytes already in
the serial receiver. Input sent while paused remains in the host pipe for
resume and is excluded from saved state.

Full snapshots support a 1–8 vCPU serial guest with an initramfs or one
virtio-block root disk. A [networked guest](#networked-clones) can use one TAP.
Vsock state is unsupported. For native snapshots, use the same host and VMM build.
The default `BLOODBOXER_CPU=auto` uses the native CPU on a fresh boot
and reads the saved profile on restore. To boot for a second host, set
[`BLOODBOXER_PEER`](portable.md) to its `probe-portable` output before
starting the source. Explicit CPU and clock settings constrain restore.
The native
[KVM state](../cpu_snapshot.blood) includes CPU, clocks, interrupt controllers, serial,
keyboard controller and block queue state. Native profiles support the original
4 KiB XSAVE layout. Portable v1 and v2 use legacy x87/SSE state.
[Portable AVX2](portable.md#opt-in-to-avx2) uses the standard XSAVE
layout with x87, SSE and YMM components. These files are incompatible
with Firecracker snapshots.

Full snapshots default to `Auto`. On fresh fixed anonymous RAM the
[Blood writer](../snapshot.blood) uses the paused process page map to
write runs of present **and swapped** pages directly. Untouched pages
remain holes. Populated zero pages may occupy space. Restored file
mappings, hotplug and inaccessible page maps use the sparse scanner.
Explicit `Sparse` also forces that scanner. It checks the first eight bytes of each 4 KiB page for long runs of populated
pages. It can write those runs directly from paused guest RAM. A zero
prefix is inconclusive, so mixed batches still get a full SIMD scan.
Zero pages read back as zeros, including at the end of RAM.
Logical size is boot RAM plus any configured pool and a 4 KiB header.
Unplugged blocks remain sparse even in dense mode. A restore uses
the saved capacity. The gap between 3 GiB and 4 GiB takes no space
in the file. Allocated storage depends
on the filesystem and can grow when copying or mapping a sparse file.
The optional Bloodboxer field `memory_mode` on `PUT /snapshot/create`
accepts `"Auto"`, `"Sparse"` or `"Dense"`. Dense can save time on nearly full guests.
All three use the same load request. Fixed-memory snapshots use version 1
for one native vCPU, version 2 for native SMP or version 3 for portable
profiles. With a pool, the corresponding formats are version 4 for native
and version 5 for portable. Network snapshots set an additional flag and
append a 156-byte NIC record. Portable restores require the saved CPU profile.
Restore always uses the saved CPU count and RAM size. A paused restore
leaves all CPUs stopped until the resume request.

Keep the state and RAM files private, trusted and immutable. The reader
checks sizes, format, a shared generation ID and selected CPU properties.
These checks cannot authenticate contents. Each restore privately maps
the RAM file and faults pages in on demand. The original files must remain
intact for the life of the VM. For disk guests, use a
[paired checkpoint](#paired-disk-and-ram-checkpoints) or copy the
external disk **while paused** and provide each clone a writable copy of
that exact image. The separate-file reader checks disk capacity only. Quiesce applications
before saving and account for cloned identities, secrets and randomness.

For a direct resume without HTTP, run
`./build/bloodboxer restore STATE MEMORY [ROOTFS]` with a dedicated stdin
pipe. For the end-to-end tests, prepare the command and disk fixtures,
then run `./scripts/test-snapshot.py` and `./scripts/test-snapshot.py --disk`
from the fixture directory on Linux KVM. Add `--measure-api` to include fresh
supervisor processes.

### Automatic hibernation

This opt-in [Blood supervisor policy](../lifecycle.blood) keeps one API
socket available while the KVM child sleeps or exits. It is local to one
supervisor on one host. Use a trusted, non-jailed guest with a serial
console and either an initramfs or one dedicated writable regular-file
root disk. Disable dirty tracking and vsock. A TAP must remain available
by the same name on restore. Network packets cannot wake the VM.

The [example policy](../examples/lifecycle.json) has three deadlines
measured **from the last activity**, in whole seconds. They must be
positive, strictly increasing and no greater than 2,147,483 seconds.
Automatic hibernation is off until you supply a policy.

| Time | GET /lifecycle state | What changes |
| ---: | --- | --- |
| 0 s | Running | Commands run normally. |
| 60 s | Idle | The guest still runs. With memory autoscaling and fresh low-use reports, the shrink window drops to one second. Existing utilization, pressure and minimum-size checks still apply. |
| 300 s | Suspended | vCPUs pause. The guest keeps its memory and pool reservation. |
| 900 s | Hibernated | A synchronous sparse Full save finishes, then the KVM child exits and releases its pool charge. The supervisor stays up. |

**Storage.** Choose an absolute private directory per VM on disk. Keep
the directory, its parents and any root disk under the same trusted
operator's exclusive control. The directory must belong to the supervisor
user with no group or other access. Reserve the names `state` and `memory`.
Both must be absent at save time. Leave enough space for the full guest
plus device state. A RAM-backed store can keep consuming host RAM even
when the VM process is gone.

Use the [optional client](../scripts/lifecycle.py) from the project root.
It creates the final directory with mode 0700 if absent. For example, with
a running VM on `./api.sock` and a private working directory on disk

```sh
./scripts/lifecycle.py --socket ./api.sock enable "$PWD/sleep"
./scripts/lifecycle.py --socket ./api.sock status
./scripts/lifecycle.py --socket ./api.sock hibernate
./scripts/lifecycle.py --socket ./api.sock activity
```

Pass `--policy FILE` after the directory to replace the example timers.
The same JSON works under the top-level `lifecycle` key of a boot config.
For an existing snapshot, first load and resume, then enable the policy.

| API operation | Behavior |
| --- | --- |
| PUT /lifecycle | Supply the policy before boot or while running. Send `{"enabled":false}` to disable. Wake a sleeping VM first. |
| GET /lifecycle | Read the policy, state, hibernation count and last error without extending the deadline. The count resets on reconfiguration. |
| PUT /lifecycle/activity | Send `{}` before handing work to the guest. Wait for 204. This renews the timer and wakes an automatically sleeping VM when `wake_on_request` is true. |
| PUT /lifecycle/wake | Send `{}` to wake explicitly even when automatic wake is off. |
| PUT /lifecycle/hibernate | Send `{}` to save and release immediately. Repeating while hibernated is safe. |

**Activity contract.** The supervisor checks recent serial input at idle
and suspend deadlines. While asleep, an input pipe can wake it without
consuming the command. Regular files and terminals do not provide this
wake path. For network work, long computations and open sessions, call
the activity endpoint before dispatch and periodically while work is
active, at an interval shorter than the idle deadline. The VMM cannot
infer application activity from CPU use, output or TCP connections.
Polling status does not renew timers. A manual `PATCH /vm` pause always
requires a manual resume. While suspended or hibernated, wake the VM
before issuing device operations.

**Recovery.** An ordinary save error during automatic hibernation resumes
the guest and disables the policy. Inspect `last_error`, resolve storage
conflicts and re-enable it. Saves serialize with other API operations and
wait for storage completion without the ordinary 20-second acknowledgement
limit. Client timeouts can leave an operation's outcome unknown. Check
status before retrying. The VMM never replays application commands.

While hibernated, the original root disk stays in place. The supervisor
takes an advisory disk lock and checks file identities and change times
across the handoff. This resumes the same VM using its existing disk.
Use [paired checkpoints](#paired-disk-and-ram-checkpoints) to clone a VM.
A changed file or a failed pool admission prevents wake. The files remain
available for inspection or retry. After a failed serial wake, resolve the
error and use an explicit wake. Successful restore removes the two names.
The restored guest can retain private mappings of the backing file until
it exits. Account for that storage during the next save.

The live supervisor holds the timer and file identity records. If it exits
while hibernated, automatic wake is unavailable. Recover only a verified
completed, unconsumed Full pair with the original root disk and compatible
build through `PUT /snapshot/load`. A directory left by a crash alone is
insufficient evidence that a guest is safe to resume. See the [measurements
and KVM tests](../benchmarks/intel-hibernate/README.md).

### Single-use prepared clones

Use a prepared VM when a controller can keep capacity ready ahead of a
burst. Each slot is a complete paused VM with a private identity boundary,
disk, namespace and resource limits. It already holds KVM descriptors,
memory mappings and a dedicated UID. Count those resources against the
host budget even if the slot never receives a request.

Use the [jailer prerequisites](../SECURITY.md#run-a-jailed-api) and an
offline, trusted [paired checkpoint](#paired-disk-and-ram-checkpoints).
The guest must have a fixed MAC, V2 MMDS, `eth0`, a root disk and a
[guest initialization barrier](../SECURITY.md#restore-a-clone). This
launcher does not supply a shared memory pool. Use a checkpoint without
a pool requirement. Use a protected, root-owned 0700 parent on the same
reflink filesystem for the checkpoint and disposable directories. Exclude
other writers, open writable descriptors and nested mounts.

Run the following on an isolated test host as root. The first script
takes ownership of the offline checkpoint **in place**. It preserves the
inodes and makes the two directories 0555 and their three files 0444.
Keep the parent private. Permissions cannot authenticate a checkpoint.
The second script needs curl and prints a unique socket path after the
paused restore succeeds. It stays in the foreground.

```sh
./scripts/seal-checkpoint.sh /srv/private/generation
./scripts/run-prepared.sh /opt/bloodboxer/bloodboxer box01 /srv/private \
    768 150 64 100 02:00:00:11:22:44 169.254.169.2 169.254.169.1 /srv/private/generation
```

The root controller uses the printed path for one assignment. Here `SOCKET`
holds the path and `METADATA` names a file with a fresh JSON document.

```sh
curl -q -fsS --noproxy '*' --unix-socket "$SOCKET" -X PUT \
    -H 'Content-Type: application/json' --data-binary "@$METADATA" \
    http://localhost/snapshot/activate
```

A 204 acknowledges resume. Wait for the cooperating guest to refresh its
identity and signal readiness before giving it tenant work. On any
ambiguous response discard the slot. Never reassign it or reuse the path.
Stop the service with `systemctl stop "bloodboxer-$(id -u box01)"`.
**The wrapper deletes all writes**, including the clone disk, once systemd
has collected the unit and its cgroup. Killing the wrapper with SIGKILL or
losing the host can leave resources behind. Reconcile unit state and
private storage before reusing the account.

For custom controllers, [run-jailed.sh](../scripts/run-jailed.sh) accepts
`--template DIR` before the binary. It binds one generation read-only
at `/vm/template` and leaves writable storage management to the caller.
The following routes are Bloodboxer extensions.

| Request | Contract |
| --- | --- |
| `PUT /snapshot/prepare` | Same body as a paused jailed load. The wrapper sets `checkpoint_path` to `/vm/template`, TAP override to `tap0` and disk destination to `/vm/clone`. No preloaded document or automatic resume. |
| `PUT /snapshot/activate` | One nonempty MMDS object, up to 51,200 encoded bytes. The supervisor serializes claims. One child control message installs the document and resumes. A second claim fails even after another pause. |

Until activation, read-only queries remain available. Direct metadata
updates, ordinary resume and all other mutations are rejected. The
existing `/snapshot/load` path keeps its original behavior. See the
[measured preparation and activation costs](../benchmarks/intel-isolated/README.md).

### Combined activation and batch clients

A trusted guest init can start [refresh-identity](../guest/identity/main.blood)
before freezing the template. Give the helper a private stdin pipe and
capture stdout privately. Keep the writer empty until restore. Close the
unused pipe ends in both processes. Do not start user code or put a seed,
token or tenant configuration in the template.

After the controller claims a prepared jail, get a **fresh** MMDS V2
token and request `GET /latest/bloodboxer/activation` with that token.
The octet-stream body contains the following fields in order.

| Bytes | Meaning |
| --- | --- |
| 0–3 | ASCII `BB01` |
| 4–7 | Four lowercase hex digits giving the encoded metadata length |
| 8–103 | Same 96 hex bytes as the one-use identity endpoint |
| 104 onward | JSON value of `meta-data`, 1–1,024 encoded bytes |

Write the complete response body to the helper and close stdin. Require
exit code 0 and exactly the expected metadata on stdout before accepting
commands. The helper validates framing and seed encoding, reseeds Linux,
replaces machine ID, sets hostname and returns the metadata. The caller
must validate the metadata against its application contract. Discard the
clone on a timeout, lost response or unexpected identity. Never log the
record. The VMM serves it only after `/snapshot/activate`, before the first
document replacement. A successful read consumes **both** identity routes.
For larger payloads or ordinary restores, keep the separate V2 requests
and the 96-byte helper input. [The test init](../tests/clone-init.c) exercises
both paths.

For up to 128 trusted local API sockets, the optional Linux client
`bloodboxer activate-batch claim SOCKET...` takes one nonempty JSON object
per socket on stdin, each prefixed by its unsigned two-byte big-endian
length (maximum 2,048 input bytes). Supply all frames in argument order.
After connecting, the client writes byte `0xff` to stdout. Immediately
send byte `0x01` on stdin to release the batch. Each following output
byte is the zero-based index of one completed HTTP 204 response, in
completion order. Wait for a zero exit and check every expected index.
The release starts a five-second response deadline. Arrange a caller
timeout for input and preconnection. The API also limits idle peers.
A failed batch can leave some guests running. Discard unconfirmed
instances and never replay a claim. This transport reports supervisor
responses only. Independently check guest readiness.

The `split` client mode uses PUT /mmds followed by PATCH /vm on ordinary
paused VMs for interoperability tests. It cannot claim a prepared jail.
See [benchmark-isolated.py](../scripts/benchmark-isolated.py) for framing
and [measurements](../benchmarks/intel-latency/README.md) for costs.

### Guest time while paused

Bloodboxer freezes the KVM clock and guest timestamp counters by
default (`BLOODBOXER_PAUSE_CLOCK=freeze`). This keeps Linux from charging
the paused interval to a running thread, which can [delay the first
reply](../benchmarks/intel-resume/README.md) under load. Every save
during the same pause uses the same clock reading.

Set **`BLOODBOXER_PAUSE_CLOCK=elapsed`** on the API process to let guest
time advance during pauses as in earlier builds. The source setting
controls time up to capture. The destination setting controls the wait
between a paused load and resume. Set it on both processes for consistent
behavior. The policy is local to each process and does not change the
snapshot format. It cannot remove time already recorded by the source.

Freezing requires x86 KVM vCPU TSC offset support. If the startup probe
fails, use `elapsed` to launch a controlled guest on that host. Timers
may still be pending on resume. This setting does not synchronize wall
time with external services or freeze every device timer.

### Paired disk and RAM checkpoints

Use a checkpoint to resume a disk-backed guest on the same host or
start several independent copies. A single synchronous request captures
the paused CPU and devices, sparse RAM and a reflink of the open root
disk. It works with [elastic reservations](#elastic-sandbox-reservations)
and [networked clones](#networked-clones). Vsock is unsupported.
The checkpoint is independent of any incremental snapshot chain.

**Storage requirements.** Use a trusted private directory on the same
local filesystem as the root disk and all writable copies. The filesystem
must support reflinks, unnamed temporary files, user extended attributes,
directory sync and no-replace rename. Tests use Linux XFS with reflinks.
Keep the checkpoint intact and immutable throughout the life of every
clone. The binding uses local inode metadata. Copying the files to
another filesystem or stripping extended attributes breaks the binding.
For cross-host transfers, use the separate Full snapshot and disk workflow.

**Capture.** Quiesce applications and flush guest writes first. Pause
with `PATCH /vm` and `{"state":"Paused"}`. Choose a fresh directory name
under an existing parent. Send this body to `PUT /snapshot/checkpoint`.

```json
{"directory":"/vm/checkpoints/run-1"}
```

A 204 response leaves the original paused. It can resume independently
on its original disk. Each checkpoint contains `snapshot/state`,
`snapshot/memory` and `snapshot/disk`. A successful load creates a new
writable disk without modifying the saved one.

**After an interruption**, send the same directory body to
`PUT /snapshot/status` on a live or new supervisor. `Pending` indicates
a writer, `Complete` indicates a published generation with matching
headers and disk label, and `Failed` indicates an abandoned directory.
Missing or inconsistent files can return HTTP 400. A timeout can end
the source VM. Check status before assuming publication succeeded.
Keep the previous generation until the new one is complete. Never
restore `pending/` or reuse a job name. Failed captures can leave large
staging files. Remove an abandoned directory only after its writer exits.

**Restore.** Start a fresh API supervisor. For elastic guests set
`BLOODBOXER_MEMORY_POOL` and allow enough budget for the saved allocation
and pending growth. Send this example to `PUT /snapshot/load`.

```json
{
  "checkpoint_path": "/vm/checkpoints/run-1",
  "drive_overrides": [{"drive_id":"rootfs","path_on_host":"/vm/disks/clone-1.img"}],
  "network_overrides": [{"iface_id":"eth0","host_dev_name":"clone1"}],
  "resume_vm": false
}
```

Use a **new destination path** per clone. The VMM creates the disk and
refuses to overwrite any existing entry. A failed launch after linking
the disk can leave that private file behind. Omit `network_overrides`
for guests without a NIC. With a NIC, provide a dedicated isolated TAP,
set fresh metadata while paused, then resume with `PATCH /vm` and
`{"state":"Resumed"}`. The guest must refresh its identity and reconnect.
The reporter resumes with its saved process state. The VMM waits for a
fresh report before making an autoscaling decision.

Use `checkpoint_path` alone to select the generation. Mixing it with
separate state or RAM paths fails. The generation checks catch accidental
file swaps and ordinary disk edits. They do not authenticate files,
validate all payload bytes, or protect against an untrusted host writer.
See the [crash test and comparison](../benchmarks/intel-checkpoint/README.md).

### Incremental snapshots

Use incremental saves for a serial guest that you checkpoint repeatedly.
Tracking costs time on the first write to each page after a save. It is
off by default. See the [measurements](../benchmarks/intel-dirty/README.md)
and [complete client example](../scripts/test-dirty.py).

1. Set `"track_dirty_pages": true` in `PUT /machine-config` before boot.
   Pause the VM and save a normal `Full` pair. Every successful full
   save starts a new chain. Keep the base RAM file.
2. Resume the guest, pause again and issue `PUT /snapshot/create` with
   fresh paths for each checkpoint. Omit `memory_mode` for diffs.

```json
{
  "snapshot_type": "Diff",
  "snapshot_path": "step1.state",
  "mem_file_path": "step1.diff"
}
```

3. On a fresh supervisor, issue `PUT /snapshot/load` with the **last**
   state file, the **full** RAM file and all deltas in save order.
   `diff_paths` is a Bloodboxer extension. Enable tracking on load only
   if you want to continue the chain.

```json
{
  "snapshot_path": "step1.state",
  "mem_backend": {
    "backend_type": "File",
    "backend_path": "base.mem",
    "diff_paths": ["step1.diff"]
  },
  "track_dirty_pages": true,
  "resume_vm": true
}
```

For disk guests, also pass the matching private disk in `drive_overrides`.
Keep the base and **all** delta files immutable for the VM's lifetime.
The direct command is `./build/bloodboxer restore STATE BASE ROOTFS DIFF...`.
Pass `''` for ROOTFS on an initramfs guest. Set `BLOODBOXER_TRACK_DIRTY=1`
for tracking with the direct CLI.

Take a new full snapshot after 64 deltas, or sooner to bound restore cost.
A missing or out-of-order layer, mismatched state, or truncated file fails
before the VM runs. Generation IDs do not detect arbitrary corruption.
After a failed file write, retry with fresh paths. A failure to read the
kernel dirty log requires a new full save. The two files are synced
separately. A host crash can leave an incomplete pair.

### Asynchronous snapshots

This optional API for fixed-memory guests shortens the pause by writing a private
copy-on-write view in a separate process. The normal `PUT /snapshot/create`
remains synchronous. Use a private, trusted local filesystem that supports
directory sync, advisory locks and `renameat2` with `RENAME_NOREPLACE`.
The writer also requires Linux `close_range`. Reserve host memory for pages
the running guest may replace before the save finishes. Heavy writes can
approach an extra guest's worth of RAM.

1. Pause the VM. For a disk guest, take a matching private snapshot of
   the external disk before resuming. The writer saves RAM and VM state
   only. Keep the disk and all ancestor files with the checkpoint.
2. Send `PUT /snapshot/async` with a **new** directory in an existing
   parent. Pick a unique absolute path so another process can recover it.

```json
{"snapshot_type":"Full","directory":"/var/lib/bloodboxer/point-1"}
```

3. After `202 Accepted`, the frozen view exists and the guest is still
   paused. Send `PATCH /vm` with `{"state":"Resumed"}` when ready. Keep
   the guest and supervisor alive until completion. Only one save may be
   in flight. A second save while the writer is active fails.
4. Poll `GET /snapshot/status` for the latest accepted asynchronous save.
   After a disconnect or restart, use `PUT /snapshot/status` with
   `{"directory":"/var/lib/bloodboxer/point-1"}`. This lookup is read-only
   with respect to the snapshot contents and works on a fresh supervisor.

| Response body | Action |
| --- | --- |
| `{"state":"Pending"}` | The writer holds the lock. Poll again. |
| `{"state":"Complete"}` | Use `snapshot/state` and `snapshot/memory` under the requested directory with the usual load API. |
| `{"state":"Failed"}` | No published pair exists. Keep the prior checkpoint. If the guest is alive, retry at a fresh path. |

A missing directory, invalid pair or status I/O error returns HTTP 400.
Use only completed pairs. Never load `pending/`. An interrupted writer
can leave partial files there. Discard abandoned directories only after
confirming failure and checking that no caller still needs them. Keep
completed files immutable. A status check verifies the generation and
file structure without authenticating the data.

Use `"snapshot_type":"Diff"` for a tracked VM with a valid baseline.
Append the completed `snapshot/memory` file to `diff_paths` and use its
matching `snapshot/state`. Both synchronous and asynchronous saves can
continue the same chain. A very fragmented delta exceeding 65,536 runs
requires a synchronous save or a new full snapshot.

See the [client example and crash tests](../scripts/test-persist.py) and
[performance results](../benchmarks/intel-persist/README.md). Process
failure tests do not establish power-loss safety on physical storage.

### Finalizing a background copy

For a fixed-memory serial guest with `track_dirty_pages` enabled, an
optional second pause can capture changes made during an asynchronous
Full save. The first generation remains immutable. The second generation
depends on its base. This path excludes network interfaces, vsock and
virtio-mem. An attached root disk requires reflink support in the job
directory. Keep all files in a private trusted directory.

1. Start an [asynchronous Full](#asynchronous-snapshots) in a new directory,
   resume and poll until the base reports `Complete`. Retain the matching
   original disk if the base must also be independently usable. Do not
   take intervening RAM snapshots.
2. Quiesce applications as needed and pause again. Send
   `PUT /snapshot/finalize` with the same directory and a positive
   `max_dirty_mib` limit up to 16,384. For example, the following
   request permits at most 128 MiB of dirty RAM.

```json
{"directory":"/var/lib/bloodboxer/point-1","max_dirty_mib":128}
```

3. A 204 response means the final state, packed delta and optional
   private disk have been synced and published under `final/`. Resume
   explicitly. The limit covers changed page bytes only. If exceeded,
   the VM remains paused with its dirty union intact. Retry with a
   higher limit or take a new Full. Other failures or lost responses
   can leave files behind. Keep the previous generation and use a
   fresh job. Never load `finishing/`. The async status API describes
   the **base only**.
4. Load `final/state` with a File backend using `snapshot/memory` as
   `backend_path` and `final/delta` as the sole entry of `diff_paths`.
   For a disk VM supply a new writable clone of `final/disk` as the drive
   override. Keep the matching generation together. The standard
   incremental format does not authenticate a disk supplied by the caller.

[Measurements](../benchmarks/intel-latency/README.md) include both pauses,
guest work and elapsed time until publication. Heavy writes can slow
down while the forked writer holds the original pages. Prefer a single
synchronous save when completion time matters more than interruption.

### Working set prefetch

This experimental extension is for repeated restores of the
**same fixed-memory snapshot**. It works with a full file or a chain of deltas. Dirty
tracking is independent. Omit `prefetch_path` for ordinary demand paging.

1. Restore a disposable clone without prefetch. Run the command that
   future clones need first, then pause immediately. Before saving any
   new snapshot, send `PUT /snapshot/working-set` with
   `{"profile_path":"first-command.work"}`. Choose an unused path.
2. Keep the profile next to the immutable snapshot files. On fresh
   instances, include it in the File backend of `PUT /snapshot/load`.

```json
{
  "snapshot_path": "step1.state",
  "mem_backend": {
    "backend_type": "File",
    "backend_path": "base.mem",
    "diff_paths": ["step1.diff"],
    "prefetch_path": "first-command.work"
  },
  "resume_vm": true
}
```

For a full snapshot, omit `diff_paths` and supply the matching full state.
For direct restore, set `BLOODBOXER_PREFETCH` to the profile path.
A missing, malformed or mismatched profile fails the load. Retry without
it on the same supervisor. Treat profiles as private and trusted.

The training VM must be able to read `/proc/self/pagemap`. A profile
describes resident guest RAM pages, including pages mapped incidentally
by Linux or while applying a delta. Capture fails for an empty working
set or one exceeding 32 MiB or 1,024 runs. Use a shorter training window
or ordinary demand paging in that case.

Bloodboxer samples the file cache first. When most probes miss, it
sends read hints for the recorded ranges. With `BLOOD_THREADS=2` a Blood
task can overlap those hints with CPU setup. With one available task
slot the same hints run synchronously. Check the [timings and
limitations](../benchmarks/intel-prefetch/README.md) before enabling it.

## Compatibility reference

With Python 3 and a local Firecracker v1.19.0 binary, run
`./scripts/check-reference.py /path/to/firecracker`. It starts two disposable
instances, sends [62 pre-boot requests](../tests/preboot.json) over Unix sockets
and compares the normalized results with [the fixture](../tests/firecracker-1.19.0.json).
Repeat with `./scripts/check-reference.py ./build/bloodboxer`.
Run `./scripts/test-api.py ./build/bloodboxer` to check HTTP framing,
validation, failed launches and socket cleanup on Linux without KVM.
These pre-boot checks use disposable fixture paths. See the [live API
comparison](../benchmarks/intel-live-api/README.md) to test running guests,
snapshot restore and disk growth on KVM.
