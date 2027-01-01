# Networked checkpoints with live elastic memory

At 50 concurrent restores the median first verified reply took **140.9 ms**
with Bloodboxer's paired checkpoint, **165.3 ms** with the previous
Bloodboxer workflow and **165.7 ms** with Firecracker v1.19.0. Firecracker
was slightly faster for a single clone. These are warm-file measurements
on a RAM-backed filesystem.

[Single-vCPU samples and hashes](paired.json) · [Two-vCPU samples](smp.json) ·
[Checkpoint API](../../docs/guide.md#paired-disk-and-ram-checkpoints)

## From a prepared template to a verified reply

The [harness](../../scripts/benchmark-clones.py) ran five rounds at each
concurrency, alternating execution order. Each cell gives the median and
nearest-rank p95 in milliseconds across all clones at that concurrency.
Clones in a round share host load. For one guest the p95 is the slowest
of five observations.

| Concurrent clones | Samples per VMM | Bloodboxer | Previous Bloodboxer | Firecracker |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 5 | 45.11 / 46.69 | 47.93 / 52.28 | 44.18 / 48.36 |
| 10 | 50 | 67.72 / 80.15 | 69.27 / 85.75 | 74.36 / 83.93 |
| 25 | 125 | 77.08 / 96.10 | 92.48 / 114.22 | 89.50 / 111.87 |
| 50 | 250 | 140.90 / 192.32 | 165.31 / 222.79 | 165.74 / 206.46 |

The timer starts after each isolated network and TAP is ready. It includes
private disk creation, launching the API, paused restore, setting fresh V2
metadata, resume, guest token renewal and a UDP command. The guest runs
`/bin/true`, writes its new identity to ext4, syncs the file and parent
directory and returns the identity over UDP. The harness checks the
sender and identity and reads each stopped disk with debugfs. It verifies
that template disk hashes stay unchanged. Shutdown, debugfs and memory
sampling are outside the timer.

Provisioning differs. The previous build ([4a0a876](https://github.com/Shelter41/bloodboxer/commit/4a0a8760a1feac6fd19a82f3a0c3cb67fe281f1a))
uses a separate `clone-disk` process. Firecracker uses a synced host
`cp --reflink=always`. The new VMM creates the private disk inside
`/snapshot/load`. Its load time includes this work. For a command sent
**after network readiness**, Firecracker was faster at 50 guests, with a
15.18 ms median versus 20.22 ms for Bloodboxer. The single template
save per VMM in the raw data has different disk capture boundaries and
cannot rank pause duration.

With two vCPUs, two rounds of four concurrent guests measured median
first replies of 43.81 ms for Bloodboxer, 61.02 ms for the previous build
and 58.54 ms for Firecracker. Treat this as a functional check.

## Memory per clone

Both Bloodboxer builds started at 512 MiB and grew to 768 MiB with a
1,024 MiB ceiling. Each restored its 256 MiB grant and held a pool charge
of 896 MiB including overhead. Firecracker had 768 MiB fixed. All three
ran the same Ubuntu fixture with 416 MiB of nonzero data on guest tmpfs.
The host snapshots guest RAM once per VMM. Clones fault pages in on demand.

While all 50 clones were live, the harness read `smaps` for the mapped
RAM file and `smaps_rollup` across each VMM and its supervisor. Values
are medians per clone in KiB.

| VMM | Shared resident RAM | Private RAM writes | RAM PSS | Total process PSS | Private disk data |
| --- | ---: | ---: | ---: | ---: | ---: |
| Bloodboxer | 25,244 | 1,780 | 2,294 | 2,848 | 164 |
| Previous Bloodboxer | 27,596 | 1,780 | 2,334 | 2,887 | 164 |
| Firecracker | 56,500 | 1,888 | 3,018 | 3,796 | 164 |

Shared pages can appear in many mappings. PSS apportions them. Private
RAM writes use the anonymous count inside the snapshot mapping. The
process measurements exclude unmapped template pages, disk cache and
some kernel allocations. The command touches only a fraction of the
working set. These numbers cannot predict memory under a write-heavy
workload. Disk data is measured after shutdown using filefrag.

## Recovery checks

The [failure test](../../scripts/test-checkpoint.py) kills the disposable
VMM while a third checkpoint is writing memory. A fresh supervisor rejects
the interrupted directory, accepts the first completed generation and
rejects swaps of state, memory or disk between two same-layout generations.
It also rejects an edited disk, reuse of a destination and a pool that can
cover only the boot guarantee. The recovered guest verifies a checksum
over the full working set, removes it and shrinks to 512 MiB. The same
checksum runs in each VMM's untimed warm-up. This tests process death.
Power loss and physical storage errors remain untested.

## Reproduce

Intel Core i7-7700, 64 GB, Linux 7.1.6, KVM, Blood 0.0.25, Linux 6.1.155
guest, 256 MiB ext4 disk, RAM-backed XFS with reflinks. Use an isolated
Linux x86-64 KVM host with root access, Python 3.11+, iproute2, TAP,
util-linux, xfsprogs, e2fsprogs and GNU coreutils.

Run `./scripts/prepare-checkpoint.sh` on the Docker build machine.
Transfer `build/boot-fixture/` to the host. Put the two reference binaries
in that directory as `baseline` and `firecracker` and run there.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/run-on-xfs.sh ./scripts/test-checkpoint.py
./scripts/run-on-xfs.sh ./scripts/benchmark-clones.py --disk reflink --elastic --baseline ./baseline --firecracker ./firecracker --counts 1 10 25 50 --rounds 5 >paired.json
./scripts/run-on-xfs.sh ./scripts/benchmark-clones.py --disk reflink --elastic --baseline ./baseline --firecracker ./firecracker --counts 1 4 --vcpus 2 --rounds 2 >smp.json
```
