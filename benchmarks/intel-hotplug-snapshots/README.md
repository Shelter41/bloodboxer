# Snapshots after live memory growth

A Linux guest grew from 256 to 512 MiB, touched 384 MiB and paused for
a full snapshot. A fresh VMM restored the VM, verified a byte on every
touched 4 KiB page and grew it to 768 MiB. Both VMMs kept the same
worker PID, advancing counter and boot memory size. Bloodboxer then saved
a delta and restored the full file plus that delta in a third process,
verifying 640 MiB of live data.

## Full snapshot comparison

Medians of [six runs per VMM](paired.json), alternating order on a
dedicated Intel Core i7-7700, Linux 7.1.6, tmpfs, two vCPUs and a Linux
6.1.155 guest. Both VMMs used dirty tracking and the same kernel,
initramfs and command line. Bloodboxer used Blood 0.0.25, two Blood
threads and the host CPU profile.

| Measurement | Bloodboxer | Firecracker v1.19.0 (patched) |
| --- | ---: | ---: |
| Full save | 161.79 ms | 175.94 ms |
| Allocated RAM file | 420.36 MiB | 512.00 MiB |
| Load paused | 15.31 ms | 9.57 ms |
| Resume to first guest reply | 5.06 ms | 2.64 ms |

Bloodboxer saved about 8% faster and allocated 18% less space. Firecracker
was faster on both restore measurements. This is a small, warm-memory
comparison. It does not measure storage durability or cold page faults.

**Reference build** — The stock release cannot activate its pool on this
39-bit CPU. The [reference build](../intel-hotplug/README.md#comparison)
moves the pool to 384 GiB and uses the GNU target, thin LTO and an empty
seccomp policy. The JSON files include binary and fixture hashes.

Save time covers the synchronous create request while paused. Load time
covers the load request in an already listening process with CPUs stopped.
The test checks the restored pool and boot size before timing resume
through the first serial reply. The data verification runs afterwards.
Allocated size uses filesystem blocks for the RAM file, excluding state.
The logical Bloodboxer file reserves the full pool plus boot RAM and a
4 KiB header. Unplugged blocks occupy holes.

## Further checks

- The six Bloodboxer deltas after growing to 768 MiB took a median
  78.92 ms to save and allocated 262.67 MiB. Firecracker's delta workflow
  differs and was not timed here.
- In [one larger run](large.json), both guests grew from 2 to 8 GiB,
  retained 6 GiB of data across a full restore and grew to 16 GiB.
  Bloodboxer saved in 2.77 s and loaded paused in 55.0 ms. Firecracker
  saved in 3.00 s and loaded paused in 16.7 ms. Bloodboxer verified
  the same 6 GiB again after a 143 MiB delta and another restore.
- The small full and incremental workload also passed with [one](single.json)
  and [eight](eight.json) native vCPUs, and with [portable-v2](portable.json)
  on Intel. The portable check used the same host for both ends.
- The separate failure test uses movable memory. It restores an outstanding
  resize, rejects truncated and inconsistent state, unplugs every block,
  replugs the same range, forces a failed delta publication and verifies
  the retried delta after restore.

## Reproduce

Prepare the fixture and the [reference binary](../intel-hotplug/README.md#reproduce).
Run from the prepared directory on an isolated x86-64 KVM host. The large
case needs at least 16 GiB of guest capacity plus filesystem space. The
reported runs used tmpfs for temporary files.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/test-hotplug-snapshot.py --firecracker ./firecracker-384 --runs 6 >paired.json
./scripts/test-hotplug-snapshot.py --firecracker ./firecracker-384 --large >large.json
./scripts/test-hotplug-snapshot.py --check
./scripts/test-hotplug-snapshot.py --vcpus 1 >single.json
./scripts/test-hotplug-snapshot.py --vcpus 8 >eight.json
BLOODBOXER_CPU=portable-v2 BLOODBOXER_TSC_KHZ=3600000 ./scripts/test-hotplug-snapshot.py >portable.json
```

For a [compatible second host](../../docs/portable.md), the
[test driver](../../scripts/test-hotplug-snapshot.py) also supports
`--save DIRECTORY` and `--restore DIRECTORY [--save-next NEW_DIRECTORY]`.
Use a portable CPU and compatible rate from boot. Transfer the trusted
fixture privately, preserving sparse files. Each restore verifies 16 MiB
and grows the pool by another 128 MiB.
