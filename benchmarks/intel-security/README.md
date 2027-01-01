# Seccomp, jailed boot and elastic restore

Bloodboxer reached the network marker in **352.4 ms** median from a
fresh jail launch. Firecracker v1.19.0 took **329.9 ms**. In the separate
50-clone test with networks already prepared, a verified guest command
took **147.8 ms** on Bloodboxer and **164.1 ms** on Firecracker. The
previous Bloodboxer build was faster than the new one at 50 clones.

Intel Core i7-7700, Linux 7.1.6, Debian 13, systemd 257, KVM, Blood
0.0.25, Clang 19 and Linux 6.1.155 guest. The previous binary is the
published [pre-hardening code](https://github.com/Shelter41/bloodboxer/commit/f30ac19c943d177f4ddf035a191fceaebb0561c7).
The reference is the official x86-64 [Firecracker v1.19.0 release](https://github.com/firecracker-microvm/firecracker/releases/tag/v1.19.0)
with its default filters enabled. Both result files include hashes.

## New jail per boot

[Raw samples](jailed.json) · [Benchmark](../../scripts/benchmark-security.py)

The same systemd launcher, two vCPUs, 256 MiB guest RAM, host CPU quota
of two cores, 600 MiB memory limit, 64 tasks and isolated TAP were used
for all three. These are fresh processes with warm input files. One warm-up
per binary, then nine measured rounds with rotating order. Medians in ms.

| Interval | Bloodboxer | Previous | Firecracker |
| --- | ---: | ---: | ---: |
| Launcher entry to first successful GET | 205.99 | 202.48 | 199.93 |
| InstanceStart through guest UDP marker | 133.65 | 120.08 | 118.11 |
| Launcher entry through marker | 352.41 | 328.82 | 329.87 |

Total time includes test peer setup and configuration. It excludes
teardown. Medians are calculated independently. The unmodified guest
obtains a V2 token before sending the marker. It does not run the clone
helper. The launcher applies the same host restrictions to the references.
Only the new Bloodboxer implements its additional jail-specific API checks.
Firecracker runs under this launcher without its own jailer. The harness
checks live filter counts on every thread against the systemd-only
baseline. Filter counts cannot establish equivalent policy strength.

## Warm elastic restores

[Raw samples](paired-security.json) · [Workload](../intel-checkpoint/README.md) ·
[Benchmark](../../scripts/benchmark-clones.py)

This comparison uses the direct API, **outside the systemd jail**. Both
Bloodboxer builds use paired checkpoints. The new build installs its
built-in filters. The previous build lacks them. The harness supplies
separate network namespaces before starting each timer. One vCPU, a
416 MiB tmpfs working set and a 256 MiB Ubuntu disk on RAM-backed XFS.
Bloodboxer grew from 512 to 768 MiB. Firecracker had 768 MiB fixed.
The stock benchmark guest uses fresh metadata and a verified synced disk
write. It does not use the new guest identity endpoint. Five rounds at
each concurrency, alternating order. Times in ms are median / nearest-rank
p95 across clones. Samples within a round share host load.

| Concurrent restores | Samples per VMM | Bloodboxer | Previous | Firecracker |
| ---: | ---: | ---: | ---: | ---: |
| 1 | 5 | 46.76 / 50.57 | 47.29 / 47.49 | 46.95 / 50.19 |
| 10 | 50 | 70.42 / 81.54 | 66.53 / 76.14 | 79.49 / 87.28 |
| 50 | 250 | 147.84 / 189.03 | 138.33 / 181.43 | 164.10 / 205.06 |

At 50 clones, command time after the network was ready measured 20.51 ms
for Bloodboxer, 17.37 ms for the previous build and 18.83 ms for Firecracker.
The differences include all build changes and host variation. They cannot
be attributed entirely to seccomp. An earlier development run before
reordering common KVM ioctl tests measured 171.44 ms versus 158.09 ms
for Firecracker at 50 clones. Repeated measurements on more machines
are needed before making a general speed claim.

## Reproduce

Use an isolated Linux x86-64 host with the [jailer prerequisites](../../SECURITY.md#run-a-jailed-api),
Python 3.12+, Clang, Linux headers, cpio, curl, procps, util-linux,
xfsprogs, e2fsprogs and tmpfs at /tmp. Build from the trusted source
tree with `./scripts/prepare-security.sh`. The two accounts in this example
must already be dedicated test users. Copy the fixture into protected
root-owned storage on the test host with the reference executables named
`baseline` and `firecracker`. Run from the fixture directory as root.

```sh
./scripts/test-security.py --users box01 box02
./scripts/test-jail-io.sh box01 box02
./scripts/benchmark-security.py --user box01 --rounds 9
```

The [security test](../../scripts/test-security.py) verifies failure to
install seccomp, private namespaces and devices, limits, peer rejection
with relaxed socket permissions, a dropped source address, and simultaneous
two-vCPU clones. The guest rejects the template token, consumes one fresh
identity, runs the Blood helper, verifies the hostname and machine ID and
executes a command. The harness kills one VM child and verifies the other
API stays up. The [block test](../../scripts/test-jail-io.sh) temporarily
mounts a new disposable XFS loop image visible to systemd and checks io.max
at 256 decimal MB/s each way. It checks kernel configuration, not sustained
physical throughput. Do not run these tests on a shared worker.

For the warm comparison prepare the [checkpoint fixture](../intel-checkpoint/README.md#reproduce)
and use the same release binary and reference executables from the
jailed benchmark. Run from that fixture directory.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/run-on-xfs.sh ./scripts/benchmark-clones.py --disk reflink --elastic --baseline ./baseline --baseline-paired --firecracker ./firecracker --counts 1 10 50 --rounds 5
```
