# Elastic sandbox reservations on Intel KVM

Fifty Bloodboxer VMs with a 512 MiB guarantee and 4 GiB ceiling reserved
31.25 GiB at startup. Each VM accounted for 512 MiB of boot RAM plus
128 MiB of host overhead. Five grew to 1,152 MiB each, bringing the
aggregate charge to 34.375 GiB. After release it returned to 31.25 GiB.
A workload can exceed its guarantee only while the host has room.

At the same overhead allowance, reserving 4 GiB upfront would require
206.25 GiB for these 50 VMs. That is a sizing calculation. The fixed
Firecracker control ran without a reservation manager and only touched
part of its configured memory.

![Aggregate process PSS in the density comparison](../../.github/assets/intel-reservation.png)

## Measurements

[Raw samples and hashes](paired.json) from one increasing cohort per
configuration on an Intel Core i7-7700, Linux 7.1.6, Linux 6.1.155 guest,
one vCPU per VM. Bloodboxer used Blood 0.0.25, two Blood threads and
the host CPU profile. The earlier Bloodboxer [host pool build](../intel-pool/README.md)
was configured with equivalent devices and policy through separate API
calls. Unmodified Firecracker v1.19.0 used fixed 4 GiB guests. All three
ran the same guest kernel, reporter, initramfs, command line and free-page
reporting. The test shortens the shrink delay to one second.

| Guests | Configuration | Active | Loaded PSS (GiB) | Idle PSS (GiB) | Median gzip (ms) |
| ---: | --- | ---: | ---: | ---: | ---: |
| 10 | Elastic profile | 1 | 1.68 | 1.10 | 159.4 |
| 10 | Earlier Bloodboxer | 1 | 1.68 | 1.10 | 158.8 |
| 10 | Firecracker fixed | 1 | 3.03 | 2.47 | 156.6 |
| 25 | Elastic profile | 3 | 4.49 | 2.74 | 163.3 |
| 25 | Earlier Bloodboxer | 3 | 4.49 | 2.74 | 162.3 |
| 25 | Firecracker fixed | 3 | 7.86 | 6.17 | 164.4 |
| 50 | Elastic profile | 5 | 8.40 | 5.47 | 172.5 |
| 50 | Earlier Bloodboxer | 5 | 8.40 | 5.47 | 174.4 |
| 50 | Firecracker fixed | 5 | 15.14 | 12.33 | 166.6 |

- The cohort starts with 10 live guests, then grows to 25 and 50.
  Each keeps 64 MiB resident. At each checkpoint about 10% of guests
  touch 416 MiB and then 656 MiB. The harness waits for elastic capacity
  at each step. It checks retained data after release in every guest.
- Loaded PSS is the sum of proportional set sizes before compression,
  including the Bloodboxer API supervisors. Idle PSS is sampled eight
  seconds after the active guests return to 64 MiB. Neither metric
  includes every host kernel allocation.
- Active guests run three concurrent batches. Each [command](../../tests/elastic-workload.h)
  forks and executes gzip at level 1 on 32 MiB of repeated log records.
  The timer includes guest command dispatch, process creation, the pipe,
  compression, a memory integrity check and serial reply. It excludes
  boot, memory ramp and waits for automatic growth. The table gives
  the median across all active guests and batches at each checkpoint.
- These are synthetic inputs with a real gzip executable. The comparison
  tests operation at these counts, not maximum safe density. It does not
  test synchronized multi-GiB allocations by every guest. The profile
  composes the prior devices, so differences from the earlier build
  should be treated as run-to-run variation.

## Growth and reclaim

The [follow-up experiment](../intel-bursts/README.md) tests earlier
growth with an updated guest reporter on this workload.

The separate single-VM check uses a pool with room for the full 4 GiB
plus overhead. Both runs touched and verified 3 GiB of data, released
all but 64 MiB and returned to their initial pool charge.

| Boot RAM | Workload | Peak plugged capacity including boot RAM | Final charge |
| ---: | --- | ---: | ---: |
| 512 MiB | Two jobs, with snapshot and restore during the first | 4,096 MiB | 640 MiB |
| 1,152 MiB | One continuously growing job | 4,096 MiB | 1,280 MiB |

With the smaller guarantee, the first job touched 416 MiB and then
656 MiB. It released all but 64 MiB before the next job started.
Keeping those early pages live throughout growth could stall hotplug
near 3 GiB. Linux failed to allocate page metadata from non-movable
memory even though the pool admitted the full request. The larger
guarantee left enough space for this particular workload. The pool
charges a pending request until the guest completes it or the VM exits.

## Reproduce

Run `./scripts/prepare-reservation.sh` with Docker, curl and cpio.
Copy `build/boot-fixture/` to an isolated Linux x86-64 KVM host.
This run used a 64 GB host. The benchmark creates a temporary pool sized
for all guarantees plus 3,584 MiB of shared bursts. Use `--sizes 10`
on smaller hosts after checking available RAM. Place the reference
binaries alongside Bloodboxer, then run in that directory.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/test-kvm.sh --binary ./bloodboxer
./scripts/benchmark-reservation.py --check
./scripts/benchmark-reservation.py --firecracker ./firecracker --baseline ./baseline >paired.json
```

Omit `--baseline ./baseline` to skip the earlier build. The separate
lifecycle check exercises configuration, snapshot admission and resize.
See [the guide](../../docs/guide.md#elastic-sandbox-reservations) for the
profile and operational limits.
