# Bloodboxer internals and tests

## How it works

[main.blood](../main.blood) owns the guest program, VM lifecycle, x86 initialization
parameters and resource lifetimes. [ownership.blood](../ownership.blood)
uses linear types for the KVM device, VM, vCPU, guest RAM, run page,
root disk, TAP, vsock, serial pipe and snapshot files.
The Linux ABI still receives raw descriptor numbers and addresses.
[events.blood](../events.blood) defines wakeup priorities and routes MMIO.
The [device loop](../linux.blood) drains pending pause, serial or vsock input,
network and disk events before reentering KVM. Serial and vsock are
mutually exclusive input modes. Both use SIGIO by default. [Blood](../host_events.blood) configures the descriptors, performs
nonblocking reads and polls the SMP event and signal descriptors. A
native handler records blocked signals during single-vCPU operation.
[snapshot.blood](../snapshot.blood) validates the shared file header and
generation, requests a private RAM mapping and writes the snapshot pair.
[CPU snapshots](../cpu_snapshot.blood) preserve the register layout,
check CPU compatibility and order the [register requests](../registers.blood).
[device_state.blood](../device_state.blood) and [block.blood](../block.blood)
validate the fixed-width version 1 device record before applying it.
[linux.blood](../linux.blood) validates ELF
segments, prepares the [Linux boot protocol](https://docs.kernel.org/arch/x86/boot.html)
structures and handles COM1 and reset requests. [virtio.blood](../virtio.blood)
provides the shared MMIO registers and split-ring handling for disk, network and
socket devices. [device_io.blood](../device_io.blood) installs the guest memory
and device I/O services once per task. The queue handlers work with guest
offsets and fixed scratch space. [KVM operations](../kvm.blood), [mappings](../mappings.blood)
and [exit decoding](../run.blood) use Linux x86-64 layouts. Blood calls the
system C library for ioctl, mmap and other OS primitives. The compiler
checks zero-allocation budgets on the single-vCPU run path, SMP wait,
exit decoder, MMIO decoder, IRQ injection and direct disk transfers.

[Disk cloning](../cow.blood) uses linear file handles for the source,
destination directory and unnamed output. The paused path borrows the
already locked and synchronized disk descriptor from the device loop.
The offline path takes a shared lock. After FICLONE, Blood checks capacity
and syncs the inode. [Blood](../files.blood) links the unnamed file into the
pinned directory and syncs that directory. The virtio-block request path
is unchanged. [Offline tests](../scripts/test-cow.py) cover sparse writes,
growth, contention and publication. The [live fixture](../scripts/clone_disk.py)
also swaps the source pathname during a paused capture.

[Paired checkpoints](../checkpoint.blood) reserve bit 10 in the state
and RAM version words. A private directory lock covers synchronous
capture through publication. Blood stages both files under the open
directory via procfs. It stores a 48-byte `user.bloodboxer.checkpoint`
attribute on the unnamed disk reflink. The first 16 bytes are the random
generation ID. Four little-endian u64 values record inode, size, mtime
seconds and nanoseconds. Blood syncs the disk including the attribute,
links it, syncs the staging directory and publishes it with
`renameat2(RENAME_NOREPLACE)`. Status and restore repeat the directory
sync in case the writer died between rename and the final barrier.

The private restore argv reserves an empty RAM path for checkpoint
directories. Both headers must carry the checkpoint flag. The VMM validates
the open template against the generation before reflinking it, locks the
new disk before linking and uses that descriptor directly. Ordinary boot
and loose snapshot restore refuse labeled disks as writable drives. A
checkpoint leaves the previous Diff parent and dirty bits intact.

[Network snapshots](../network_snapshot.blood) use bit 8 of the version
word in both headers. The 156-byte tail follows any memory extensions and
holds selectors, device flags, interface ID, both split rings and the MAC.
Ready rings must reside in accessible RAM. The device loop completes each
synchronous TAP operation before handling pause, parks the CPUs and
checks receive readiness again after resume. Rebinding requires an explicit
interface match. The [MMDS service](../mmds.blood) handles V2 requests via
a [bounded IPv4 endpoint](../mmds_tcp.blood) on the guest transmit path.
Ordinary packets bypass the HTTP parser. The supervisor sends metadata on
the private control socket. Only the enable flag survives a snapshot.
The [clone test](../scripts/benchmark-clones.py) exercises independent
networks, live updates and token replacement. The caller must still keep
secrets out of the guest RAM and disk used to create a template.

The [supervisor layer](../supervisor.blood) owns the listener, client,
signal and control descriptors, child PID and saved signal mask for one
server. Blood builds the child settings before fork and the [launch
helper](../api_linux.h) merges the inherited environment in the parent.
The child installs its parent-death signal, checks its parent, restores
the mask, clears close-on-exec on the control descriptor and calls execve.
The VMM [validates the control socket](../control.blood) before enabling pause.
[api.blood](../api.blood) handles HTTP framing, JSON, deadlines, startup
retry, lost acknowledgements and VM state transitions. The VMM reads the reported run-page size,
bounds-checks I/O and closes all vCPUs and the VM before unmapping guest RAM.

[The simulator](../tests/simulated.c) substitutes the device and ioctls only in a
test binary. It decodes the fixture from guest memory and shares a run page with
the production loop. It exercises interrupted calls and failure cleanup, but
cannot verify CPU execution, guest register validity or host isolation.

See the [roadmap](../ROADMAP.md) and [development guide](../CONTRIBUTING.md).

## Multiple vCPUs

[Blood](../smp.blood) assigns consecutive APIC IDs, fills in missing
CPUID core levels and advertises a single package without SMT. The
[MADT](../acpi.blood) lists each CPU. Only CPU 0 enters the Linux boot
protocol. KVM starts secondary processors when Linux sends INIT and SIPI.
The [launcher](../main.blood) nests linear vCPU and run-page owners to
unwind partial setup in reverse order.

For AMD family 17h and later, Blood sets TOPOEXT in `0x80000001`,
the core count and APIC ID width in `0x80000008`, cache sharing counts
in `0x8000001d` (private L1/L2, shared L3), and the APIC, core and node
IDs in `0x8000001e`.
It preserves KVM's address widths and clears host-specific levels in
`0x80000026`. [Linux KVM](https://github.com/torvalds/linux/blob/master/arch/x86/kvm/cpuid.c)
returns a blank processor topology leaf. Blood fills it from the guest
configuration and uses the cache entries supplied by KVM. Compare
[Firecracker's AMD implementation](https://github.com/firecracker-microvm/firecracker/blob/v1.19.0/src/vmm/src/cpu_config/x86_64/cpuid/amd/normalize.rs),
which reads cache topology from the physical CPU. Older AMD families
use different compute unit fields. Single-vCPU CPUID is unchanged.

Run `./scripts/prepare-milestones.sh` to build the fixture. From the
fixture directory on an isolated Intel or AMD KVM host, run
`./scripts/test-smp.sh --record results /path/to/firecracker`.
The [native tests](../benchmarks/intel-topology/README.md) check
all eight counts, worker progress and same-host restore. They select
`intel-no-pmu` on Intel and `host` on AMD.

For an additional Intel-only check, run `./scripts/prepare-amd-fixture.sh`
after preparing the fixture, then `./scripts/test-amd-topology.py` from
the fixture directory on the test host. The [test binary](../tests/amd-fixture.c)
supplies synthetic AMD CPUID data to the production Blood code. It
keeps only the portable profile's pvclock bit in the KVM feature leaf.
The original hybrid CPU occasionally failed in the guest IPI path on
Intel. The fixture checks the APIC topology and avoids promising AMD
hypercalls on Intel. Linux reported one package and 2–8 active CPUs. Each pinned worker checked its
core ID and made progress across pause and resume. This test cannot
validate AMD execution or snapshot restore. Intel KVM rejected the write
to Intel MSR `0x345` when restoring the synthetic model. On
[native AMD KVM](amd-kvm.md), earlier builds passed same-host restore at
every CPU count using the host CPU profile. The rewrite still needs a
native AMD run.

[CPU budget selection](../cpu_budget.blood) runs before the initial
Linux boot. [Host file operations](../files.blood) supply the affinity count and bounded reads of kernel
text files. Blood resolves the cgroup path, folds visible parent quotas
into the count and constructs the kernel arguments. A lower initial
online count leaves all KVM vCPUs and worker threads in place. Linux can
start secondary CPUs later. The VMM never suspends a running CPU behind
the guest kernel's back, which could strand locks or interrupt handlers.

One vCPU runs directly in the device loop. For multiple vCPUs,
[Linux workers](../smp_linux.h) run one blocking KVM ioctl per thread.
Each worker publishes its KVM result and writes its CPU bit to one shared
eventfd. It then waits on its own semaphore for Blood to return the run
page. With one outstanding exit per worker, the eventfd sum is a bitmap
of distinct CPUs. At eight vCPUs this replaces sixteen socket descriptors
with one eventfd. The signalfd for device signals is unchanged.

[Blood](../smp.blood) drains every bit in the current batch before waiting
for another. Even if CPU 0 exits again immediately, the other ready CPUs
keep their place. Only the dispatcher mutates the serial and virtio devices,
apart from the optional mutex-protected vsock task. A directed SIGURG
interrupts a particular CPU and stays blocked outside KVM.

When pausing, [the dispatcher](../linux.blood) kicks every CPU and drains
outstanding exits. The [KVM API](https://docs.kernel.org/virt/kvm/api.html)
requires reentry to finish pending port I/O and MMIO. Each interrupted
worker then waits for a new run token. Once every CPU is parked, Blood
flushes the disk and takes the vsock lock before acknowledging pause.
On shutdown, it wakes parked workers, kicks running CPUs and joins all
threads before releasing the run pages and closing the shared descriptors.

With [clock freezing](guide.md#guest-time-while-paused), [Blood](../pause_clock.blood)
samples the VM clock, TSC values and offsets after the last vCPU parks.
Each snapshot substitutes the saved clock and TSCs in the existing records.
Failed or repeated saves leave the live clock untouched. Just before
resume, Blood restores the VM clock and subtracts the guest ticks elapsed
on CPU 0 from every [vCPU TSC offset](https://docs.kernel.org/virt/kvm/devices/vcpu.html).
A common delta preserves relative offsets and includes KVM frequency scaling.
KVM may synchronize nearby writes to IA32_TSC, so the resume path sets
offsets directly. Any failure aborts before workers receive run tokens.
The [KVM clock test](../scripts/test-pause-clock.py) checks both modes with
one and eight vCPUs, including repeated saves, retries and running clock rate.

Versions 2–5 keep one fixed-size record per CPU, ordered by APIC ID.
The upper 32 bits of the version word carry the count. Only record zero
stores the shared clock, PIT, IRQ chips and devices. The reader checks the
record count against both headers and the file length. Restore creates
all vCPUs before applying state. A paused restore withholds the first run
token until resume. The [worker test](../tests/smp.c) injects a startup
retry, 256 exits per CPU, a pending device signal and shutdown during
the transition back to KVM. A Blood test drains all 255 nonempty CPU masks.

## Guest memory

[Blood owns the memory map](../memory.blood). One linear mapping backs up
to two boot RAM slots and the optional hotplug pool. The first starts at zero and covers up to 3 GiB. Additional
RAM starts at physical address 4 GiB, leaving a gap for virtio MMIO, the
APICs and the Intel TSS. A 16 GiB guest ends at 17 GiB, well within the
39-bit physical address space on the test CPU. The optional [virtio-mem device](../hotplug.blood) uses a separate guest
range starting at 32 GiB. KVM slots 2 and above cover 128 MiB each.
No hotplug pages appear in the boot E820 map.

The device loop owns a fixed bitmap and changes protection on validated
2 MiB blocks. Unplug removes access and discards pages before the reply.
KVM enforces protection for vCPUs. Device copies in the pool use checked
Linux process_vm calls so an unplug race cannot turn a guest address into
an unchecked memcpy. Boot RAM keeps its existing copy path. A supervisor
request wakes the loop without forcing a CPU pause or flushing storage.
Status reads use the same serialized device state while paused.

[Snapshot versions 4 and 5](../hotplug_snapshot.blood) append a 1,128-byte
virtio-mem record after the native or portable CPU records. Bits 16–31 of
the version word hold the number of 128 MiB slots. The RAM length includes
the whole pool, packed immediately after boot RAM. These fields bind every
layer to the same geometry. The device record keeps the base, sizes, target,
generation, transport and interrupt state, ring, block size and a 1,024-byte
plugged bitmap. Restore checks the population count, bounds and active ring
locations. Requested and plugged sizes can legitimately differ.

The paused writer skips unplugged blocks even in dense mode. Restore
replaces absent blocks with inaccessible anonymous mappings before KVM
registration. A private file mapping would otherwise expose old snapshot
bytes after unplug and replug. The boot slots and all pool slots contribute
to a single packed dirty bitmap, including device writes.

The [loader](../linux.blood) identity maps low RAM for early Linux startup.
It describes the high slot through E820. [Virtio](../virtio.blood) accepts
both halves of a queue address in either order, validates the complete
ring when it becomes ready and checks each DMA range against the boot or hotplug region.
[Device services](../device_io.blood) translate to packed offsets before
calling Linux. A buffer cannot cross the gap.

All snapshot versions store the low and high bytes consecutively. The
[reader](../snapshot.blood) checks the saved capacity, file lengths and
paired headers before mapping. The same capacity determines the KVM
slots and validates the saved block ring. The first supervisor
acknowledgement carries the active MiB and CPU counts, including on paused restore.
The original 256 MiB layout is unchanged.

### Free-page reporting

The optional [balloon](../balloon.blood) advertises device ID 5 and
REPORTING at 0xd0004000, IRQ 11. The target stays zero. With statistics
and hinting omitted the reporting queue is index 2. Blood validates a
bounded chain of writable 4 KiB-aligned descriptors before any discard.
It checks plugged blocks, avoids its own rings and coalesces adjacent
ranges with fixed stack storage. The vsock worker shares the device lock
during remapping.

For anonymous boot RAM the host uses `MADV_DONTNEED`. A private restore
mapping could expose the underlying file again after that call. Instead,
the host replaces the reported range with writable anonymous zero pages.
The device marks the packed offsets dirty so even zeroes supersede old
pages in the next Diff. The current Diff format stores those pages in full.

Tag bit 9 adds 116 bytes after the optional memory records and before the
network record. It stores transport selectors, status, IRQ, negotiated
feature state and three rings. Restore validates active rings against
accessible RAM. Process counters start again at zero. Snapshots without
the device keep their previous format.

### Elastic reservation profile

[Elastic reservations](../elastic.blood) configure the existing devices
in one transaction. The guaranteed size equals boot RAM and the maximum
equals the end of the hotplug pool. Preboot admission still occurs when
the VM starts. The supervisor reads the current charge directly from the
device loop, using the same lease that gates manual and automatic resize.
`GET /vm/config` exports the profile once and leaves the individual device
placeholders null so a config reload cannot apply contradictory settings.

Bit 30 of the saved policy delay word identifies elastic guests. This bit
is outside the valid delay range and keeps the private control reply
nonnegative. Earlier policy records retain their encoding. An elastic
restore requires both the balloon record and a destination host pool
before mapping RAM. The pool owner, overhead and lease come from the
destination. A missing pool fails closed.

### Host memory pool

[Blood owns admission](../memory_pool.blood). The linear owner of the
configuration descriptor outlives guest RAM. With the pool disabled no
lock or host scan is needed for admission. Each active VM owns one of
256 distinct 65,536-byte ranges beyond or overlapping the configuration
file. Lock length encodes MiB. No configuration bytes are written.

An exclusive flock serializes scanning and extending leases. During
the scan, `F_OFD_GETLK` with a write probe finds read locks owned by
other open descriptions. The caller adds its own charge separately.
A running VM uses a nonblocking flock to avoid stalling the device loop.
A shrink only unlocks the returned tail and can safely race a scan. The
worst result is a temporary overestimate. Linux drops leases on last
close, so a failed start or crash needs no PID table or recovery sweep.

The VMM reserves pending growth before notifying virtio-mem. Only a
successful unplug releases the corresponding plugged charge. On restore
the target, plugged size and policy minimum are checked before RAM replay.
The pool path, descriptor and leases stay out of snapshot files.

Capacity-blocked autoscalers take shared locks on one additional byte,
visible to peers even if one of several waiters exits. Each also locks
a separate range indexed by its slot, with length equal to the requested
increase in MiB. Only the status command scans these demand ranges.
The shared hint remains compatible with older builds. Failing to acquire
the admission lock alone triggers a retry without signaling new pressure.
A new accepted goal,
cleared demand, policy update, pause or exit clears the hint. A stalled
reporter can leave its hint set until then. Idle peers still need fresh
local samples before acting. See [the operating limits](guide.md#share-a-host-memory-budget).

### Memory autoscaling

The [Blood policy](../autoscale.blood) is opt-in. The device loop owns
the live policy, timestamps and target. The API supervisor sends validated
updates over the existing control socket. Only the device loop raises the
virtio-mem configuration interrupt. Manual PATCH requests are rejected
while autoscaling owns the target. GET still reports actual progress.

The Linux x86-64 [reporter](../guest/memory-reporter.c) reads guest procfs
on a nominal 250 ms interval. With at most 768 MiB usable and the last
reading at 25–69%, it also checks `sysinfo` every 25 ms. If free pages
drop by more than 1% of RAM to at most 30%, it samples procfs early.
The reporter sends one byte with `OUT` on port `0x5b0`. Bits 0–6 hold
100 minus the integer percentage of `MemAvailable` over `MemTotal`. Bit 7
signals that the delta in PSI memory `some total` was at least 1% of the
observation interval. Kernels without PSI still report utilization.
The reporter needs neither the API socket nor a vsock device.

Reports are untrusted hints. The VMM ignores utilization above 100.
It normally ignores samples less than 100 ms apart. An eligible early
elastic growth crossing can bypass the sample filter, still respecting
the decision cooldown. A gap over one second restarts the quiet window.
No guest report means no automatic decision. Pause clears history.
The decision function has a zero-allocation budget. Growth separately
reads host `MemAvailable` and visible cgroup v2 ancestors. Require the
increment plus 128 MiB of host headroom (or the configured pool reserve),
enough remaining cgroup allowance for the increment, and a total within
every finite `memory.max`. Missing
host availability or unified hierarchy information blocks growth. This
check cannot reserve pages or see hidden ancestors.

The policy uses the current plugged total. Growth aims for the larger of
1.5 times that total and the size implied by target utilization. Low usage
must normally persist for a full delay without guest pressure before each shrink. The
requested reduction is limited to one quarter of capacity or 128 MiB,
whichever is larger, and leaves room for target utilization. Round totals
up to 128 MiB steps relative to the policy minimum and cap at the maximum.
The normal decision interval is 500 ms. For elastic guests at up to
768 MiB total, utilization at the target can trigger a grant after 100 ms
to leave room for kernel metadata in boot RAM. A busy pool lock also
allows retry after 100 ms. Capacity denials keep the full interval.
Pressure or renewed demand can reverse a pending shrink. The private
telemetry reply retains the low sample byte, stale marker and denial bit.
Bits 10 and up identify the [reason](guide.md#optional-memory-autoscaling).
No telemetry enters the snapshot.

For an enabled policy, byte 95 of the virtio-mem record is 1 and a
12-byte extension follows the bitmap. The three little-endian words
encode floor and ceiling (two 16-bit MiB values), utilization and growth
and shrink thresholds (three bytes), then delay in seconds. A disabled
policy keeps the original record unchanged. Old readers reject extended
state. Restore validates the extension against RAM geometry and device
sizes, then waits for fresh telemetry. The RAM layer format is unchanged.

## Blood and C responsibilities

The [machine profile](../machine.blood) selects the virtual hardware and
applies the CPU policy to the CPUID entries returned by KVM. The single-vCPU
host profile preserves those entries. The Intel profile checks the vendor
and clears only the four output registers of PMU leaf 0xA. The CPU model
and mask retain their version 1 snapshot meanings. The SMP path also sets the guest
core count, APIC IDs and cache-sharing fields.

[Portable snapshots](portable.md) require a fixed CPUID layout from the
first boot. The `probe-portable` command configures one disposable vCPU
through the regular CPUID and MSR path without entering `KVM_RUN`.
[Blood](../portable.blood) chooses a common profile and clock from the
local capabilities and the other host's report. A saved CPU takes
precedence over negotiation. Conflicting settings fail before execution.
Blood checks the source or destination's
KVM features and supplies a fixed register list. Versions 3 and 5 bind the
profile ID at offset 60 to the version in the state and memory headers.
The first CPU's saved kHz value selects the rate on restore. The KVM
boundary checks every record against the configured model, profile,
rate and MSR order before applying that CPU's state. No vCPU runs until
all records load successfully.

The second portable profile advertises the TSC deadline timer only
after `KVM_CREATE_IRQCHIP` and a successful
[`KVM_CAP_TSC_DEADLINE_TIMER` check](https://docs.kernel.org/virt/kvm/api.html).
The supported CPUID table alone can omit that bit on AMD. The additional
MSR, `IA32_TSC_DEADLINE`, is restored after the TSC. This preserves
the original twelve-register contract for `portable-v1`.

`portable-avx2` adds XSAVE, AVX, AVX2, BMI1 and BMI2 to v2. The
[glibc 2.39 selector](https://github.com/bminor/glibc/blob/release/2.39/master/sysdeps/x86_64/multiarch/ifunc-evex.h)
checks BMI2 as well as AVX2 for the optimized search path. CPUID leaf
0xD exposes only x87, SSE and the 256-byte YMM upper halves at offset
576. KVM tracks OSXSAVE as the guest changes CR4. The
[register code](../cpu_snapshot.blood) checks field bounds and uses
the existing XSAVE and XCR ioctls. Blood validates the XCR0 record,
standard header and unused tail at capture and before restore. All
profiles retain distinct IDs in versions 3 and 5. Never restore an AVX2
record as v2, even if a particular guest has no live YMM registers.

### Linux ABI checks and remaining native code

[tests/uapi.c](../tests/uapi.c) builds against the Linux headers and emits
[uapi.blood](../uapi.blood). The Linux test suite rejects a byte difference.
It also checks C structure sizes and offsets for the snapshot format,
registers, KVM run page, file locks, sockets and signal records. Use
`./scripts/generate-uapi.sh` on x86-64 Linux after reviewing an ABI change.
Never regenerate the snapshot offsets to fix a test without checking old
files. The simulator redirects only the VMM extern declarations in a
temporary copy, leaving the Blood runtime's own libc calls intact.

The [Linux rewrite](../benchmarks/intel-linux/README.md) reduced the host
C implementation from 1,396 to 349 physical lines across five files. The
security milestone adds one binding and 35 native lines, bringing the
total to 384 lines and 15 project bindings. [Blood](../seccomp.blood)
generates the policies from Linux headers. The [review brief](security-review.md)
describes the remaining trust boundaries.

| Native source | Reason for the boundary | Blood caller |
| --- | --- | --- |
| [Seccomp installation](../kvm_linux.c) | The kernel borrows a nested sock_fprog pointer. Copy the two short filters before starting native pthreads or forking a writer. Neither callback may re-enter the Blood runtime. | [Startup](../main.blood), [filter builder](../seccomp.blood) |
| [Signal callbacks and checked copies](../kvm_linux.c) | Async signal handlers must avoid the runtime. Local and remote iovec pointers exist only during process_vm_readv or process_vm_writev, which safely rejects protected hotplug pages. | [Device I/O](../device_io.blood), [run loop](../run.blood) |
| [SMP workers](../smp_linux.h) | Each blocking KVM_RUN needs a dedicated, individually interruptible pthread, with atomic handoff, shutdown and join. Workers never hold a Blood pointer. | [CPU dispatch](../linux.blood), [event handling](../host_events.blood) |
| [TSC offset](../snapshot.h) | The device attribute embeds a pointer to a live u64. The helper keeps its address valid throughout the ioctl. | [Pause clock](../pause_clock.blood) |
| [Process launch](../api_linux.h) | Build argv and envp pointer vectors and restrict the fork child to setup and exec. | [Supervisor](../supervisor.blood) |
| [Frozen writer](../persist.h) | A child of a multithreaded process must avoid allocation, runtime calls and inherited userspace locks. It writes, syncs and publishes the pair or cleans up partial files. | [Persistence](../persistence.blood) |

The signal handlers and pthread table assume one VM per process. Device
dispatch remains serialized. The compatibility tests cover register counts,
Intel PMU masking, AMD topology and portable MSR order. The guest memory
reporter and test guests are separate from the host executable.

The sparse writer can bypass the 64 KiB staging buffer only while the
guest is paused with no DMA worker. For a fresh anonymous mapping the
page-map path includes present and swapped pages. For a file mapping a
missing page may still hold data. A nonzero prefix proves a page has contents. A zero prefix can never justify a hole. The
[comparison](../scripts/benchmark-snapshot.py) checks every RAM byte
against a dense save of that same paused guest, except the generation ID.

## Verify

| Command | What it proves |
| --- | --- |
| `./scripts/test.sh` | Release build, Blood checks, lint, unit tests and CLI behavior. On Linux x86-64 it also runs the Python 3 API checks and a simulator with mock KVM calls. |
| `./scripts/test-kvm.sh` | Requires a real KVM device, probes the API and runs five fresh guests with timeouts. Missing hardware is a failure. |
| `./scripts/test-linux.sh --tcg` | Boot the prepared image under software emulation. The simulator separately checks serial interrupts, input, output and reset. |
| `./scripts/test-linux.sh --kvm` | Boot the same Linux fixture directly through the production VMM on x86-64 Linux with /dev/kvm. |
| [Linux rewrite suite](../benchmarks/intel-linux/README.md#reproduce) | Exercise live hardware, failed slot registration, guest pressure, disk-full recovery, previous snapshot formats and Firecracker comparisons. |

On Apple Silicon with Xcode Command Line Tools, the portable suite runs on
macOS 15 or newer. The native macOS binary rejects VM execution. An emulated
Linux build cannot establish hardware compatibility or performance.
For cross-architecture Docker builds, `test.sh --emulated` skips native
release execution and stubs filter installation in the simulator only.
Native Linux and CI run the actual filter and rejection checks. See
[jailed hardware verification](../benchmarks/intel-security/README.md#reproduce).

### Release

`./scripts/package-release.sh` builds `dist/bloodboxer-linux-x86_64.tar.gz`
and its checksum in an [AlmaLinux 8 container](../Dockerfile.release).
A binary linked on Ubuntu 24.04 does not load on Ubuntu 22.04, so the build
fails if the executable needs a glibc newer than 2.28. The version comes
from `VERSION` in [api_config.blood](../api_config.blood).

`./scripts/test-release.py dist/bloodboxer-linux-x86_64.tar.gz` boots stock
cloud images of eight distributions, each on its own kernel, and runs the
archive inside them. Every image must print the built-in greeting, boot
Linux directly and boot Linux through the API. It needs a KVM host with
nested virtualization and a fixture from `./scripts/test-linux.sh --prepare`.
GitHub's runners skip the hardware checks, so run this before publishing.

### Dirty pages and private restore

[dirty.blood](../dirty.blood) keeps one pending bit per 4 KiB page in
packed RAM order. While all CPUs are stopped, it reads both KVM slots
when present. The Blood dirty-page layer merges the serial dispatcher's device
marks, including virtio-block reads into guest buffers. KVM can clear
bits during collection, so Blood keeps their union until the RAM and
state files both sync and close. A partial kernel log read invalidates
the baseline. A failed file save leaves the pending union intact.

Each `BBXDIFF1` file carries bytes 8–39 of the new state prefix, the
16-byte parent ID and a page bitmap at byte 56 for fixed RAM. Versions 4
and 5 insert a 1,024-byte block reset bitmap before the page bitmap.
Each layer first clears blocks released since its parent, even if they
were plugged again. Then it overlays dirty pages. Failed file saves keep
the pending resets for retry. The lowest page bit describes the first page. Data starts at the next 4 KiB boundary and includes
one page per set bit in ascending order, even for zeroed pages.
The extent scanner has a zero-allocation budget.

Before registering guest RAM, restore maps the base privately and
applies layers oldest first. It privately maps up to 256 runs of at
least 16 pages per layer and copies smaller or excess runs into the
private mapping. This bounds mapping count even on fragmented input.
The final ID must match the supplied CPU state. See the
[byte comparison and KVM tests](../benchmarks/intel-dirty/README.md#correctness).

### Asynchronous publication

[persistence.blood](../persistence.blood) builds a bounded list of
offsets and lengths while the vCPU barrier also excludes device writes.
A full save of fresh anonymous RAM includes present and swapped pages
from Linux pagemap. Untouched pages read back as zeros. If the scan
fails, the range limit is exceeded or the VM was restored from files,
the writer copies all RAM. A delta uses the same dirty extent scanner
and packed bitmap as a synchronous save.

[Blood](../persistence.blood) creates an exclusive generation directory
and holds its lock across `fork`. The [native child](../persist.h) inherits private mappings,
including private delta overlays. It closes inherited KVM, disk, control
and console descriptors. After a multithreaded fork it cannot safely
enter Blood or use arbitrary libc services. Its work is limited to the
prepared writes, syncs and publication. The parent never passes a live
Blood allocation to a concurrent thread.

The child syncs the parent directory, both files and the staging directory,
then renames `pending` to `snapshot` in the same directory and syncs it.
Process death releases the lock. Recovery retries the directory sync
before validating state, RAM size, generation and packed delta length.
A directory without the published pair cannot advance the chain.
The next save settles the prior generation before reading the new
kernel log. A failed writer leaves earlier dirty bits pending, so
retries include writes both before and after the fork.

### Learning the first command's working set

[working_set.blood](../working_set.blood) reads the present bit from
each Linux pagemap entry over the packed mapping of a paused clone.
It discards the frame numbers. The [extent scanner](../dirty.blood)
coalesces present pages into runs. A new snapshot save closes this
training window because the sparse scanner can fault in unrelated RAM.

A `BBXWORK1` file begins with the tag, page count and RAM size as
little-endian 64-bit words, then the final snapshot's 16-byte ID.
The remaining pairs of 32-bit words give the first page and length of
each run in pages. The loader checks order, bounds, total, generation
and size before issuing any hints. These checks do not authenticate
the file. The base and delta formats are unchanged.

Training measures the clone's mappings. On replay, `mincore` answers a
different question about pages already in the host cache. Blood samples
up to 16 evenly spaced pages across the profile and skips prefetch
unless a majority are cold. This heuristic bounds probing cost even
on fragmented images. A failed probe falls back to demand paging.
A scoped Blood task issues `MADV_WILLNEED` against the final private
mapping. It inherits blocked device signals and joins before RAM
can be unmapped. Linux may ignore hints without affecting correctness.

### Resource ownership and snapshot compatibility

The [ownership checks](../tests/check-ownership.sh) remove and duplicate each
cleanup call in disposable source copies. They cover KVM, device, eventfd
and snapshot resources. The compiler must reject every variant. The Linux
simulator checks the order of descriptor closes and unmaps, including
after partial setup.

Use the [lifecycle benchmark](../scripts/benchmark-lifecycle.sh) with a local
Firecracker executable on an isolated Intel KVM host. The optional third
argument adds an earlier Bloodboxer build for regression checks and
two-way disk snapshot tests. See the [fixture instructions](../benchmarks/intel-owners/README.md#reproduce).

### Virtio queue checks

The [portable queue tests](../queue_tests.blood) exercise the production disk,
vsock and network queue handlers with in-memory Blood layers. They check
descriptor bounds, cyclic chains, 16-bit cursor wrap and the maximum disk
chain. Test wrappers enforce zero Blood heap allocations during queue
processing. Setup, Linux calls and the wider VM lifecycle are outside that
measurement. See the [Intel comparison](../benchmarks/intel-queues/README.md)
for the before and after results.
