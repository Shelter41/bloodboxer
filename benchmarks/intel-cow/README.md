# Copy-on-write Ubuntu disks

A single Bloodboxer clone took **3.91 ms** to provision with a reflink,
compared with **90.13 ms** for a regular copy. The first successful command
reply arrived in **49.74 ms** with the reflink and **115.52 ms** with the
copy. Both runs used warm files on a RAM-backed XFS volume. These are
development measurements on one machine.

![Ubuntu disk creation, networked restore and first command including a synced write](../../.github/assets/intel-cow.png)

## From disk creation to first reply

Each group ran six times. Both VMMs used reflinks for this comparison.
Times are milliseconds per clone. The p95 is the nearest rank, which is
the maximum for groups of one. Clones in the same round share host load.

| Concurrent guests | Samples per VMM | Bloodboxer median | Firecracker median | Bloodboxer p95 | Firecracker p95 |
| ---: | ---: | ---: | ---: | ---: | ---: |
| 1 | 6 | 49.74 | 58.28 | 51.43 | 59.30 |
| 10 | 60 | 77.23 | 92.30 | 86.30 | 103.95 |
| 25 | 150 | 109.82 | 122.77 | 126.00 | 140.14 |
| 50 | 300 | 197.29 | 232.23 | 223.60 | 262.15 |

A separate control ran the same workload with ordinary sparse-aware copies.
Disk time includes launching the provisioning command, creating the file
and syncing the file and parent directory. The first reply also includes
VM startup, paused restore, identity refresh, the network exchange, a
guest `/bin/true` and an ext4 file and directory sync.

| Guests | VM and disk provisioning | Disk median | First reply median |
| ---: | --- | ---: | ---: |
| 1 | Bloodboxer, regular copy | 90.13 | 115.52 |
| 1 | Bloodboxer, reflink | 3.91 | 49.74 |
| 1 | Firecracker, regular copy | 115.17 | 159.51 |
| 1 | Firecracker, reflink | 4.68 | 58.28 |
| 10 | Bloodboxer, regular copy | 324.29 | 354.66 |
| 10 | Bloodboxer, reflink | 8.02 | 77.23 |
| 10 | Firecracker, regular copy | 320.80 | 355.11 |
| 10 | Firecracker, reflink | 9.88 | 92.30 |

The host filesystem provides sharing to both VMMs. Bloodboxer uses its
built-in `clone-disk` command. Firecracker uses GNU `cp --reflink=always`
and a host sync. Both regular-copy controls use `cp --reflink=never` and
the same host sync. Differences include provisioning overhead. For example,
at 25 guests the Firecracker setup provisioned disks slightly faster
(16.88 vs 17.07 ms). Reflinks also defer work to writes. With ten guests
the command and synced write took 28.66 ms on Bloodboxer with a reflink
versus 11.00 ms with a regular copy.

## What was shared

Each guest disk had 256 MiB logical capacity. Before boot, a probe clone
per VMM had **77,340 KiB shared and zero private file extents**. After
shutdown every measured reflink clone had 77,280 KiB shared and **84 KiB
private**. Fifty such disks added about 4.1 MiB of private file data.
The regular-copy probes had 133,464 KiB private each. Ordinary copies and
reflinks can retain different sparse and unwritten regions. Measurements
use `filefrag` on XFS in 4 KiB units and exclude host filesystem metadata,
memory snapshots and VM RAM. Larger writes can consume the whole disk.

The guest persisted a fresh ID obtained via [V2 metadata](../../docs/guide.md#networked-clones).
After timing, the guest remounted ext4 read-only to checkpoint the journal.
The harness used `debugfs` to check the ID in every stopped clone and
verified that each template's SHA-256 stayed unchanged. The Bloodboxer
paused capture test also replaced the source pathname temporarily to
confirm that the VMM cloned its open descriptor.

## Reproduce

The machine was an Intel Core i7-7700 with Linux 7.1.6 and KVM.
Each VM ran Linux 6.1.155 with 1 vCPU, 256 MiB RAM, an Ubuntu 24.04 ext4
root and the [test init](../../tests/clone-init.c) in disk mode.
Bloodboxer was built with Blood 0.0.25. The reference was unmodified
Firecracker v1.19.0. Each VMM created a separate template, ran an untimed
restore and alternated order by round. Network namespace and TAP setup
preceded the timer. See the [network methodology](../intel-clones/README.md)
and [benchmark code](../../scripts/benchmark-clones.py). Here the
`startup_ms` and `network_ms` clocks begin before disk provisioning.
The `save_ms` field measures a single state and memory save during setup,
excluding disk capture. [Reflink samples](reflink.json) and
[regular-copy samples](copy.json) include hashes for both binaries and
guest inputs. Rebuilding the Ubuntu archive can change its metadata.

Run `./scripts/prepare-disk.sh` from the source directory with Docker.
Use the resulting `build/boot-fixture` on a dedicated Linux x86-64 KVM
host with root access, Python 3.11+, XFS support, xfsprogs, e2fsprogs,
util-linux, GNU coreutils, iproute2, /dev/net/tun and ample free tmpfs.
The wrapper formats a new sparse file in tmpfs and mounts it in a private
namespace. From the fixture directory, set FIRECRACKER to the reference
binary and run the following commands.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=intel-no-pmu
./scripts/run-on-xfs.sh ./scripts/test-cow.py ./bloodboxer --require-reflink
./scripts/run-on-xfs.sh ./scripts/benchmark-clones.py --disk reflink --firecracker "$FIRECRACKER" --counts 1 10 25 50 --rounds 6 > reflink.json
./scripts/run-on-xfs.sh ./scripts/benchmark-clones.py --disk copy --firecracker "$FIRECRACKER" --counts 1 10 --rounds 6 > copy.json
```

These tests do not measure cold storage, power-loss recovery or a full
production agent. No persistent host device was used.
