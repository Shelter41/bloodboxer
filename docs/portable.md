# Portable snapshots between Intel and AMD

For new portable guests, start with `portable-v2`. This experimental
x86-64 CPU profile lets a trusted Linux guest resume on another compatible
KVM host. It adds a deadline timer to avoid calibrating the local APIC
timer at boot. Use `portable-v1` for snapshots created with that profile
or if either host lacks the timer capability.

The default CPU profile is still `host`. Existing native
snapshots cannot be converted because the guest may already be using
CPU features absent on the destination.

## Use the profile

Use the **same Bloodboxer build** on both hosts. Set the profile on the
source before the first boot and on the destination before loading the
snapshot. For the [control API](guide.md#snapshots-and-the-control-api),
start each supervisor with the following environment.

```sh
BLOODBOXER_CPU=portable-v2 ./build/bloodboxer --api-sock /tmp/bloodboxer.sock
```

Pause the source and create a full snapshot. Transfer the matching state
and memory files privately, preserving sparse holes where possible.
For a writable root disk, quiesce applications before pausing and copy
the exact disk while still paused. The disk is external to the snapshot.
Transfer it with the pair and give each clone a separate writable copy.
On the destination, supply the new disk path via `drive_overrides` on
`PUT /snapshot/load`. Load with `resume_vm=false`, then resume.
For a direct restore without the API, use a dedicated stdin pipe with
`BLOODBOXER_CPU=portable-v2 ./build/bloodboxer restore STATE MEMORY [ROOTFS]`.
The VMM does not transport files, authenticate snapshots or fence the
original VM. Avoid running two clones with the same external identity.

### Clock compatibility

The time stamp counter (TSC) rate is part of the guest state. Fresh
guests default to the source's KVM rate. Restore reads the saved rate,
asks KVM to scale if needed and checks the value reported back. If a
target cannot scale, choose its native rate **before starting the source**
with `BLOODBOXER_TSC_KHZ`. Use the rate reported by the fixture below on
that target. A conflicting override at restore is rejected. Two hosts
with different fixed rates and no scaling cannot use this profile together.

### Boundaries

- The [Blood CPU policy](../portable.blood) presents a fixed Intel-compatible
  identity on both vendors with one thread per core, 39 physical address
  bits and x87/SSE through SSE4.2. It omits AVX, XSAVE, hardware performance
  counters and nested virtualization. Software needing those features may
  fail or need a different build.
- Both profiles use snapshot format 3, with separate CPU profile IDs.
  They share a fixed cache layout, KVM clock, twelve MSRs and legacy
  floating-point state. Profile v2 also requires the
  [KVM deadline timer capability](https://docs.kernel.org/virt/kvm/api.html)
  and saves `IA32_TSC_DEADLINE`. The [KVM record](../snapshot.h) still
  depends on the Linux x86-64 KVM ABI. Loading with the wrong profile
  fails before the guest runs.
- The destination must support the requested features, clock and register
  state. The profile does not make arbitrary x86 machines interchangeable.
  It is independent of Firecracker's snapshot format.
- Validation covers full, paused serial guests. Cross-host incremental
  chains, live application workloads and other CPU generations remain
  unverified. Live TAP and vsock sessions are unsupported.

## Hardware validation

Each test used identical Bloodboxer binaries on both hosts, built with
Blood 0.0.25. The hosts were an Intel Core i7-7700 with Linux 7.1.6
and an AMD Ryzen 7 3700X with Linux 6.8.0-149-generic. Both used the
same Linux 6.1.155 guest, 256 MiB of
RAM and a serial console. The Intel host rejected a forced 2.4 GHz
rate. Both directions used the Intel host's 3,599,998 kHz rate.

| CPU profile and root | Source → destination | 1 vCPU | 2 vCPUs | 8 vCPUs |
| --- | --- | --- | --- | --- |
| v2, writable ext4 | Intel → AMD | Pass | Pass | Pass |
| v2, writable ext4 | AMD → Intel | Pass | Pass | Pass |
| v1, initramfs | Intel → AMD | Pass | Pass | Pass |
| v1, initramfs | AMD → Intel | Pass | Pass | Pass |

Each direction used a fresh source VM. The [test](../scripts/test-portable.py)
wrote a 64 MiB pattern, incremented a guest counter, paused and saved.
The source resumed and advanced its counter before shutting down.
A fresh destination process restored the earlier counter and verified
every byte of the pattern. It ran on each vCPU, checked core IDs for SMP,
checked monotonic time and compared guest and host elapsed time over
250 ms with a 10% tolerance. Finally it executed `/bin/true` in the guest.

For the disk checks the guest wrote and synced a counter on a 32 MiB
virtio-block root filesystem. The frozen disk contained `1`. The source
continued to `3` after the snapshot, while the restored guest advanced
its own copy to `2`. The test read all three values with `debugfs`
outside the guest and checked that the frozen disk's SHA-256 stayed
unchanged. This hash is a test fixture check. The VMM checks disk
capacity only.

Both hosts rejected a native-profile launch of the portable state.
The Intel host also rejected a conflicting clock override and altered
version, MSR count, model or profile fields.

On Intel, we also checked compatibility at one and two vCPUs. Native
snapshots restored in both directions between `ec1fb7b` and the
[first portable build](../benchmarks/intel-portable/README.md).
Snapshots created with `portable-v1` restored in both directions between
that build and the [deadline timer build](../benchmarks/intel-deadline/README.md).
Both reports include build hashes and same-host timings against Firecracker.

## Reproduce the transfer

Build once with `./scripts/prepare-portable-disk.sh` and use identical
copies of `build/boot-fixture` on both hosts. The disk test requires
Python 3.11 or newer and `debugfs` from e2fsprogs on both test hosts.
From the fixture directory on the host without scaling, save a guest
and note the printed TSC rate.

```sh
./scripts/test-portable.py save outgoing --disk --vcpus 2
```

Copy the complete `outgoing` directory to the other fixture. On that
host, set `TARGET_KHZ` to the printed rate and run

```sh
./scripts/test-portable.py restore outgoing
./scripts/test-portable.py save returning --disk --vcpus 2 --tsc-khz "$TARGET_KHZ"
```

Copy `returning` back to the first fixture and run
`./scripts/test-portable.py restore returning`. Use fresh directories for
each run. To test v1 with an initramfs, replace `--disk` with
`--profile portable-v1` on both saves. The test checks the executable
hash and uses only synthetic guest data. Treat the snapshot files as
private even for tests.
