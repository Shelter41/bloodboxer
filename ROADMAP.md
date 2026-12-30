# Bloodboxer roadmap

The first target is an x86-64 Linux microVM with a virtio-MMIO root disk,
a TAP interface, instance metadata, live memory growth and full snapshots.
Firecracker v1.19.0 is the initial compatibility reference. The two executables
should run independently against the same test fixtures.

## 1. First guest — in progress

- [x] Pin Blood and build an executable that talks to Linux KVM.
- [x] Generate an x86 guest, register RAM, initialize one vCPU and handle OUT and HLT.
- [x] Exercise Linux ABI calls with a simulated device and negative cases.
- [x] Record eight normalized pre-boot API responses on fresh reference processes.
- [x] Run the real-mode and Linux guests on Intel KVM.
- [ ] Repeat on AMD and verify interruption and teardown with resource accounting.
- [x] Compare [process-to-userspace timings](benchmarks/intel-boot.json) for
  Bloodboxer and Firecracker on one host with identical guest inputs.
- [x] Measure warm command latency with a fixed test guest, including serial
  round trips, direct execution, shell commands and host idle CPU use.
- [x] Boot with ACPI and a virtio-MMIO vsock device, then compare one persistent
  guest-initiated command stream against serial on both VMMs.
- [ ] Extend the control-plane comparison to running guests when the API lands.

## 2. Linux boot — in progress

1. The ELF loader, initramfs, boot parameters, memory map, page tables, CPUID,
   interrupt setup, timer and serial paths are implemented. Both the Intel KVM and
   emulated boots reached PID 1, reported RAM and rebooted.
2. Start secondary CPUs, then pause and resume every vCPU under load. Test
   reset, interruption and halt with a consistent view of guest time.
3. Virtio-block boots writable ext4 images and LVM thin snapshots on Intel KVM.
   Online growth, persistence and offline filesystem checks passed. The simulator
   verifies error reporting for failed flushes and out-of-range writes.

## 3. Usable microVM

4. Implement a Unix HTTP control socket and JSON boot configuration. Compare
   valid and invalid lifecycle transitions against the reference.
5. Add virtio-net, TAP and per-instance metadata with session tokens. Test
   traffic, expiry, network isolation and metadata separation across guests.
6. Validate cold boot, console output, command execution, shutdown and cleanup
   through an external process supervisor.

## 4. Persistence and resize

7. Implement virtio-mem and expose live disk capacity refresh through
   `PATCH /drives/rootfs`. The current disk rescan uses `SIGUSR1`. Validate
   memory and disk growth under load.
8. Quiesce vCPUs, pending I/O and devices. Persist versioned CPU, interrupt,
   device and clock state plus full logical RAM. Fail incomplete saves safely.
9. Restore into a fresh, paused process using private file-backed memory.
   Refresh identity before resume. Verify clocks, process continuity, resized
   guests, clone independence and warm starts. Keep each snapshot tied to a
   compatible reader. Direct Firecracker state interchange is an open question.

## 5. Release criteria

10. Review unsafe boundaries, native dependencies and syscall restrictions.
    Test resource limits, crash recovery and tenant isolation independently.
11. Compare cold boot, warm restore, durable pause, CPU time, memory footprint,
    disk and network performance at matching VM densities. Report distributions,
    hardware, compiler, host kernel and exact guest inputs. Measure sparse writes
    and queue batching individually before adopting them.
12. Run upgrade and rollback drills with existing snapshots. Publish supported
    host and guest combinations, known limitations and reproducible results.

The first API comparison covers GET /, GET /machine-config, PATCH /vm,
PUT /actions, PUT /mmds/config, PUT /mmds, PUT /snapshot/create,
PUT /snapshot/load, GET and PATCH /hotplug/memory, and PATCH /drives/{drive_id}.
These are planned targets. No API compatibility is claimed yet.
