# Single-use jailed clones on Intel KVM

With **50 prepared guests**, median time from releasing the clients to
the first verified command was **109.24 ms** for Bloodboxer, 129.23 ms
for the previous version and 141.48 ms for Firecracker. Preparing the
50 guests in advance took 1.26 seconds per guest at the median, with
all preparations starting together. The fast path requires spare capacity.

[Activation samples](isolated.json) · [Cold samples](jailed.json) ·
[Earlier worker experiment](worker.json) ·
[Run a prepared clone](../../docs/guide.md#single-use-prepared-clones)

## Activation through the first command

Each cell gives the median / nearest-rank p95 in milliseconds. One warm-up
clone per binary, then five rounds per concurrency with rotating order.
There are 5, 50, 250 and 500 measured guests per binary respectively.
Guests in a round share host load. Single-guest p95 is the maximum of
five samples.

| Concurrent VMs | Bloodboxer | Previous | Firecracker |
| ---: | ---: | ---: | ---: |
| 1 | 11.82 / 12.70 | 11.83 / 12.34 | 13.94 / 15.73 |
| 10 | 26.09 / 34.73 | 28.40 / 35.85 | 31.63 / 36.36 |
| 50 | 109.24 / 151.84 | 129.23 / 157.68 | 141.48 / 172.03 |
| 100 | 261.24 / 317.73 | 283.14 / 325.84 | 293.91 / 341.33 |

The [benchmark](../../scripts/benchmark-isolated.py) releases all clients
from a common barrier after all VMs are paused. Time includes scheduling
the clients, setting metadata, resume, guest token renewal, entropy
reseed, hostname and machine ID replacement, a fixed fork/exec probe
and a synced private disk write. The guest replies over its isolated TAP.
The harness checks the tenant ID in the reply and reads it back from
ext4 after shutdown. It verifies separate network namespaces, machine
identities, shared disk extents and teardown. It never logs seed bytes.

Bloodboxer combines metadata installation and resume in one request.
The other binaries use PUT followed by PATCH. Both Bloodboxer builds
use the one-shot identity endpoint. Firecracker receives 48 fresh bytes
through ordinary V2 metadata and runs the same guest helper. Its test
does not check one-shot consumption. The guest in all cases rejects the
template token. This compares workflows with different MMDS semantics.

## How much work moves ahead of a request?

Median milliseconds from the preparation barrier through the paused
restore, including launcher, host checks, peer setup and disk provisioning.

| Concurrent VMs | Bloodboxer | Previous | Firecracker |
| ---: | ---: | ---: | ---: |
| 1 | 275.50 | 294.35 | 266.93 |
| 10 | 470.08 | 473.62 | 420.61 |
| 50 | 1,258.01 | 1,268.93 | 1,273.01 |
| 100 | 2,839.95 | 2,820.85 | 2,842.21 |

Each guest has one vCPU, 256 MiB RAM, a 64 MiB writable ext4 disk on
RAM-backed XFS, and a dedicated systemd unit, UID, namespace and TAP.
All three use the new launcher and a read-only template mount. Bloodboxer
uses generation-bound checkpoints. The harness provisions a synchronized
reflink and supplies a disk override to Firecracker. All use lazy RAM.
At 50 guests median Bloodboxer cgroup `memory.current` after preparation
was 1,688 KiB. That counter omits shared pages charged elsewhere and host
setup costs. It cannot predict how many active guests fit.

The [earlier experiment](worker.json) launched a scoped Blood task to
populate queue pages during disk cloning. At 50 guests it measured
166.56 ms median to first command over three rounds. The final build
issues bounded Linux read-ahead hints for live queues before the reflink.
The kernel may overlap reads with the disk operation. Actual I/O overlap
was not measured. The two runs used separately built guest images.

## Repeated commands

Median / p95 milliseconds for ten additional fork/exec probes per guest
over the existing UDP socket, without another disk write. These start
after the first-command barrier. At high density Bloodboxer had lower
medians than Firecracker but higher p95s and slower medians than the
previous build. The 2 ms median target held at one and ten guests only.

| Concurrent VMs | Bloodboxer | Previous | Firecracker |
| ---: | ---: | ---: | ---: |
| 1 | 0.46 / 0.56 | 0.44 / 0.57 | 0.49 / 0.61 |
| 10 | 0.69 / 2.49 | 0.64 / 2.50 | 0.83 / 2.06 |
| 50 | 3.56 / 13.99 | 2.88 / 14.34 | 4.41 / 11.42 |
| 100 | 5.86 / 32.37 | 5.56 / 33.81 | 8.92 / 23.03 |

## Cold launch

A separate [cold benchmark](../../scripts/benchmark-security.py) used two
vCPUs, 256 MiB RAM, an initramfs and warm input files. One warm-up and
11 measured boots per binary with rotating order. Medians in milliseconds
are calculated independently. The total includes client configuration.
The guest obtains a V2 token and sends a UDP marker. No command or clone
initialization is included.

| Interval | Bloodboxer | Previous | Firecracker |
| --- | ---: | ---: | ---: |
| Launcher to API | 150.26 | 195.61 | 152.91 |
| Start to UDP marker | 140.13 | 133.92 | 118.65 |
| Total | 284.56 | 346.67 | 285.37 |

The previous version used its original launcher. The other two used
batched path checks and iproute2 commands. The sub-millisecond difference
in total medians between Bloodboxer and Firecracker is too small to
establish a lead. Firecracker reached the marker faster after InstanceStart.

## Reproduce

Intel Core i7-7700, Linux 7.1.6, Debian 13, systemd 257, Blood 0.0.25,
Clang 19 and Linux 6.1.155 guest. Each unit had 600 MiB host memory, no
swap, a two-CPU quota and 64 tasks. The disk test used a 256 MB/s limit
per direction on a disposable loop device. These results cover a small
synthetic guest on one machine. Real storage and AMD remain unmeasured.

Use the [security fixture prerequisites](../intel-security/README.md#reproduce),
curl, e2fsprogs, xfsprogs and 100 dedicated non-root accounts with
private groups on an isolated test host. Run `./scripts/prepare-security.sh`
in the checkout. Use the [previous revision](https://github.com/Shelter41/bloodboxer/commit/c8461379a8b65a8b8904d1372548d150e45f72b5)
for `baseline` and its launcher `old.sh`, beside the candidate binary in
the fixture. Use [Firecracker v1.19.0](https://github.com/firecracker-microvm/firecracker/releases/tag/v1.19.0)
as `firecracker`. All binaries keep their own filters. The same systemd
policy applies to all, without Firecracker's separate jailer. Run as
root from the protected fixture directory with Bash and tmpfs at /tmp.

```sh
./scripts/test-jail-io.sh --benchmark --users box{1..100} --counts 1 10 50 100 --rounds 5 > isolated.json
./scripts/benchmark-security.py --previous-launcher ./old.sh --user box1 --rounds 11 > jailed.json
```

The first script also races two activations, cancels an unclaimed slot,
rejects invalid metadata and an extra template file, and kills the
supervisor to exercise cleanup. The disposable loop mount must be
visible to systemd. Never run this on a shared worker.
