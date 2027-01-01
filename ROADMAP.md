# Bloodboxer roadmap

The first target is an x86-64 Linux microVM with a virtio-MMIO root disk,
a TAP interface, instance metadata, live memory resize and full snapshots.
Firecracker v1.19.0 is the initial compatibility reference. The two executables
should run independently against the same test fixtures.

## Product priorities after the Linux rewrite

1. **Validate isolation and cloning.** [Seccomp and the optional jail](SECURITY.md)
   have [Intel KVM coverage](benchmarks/intel-security/README.md). Complete
   the [independent review](docs/security-review.md), repeat on AMD, and
   extend upgrade, rollback and power-loss tests before production use.
   [Single-use jailed clones](benchmarks/intel-isolated/README.md) now
   cover up to 100 concurrent activations on Intel. The [activation and snapshot
   tests](benchmarks/intel-latency/README.md) compare combined claims,
   the first tracked Firecracker Diff and bounded finalization. Measure sustained
   replacement demand, real NVMe and the cost of idle prepared guests.
2. **Improve CPU scheduling and persistent commands.** The opt-in
   [CPU controller](docs/guide.md#adaptive-host-cpu-budget) and
   [command channel](docs/guide.md#persistent-command-channel) have
   [Intel measurements](benchmarks/intel-cpu/README.md). Reduce p95 under
   contention without slowing the workers. Aim for a median below 2 ms
   for 50 simultaneous commands. Measure idle CPU and reconnect on a fresh
   guest stream after restore before enabling either feature by default.
3. **Reclaim idle capacity.** [Automatic hibernation](docs/guide.md#automatic-hibernation)
   released the guest process and pool charge on [Intel KVM](benchmarks/intel-hibernate/README.md).
   Next, coordinate reclamation across VMs under host memory pressure.
   Test simultaneous wakes, storage capacity and tail latency on physical
   disks. Jailed recovery and vsock reconnect remain open.
4. Extend cross-host migration,
   storage, networking and [Firecracker API compatibility](docs/api-compatibility.md)
   against shared workloads.

## Blood implementation priorities

1. [x] Replace heap scratch in the block, vsock and network queues with
   bounded buffers. Check allocations in [queue tests](queue_tests.blood).
2. [x] Separate guest memory and device I/O with [Blood services](device_io.blood).
   Run the same queue code with Linux and in-memory layers.
3. [x] Write sparse full snapshots. [Scanner tests](snapshot_tests.blood)
   cover empty through fully populated batches. [KVM measurements](benchmarks/intel-sparse/README.md)
   check logical bytes, file length, allocated storage, save time and restore.
4. [x] Give the KVM device, VM, vCPU and both mappings [linear owners](ownership.blood).
   Check missing and duplicate cleanup at compile time and unwind partially
   initialized VMs in the Linux simulator.
5. [x] Decode [version 1 device state](device_state.blood) into typed UART,
   controller and block records. Check the legacy layout, truncation, invalid
   flags and [restores across builds](benchmarks/intel-owners/README.md).
6. [x] Schedule pause, vsock, TAP and disk wakes in the [Blood event loop](events.blood).
   The Linux shim delivers signals. Compare
   [wakeups and command timings](benchmarks/intel-events/README.md) against Firecracker.
7. [x] Run the [serial receiver](serial.blood) on the vCPU thread. Check
   backpressure, shared IRQ4, pause and resume, then compare
   [latency on both VMMs](benchmarks/intel-serial/README.md).
8. [x] Move version 1 header validation, snapshot file ownership and the
   restore sequence into Blood. Preserve the on-disk CPU layout.
9. [x] Put client deadlines, acknowledgement handling and failed launch
   recovery in [the Blood supervisor](api.blood).
10. [x] Extend linear cleanup checks to disk, TAP, vsock and serial descriptors.
11. [x] Compare the [Blood polling task](notify.blood) with the signal
    path and an IRQ-only change. Record [three modes and Firecracker](benchmarks/intel-notify/README.md)
    under continuous and spaced command traffic.
12. [x] Compare [minimal and compatible machines](benchmarks/intel-machine/README.md)
    with the same disk, command agent and Firecracker reference.
13. [x] [Audit the C boundary](docs/development.md#blood-and-c-responsibilities)
    and move CPUID feature selection into [Blood](machine.blood).
14. [x] Put [boot memory sizing and translation](memory.blood) in Blood.
    Compare [256 MiB through 16 GiB](benchmarks/intel-memory/README.md)
    with Firecracker and check version 1 restores.
15. [x] Separate the configured vCPU maximum from the [Linux online
    set](docs/guide.md#cpu-budgets-and-bursts). Compare [CPU quotas and
    command latency](benchmarks/intel-density/README.md) at up to ten VMs.
16. [x] Move [Linux and KVM operations](docs/development.md#linux-abi-checks-and-remaining-native-code)
    into Blood in [nine measured stages](benchmarks/intel-linux/README.md).
    Keep callbacks, thread handoff, nested pointer lifetimes and post-fork
    work at a narrow native boundary. Revalidate on native AMD separately.

## 1. First guest — in progress

- [x] Pin Blood and build an executable that talks to Linux KVM.
- [x] Generate an x86 guest, register RAM, initialize one vCPU and handle OUT and HLT.
- [x] Exercise Linux ABI calls with a simulated device and negative cases.
- [x] Record 62 normalized pre-boot API responses on fresh reference processes.
- [x] Run the real-mode and Linux guests on Intel KVM.
- [x] Run the real-mode and Linux guests on [AMD KVM](docs/amd-kvm.md).
- [ ] Verify interruption and teardown with resource accounting.
- [x] Compare [process-to-userspace timings](benchmarks/intel-boot.json) for
  Bloodboxer and Firecracker on one host with identical guest inputs.
- [x] Measure warm command latency with a fixed test guest, including serial
  round trips, direct execution, shell commands and host idle CPU use.
- [x] Boot with ACPI and a virtio-MMIO vsock device, then compare one persistent
  guest-initiated command stream against serial on both VMMs.
- [x] Compare [running guest API behavior](benchmarks/intel-live-api/README.md) on both VMMs.

## 2. Linux boot — in progress

1. The ELF loader, initramfs, boot parameters, memory map, page tables, CPUID,
   interrupt setup, timer and serial paths are implemented. Both the Intel KVM and
   emulated boots reached PID 1, reported RAM and rebooted.
   Configurable boot RAM now spans 256–16384 MiB. Linux, virtio and
   snapshot restore share the same address layout.
2. [Intel SMP](benchmarks/intel-smp/README.md) boots 1–8 vCPUs, pauses
   and restores pinned workers under load and reboots. The dispatcher
   now [batches exits](benchmarks/intel-scheduling/README.md). [Guest clock traces](benchmarks/intel-resume/README.md)
   linked slow replies to paused time charged to a runnable thread.
   Clock freezing passed repeated pause and restore tests on Intel and is
   now the default. The elapsed-time mode remains available.
   Check cross-vCPU skew and timer delivery under interruption, halt and
   scaled-clock restores on AMD before widening support.
   [AMD Zen topology](docs/development.md#multiple-vcpus) is implemented in
   Blood. [Native AMD validation](docs/amd-kvm.md) passed for 1–8 vCPUs on
   both VMMs, including same-host restore. [Portable full snapshots](docs/portable.md)
   resumed in both directions between Intel and AMD at 1, 2 and 8 vCPUs,
   including writable ext4 roots with `portable-v2` and `portable-avx2`. The
   [deadline timer](benchmarks/intel-deadline/README.md) reduced multicore
   startup time. Restore selects the saved CPU automatically. New guests
   can negotiate a profile and clock with a destination report. Live YMM
   state survived both directions. Repeat the [AVX2 comparison](benchmarks/intel-avx2/README.md)
   on more CPU generations before changing the native default for standalone boots.
3. Virtio-block boots writable ext4 images and LVM thin snapshots on Intel KVM.
   Online growth, persistence and offline filesystem checks passed. The simulator
   verifies error reporting for failed flushes and out-of-range writes.

## 3. Usable microVM

4. The native Unix HTTP supervisor accepts a JSON boot configuration and
   drives start, pause, resume, snapshot and restore. Expand the
   [operation inventory](docs/api-compatibility.md) tests to cover SDK clients,
   repeated transitions, SendCtrlAltDel and metrics flushing. Track
   [restore latency](benchmarks/intel-api/README.md) after the socket opens.
5. [Networked restore](benchmarks/intel-clones/README.md) passed with up to
   25 concurrent guests in separate network namespaces, a fixed MAC, TAP
   overrides and fresh V2 guest metadata. Token expiry has a Blood unit test.
   Test concurrent metadata clients, packet loss and cross-host networking.
6. Failed launches, retry, termination while paused and a TAP boot passed.
   Extend the supervisor tests to cover disconnects and high load.

## 4. Persistence and resize

7. Same-file disk growth via `PATCH /drives/{drive_id}` passed on running
   and paused guests. [Live virtio-mem growth](benchmarks/intel-hotplug/README.md)
   through `/hotplug/memory` passed from 2 to 16 GiB on Intel KVM.
   [Best-effort shrink](benchmarks/intel-memory-resize/README.md) passed
   back to the boot floor, including recovery after memory pressure.
   [Free-page reporting](benchmarks/intel-reclaim/README.md) lets a guest
   return unused pages without lowering its memory ceiling.
   [Optional autoscaling](docs/guide.md#optional-memory-autoscaling) uses
   guest memory and pressure reports. Native and portable profiles retain
   the policy across snapshots.
   [Host memory pools](docs/guide.md#share-a-host-memory-budget) coordinate
   launch, restore, manual growth and autoscaling on one host. The
   [contention test](benchmarks/intel-pool/README.md) checks handoff
   between competing VMs and cleanup after a crash.
   [Elastic reservations](docs/guide.md#elastic-sandbox-reservations) bind
   a guaranteed boot size and ceiling to the pool. The [density benchmark](benchmarks/intel-reservation/README.md)
   exercises concurrent gzip jobs in 10, 25 and 50 live guests.
   [Earlier automatic growth](benchmarks/intel-bursts/README.md) kept
   3 GiB live in one job starting at 512 MiB. All 50 synchronized
   requesters received grants from a pool with room for 14 at once.
   The pool exposes waiting demand and the API reports resize reasons.
   Fast allocations can still outrun admission and guest hotplug.
   [Full and incremental saves](benchmarks/intel-hotplug-snapshots/README.md)
   preserve the queue, block map, target and plugged RAM. Further growth
   passed on Intel with native and portable-v2 profiles. Cross-vendor
   validation with a pool is still open.
8. Full and [incremental snapshots](benchmarks/intel-dirty/README.md) for
   1–8 vCPU serial guests save CPU, interrupt, device and clock state.
   Dirty tracking covers guest and device writes. Private restore accepts
   a full base and up to 64 ordered deltas. [Working set profiles](benchmarks/intel-prefetch/README.md)
   can guide selective prefetch on repeated restores. Test their impact
   on physical storage, mixed cache states and concurrent clones.
   [Asynchronous persistence](benchmarks/intel-persist/README.md)
   passed writer and supervisor kill tests on RAM-backed filesystems.
   Test power loss and writeback errors on persistent media, then measure
   peak memory during heavy writes. TAP supports synchronous Full saves. Vsock remains open.
9. Private file-backed restore passed [clock, counter and independent disk
   tests](benchmarks/intel-milestones/README.md) on one Intel host.
   [Copy-on-write Ubuntu disks](benchmarks/intel-cow/README.md) passed
   with 50 networked clones, per-guest V2 metadata and verified writes on
   RAM-backed XFS. [Paired elastic checkpoints](benchmarks/intel-checkpoint/README.md)
   passed first-command and sharing measurements with up to 50 networked
   clones, rejection of mixed generations, recovery after VMM death and
   guest shrink after restore. Test physical storage, power loss and full
   guest identity refresh. Direct Firecracker state interchange remains
   an open question.

## 5. Release criteria

10. Review unsafe boundaries, native dependencies and syscall restrictions.
    Test resource limits, crash recovery and tenant isolation independently.
11. Compare cold boot, warm restore, durable pause, CPU time, memory footprint,
    disk and network performance at matching VM densities. Report distributions,
    hardware, compiler, host kernel and exact guest inputs. Repeat sparse write
    tests on persistent storage and measure queue batching separately.
12. Run upgrade and rollback drills with existing snapshots. Publish supported
    host and guest combinations, known limitations and reproducible results.

The [pre-boot comparison](tests/preboot.json) covers 62 responses including
error cases. The [compatibility matrix](docs/api-compatibility.md) tracks all
45 Firecracker v1.19.0 operations. Guest metadata covers the V2 bootstrap
flow. Additional device families still require VMM support.
