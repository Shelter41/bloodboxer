# Portable snapshots between Intel and AMD

Bloodboxer can start a trusted Linux guest with a virtual CPU that two
x86-64 KVM hosts can reproduce. The source needs to know about the
destination **before the first boot**. Restore automatically reads
the CPU profile and TSC rate from the snapshot. The
[pause clock policy](guide.md#guest-time-while-paused) is local to each
host. The probe checks TSC scaling, which is separate from the vCPU
offset support required for the default pause behavior.

## Choose a compatible guest

Use the **same Bloodboxer build** on both hosts. On the intended
destination, run the following command and provide its single line of
output to the source as `BLOODBOXER_PEER`.

```sh
./build/bloodboxer probe-portable
```

The probe creates a temporary KVM vCPU, checks the portable CPU model and
registers, then closes it without running guest code. A report such as
`v2:fixed:3600000` means the host supports the deadline timer and has a
fixed 3,600,000 kHz time stamp counter (TSC). A report with `scale`
indicates KVM advertises TSC scaling. Refresh the report after a reboot
or host change. Bloodboxer does not contact the remote host.

For example, with SSH access to the destination, run on the source
from the project root with `DESTINATION` and `REMOTE_BINARY` set to the
SSH destination and absolute path of its Bloodboxer binary.

```sh
peer=$(ssh "$DESTINATION" "$REMOTE_BINARY probe-portable") &&
    BLOODBOXER_PEER="$peer" ./build/bloodboxer --api-sock /tmp/bloodboxer.sock
```

On the destination, start a clean [API supervisor](guide.md#snapshots-and-the-control-api)
without CPU or clock settings.

```sh
./build/bloodboxer --api-sock /tmp/bloodboxer.sock
```

With a peer, a fresh guest uses `portable-v2` when both hosts support
the deadline timer and `portable-v1` otherwise. Without a peer, a fresh
guest retains the native `host` CPU by default. You can also choose
`BLOODBOXER_CPU=portable-v2` or `portable-v1` directly. An explicit
profile constrains restore as well. A conflicting profile fails before
execution. Existing native snapshots cannot be converted because their
guests may already depend on instructions missing on another CPU.

### Opt in to AVX2

Choose `portable-avx2` for applications that benefit from 256-bit vector
instructions. Both hosts must return a report starting with `avx2:`.
Use the peer report from above and start the source with

```sh
BLOODBOXER_CPU=portable-avx2 BLOODBOXER_PEER="$peer" \
    ./build/bloodboxer --api-sock /tmp/bloodboxer.sock
```

The target still restores automatically. Selecting this profile requires
the deadline timer, AVX, AVX2, BMI1, BMI2 and the standard YMM register
layout. KVM must support XSAVE and XCRs within the existing 4 KiB
snapshot slot. A host that needs a larger buffer is ineligible. A peer
report alone continues to select v2 or v1 for new guests. No existing
snapshot gains or loses CPU features on restore.

## Transfer a paused VM

Pause the source and create a full snapshot. Transfer the matching state
and memory files privately, preserving sparse holes where possible.
For a writable root disk, quiesce applications before pausing and copy
the exact disk while still paused. The disk is external to the snapshot.
Transfer it with the pair and give each clone a separate writable copy.
On the destination, supply the new disk path via `drive_overrides` on
`PUT /snapshot/load`. Load with `resume_vm=false`, then resume.
For a direct restore without the API, use a dedicated stdin pipe with
`./build/bloodboxer restore STATE MEMORY [ROOTFS]`.
The VMM does not transport files, authenticate snapshots or fence the
original VM. Avoid running two clones with the same external identity.

### Clock compatibility

If one host has a fixed TSC, its rate determines the guest clock. Two
scalable hosts choose the lower native rate. Two different fixed rates
are incompatible. Without a peer, a new portable VM uses its local KVM
rate. An explicit `BLOODBOXER_TSC_KHZ` must match any fixed rate in
the pair and the saved rate on restore.

Scaling support does not guarantee every possible rate. KVM must accept
the exact rate on each vCPU before execution. A stale report can leave
an existing snapshot incompatible even with a rebooted source machine.

### Boundaries

- The [Blood CPU policy](../portable.blood) presents a fixed Intel-compatible
  identity on both vendors with one thread per core, 39 physical address
  bits and x87/SSE through SSE4.2. All profiles omit AVX-512, hardware
  performance counters and nested virtualization. Only `portable-avx2`
  exposes AVX and XSAVE. It does not expose every x86-64-v3 feature.
- Portable profiles use format 3 for fixed RAM and format 5 for
  [memory hotplug](guide.md#resize-guest-memory-live), with distinct CPU profile
  IDs. They share a fixed cache layout, KVM clock and twelve MSRs. The
  original v1 and v2 profiles use legacy floating-point state. AVX2
  saves XCR0 and standard XSAVE state including the upper halves of
  YMM registers. Both v2 and AVX2 require the
  [KVM deadline timer capability](https://docs.kernel.org/virt/kvm/api.html)
  and save `IA32_TSC_DEADLINE`. The [KVM record](../cpu_snapshot.blood) still
  depends on the Linux x86-64 KVM ABI. Loading with the wrong profile
  fails before the guest runs.
- The destination must support the requested features, clock and register
  state. The profile does not make arbitrary x86 machines interchangeable.
  It is independent of Firecracker's snapshot format.
- Validation covers full, paused serial guests. Cross-host incremental
  chains, live application workloads and other CPU generations remain
  unverified. [Network rebinding](guide.md#networked-clones) has only been
  tested on a single Intel host. Vsock sessions are unsupported.

## Hardware validation

Each test used identical Bloodboxer binaries on both hosts, built with
Blood 0.0.25. The hosts were an Intel Core i7-7700 with Linux 7.1.6
and an AMD Ryzen 7 3700X with Linux 6.8.0-149-generic. Both used the
same Linux 6.1.155 guest, 256 MiB of RAM and a serial console.
In the initial tests Intel rejected a forced 2.4 GHz rate and both
directions used its native 3,599,998 kHz rate.

We repeated the six writable disk transfers after rebooting the Intel
machine. The reports were `v2:fixed:3600000` on Intel and
`v2:scale:3599999` on AMD. Both sources chose `portable-v2` and
3,600,000 kHz automatically. Both destinations restored without any
CPU or clock settings. These native rates were very close. The test
does not establish the range of TSC scaling on other machines.

| CPU profile and root | Source → destination | 1 vCPU | 2 vCPUs | 8 vCPUs |
| --- | --- | --- | --- | --- |
| AVX2, writable ext4 | Intel → AMD | Pass | Pass | Pass |
| AVX2, writable ext4 | AMD → Intel | Pass | Pass | Pass |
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

The [AVX2 build](../benchmarks/intel-avx2/README.md) reported
`avx2:fixed:3600000` and `avx2:scale:3599999`. Each of the six AVX2
transfers used the fixed rate and restored without CPU or clock
overrides. The test found distinct YMM15 values in all saved vCPU
records and verified them in the running guests. Both machines
rejected test copies with extra XSAVE components, nonzero XCOMP_BV,
a nonzero unused tail or an invalid XCR0.

Both hosts rejected a native-profile launch of the portable state.
The Intel host also rejected a conflicting clock override and altered
version, MSR count, model or profile fields.

On Intel, we also checked compatibility at one and two vCPUs. Native
snapshots restored in both directions between `ec1fb7b` and the
[first portable build](../benchmarks/intel-portable/README.md).
Snapshots created with `portable-v1` restored in both directions between
that build and the [deadline timer build](../benchmarks/intel-deadline/README.md).
The AVX2 build and `79dad82` also read each other's v1 and v2 portable
snapshots with one and two vCPUs. The older build cannot load the new
AVX2 profile. The benchmark reports include build hashes and same-host
timings against Firecracker.

## Reproduce the transfer

Build once with `./scripts/prepare-portable-disk.sh` and use identical
copies of `build/boot-fixture` on both hosts. The disk test requires
Python 3.11 or newer and `debugfs` from e2fsprogs on both test hosts.
Run `./bloodboxer probe-portable` from each fixture directory and
exchange the results. On each host set `PEER` to the **other** host's
report. On the first host run

```sh
./scripts/test-portable.py save outgoing --disk --vcpus 2 --peer "$PEER"
```

Copy the complete `outgoing` directory to the other fixture. There run

```sh
./scripts/test-portable.py restore outgoing
./scripts/test-portable.py save returning --disk --vcpus 2 --peer "$PEER"
```

Copy `returning` back to the first fixture and run
`./scripts/test-portable.py restore returning`. Use fresh directories for
each run. For AVX2 add `--profile portable-avx2` on both saves. The
test pins a worker to each vCPU, executes a 256-bit integer add and
checks the two halves of YMM15 in every saved CPU record. Each worker
checks its register again after the original resume and after restore.
To test v1 with an initramfs, replace `--disk` with
`--profile portable-v1` on both saves. The test checks the executable
hash and uses only synthetic guest data. Treat the snapshot files as
private even for tests.
