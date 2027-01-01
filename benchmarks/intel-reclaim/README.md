# Host memory after a guest frees 704 MiB

A 1 GiB guest touched 768 MiB, released 704 MiB and kept 64 MiB live.
The guest then touched the released memory again. Its Linux RAM total
stayed constant across the workload in every trial.

With reporting enabled, median Bloodboxer PSS fell from 822.8 to 140.9 MiB
by the fifth second, a drop of 82.9%. Firecracker reached 143.0 MiB.
The two curves nearly overlap. With reporting disabled, both stayed
above 820 MiB. Reusing the memory took an extra 552 ms in Bloodboxer
and 588 ms in Firecracker on this workload.

![Process memory with and without free-page reporting](../../.github/assets/intel-reclaim.png)

Medians from [three trials per setting](paired.json). The first six
numeric columns are host proportional set size (PSS) in MiB or its
change. The drop is the median paired difference from just before
release to ten seconds later. The final column measures the next
allocation and verification over the serial console.

| VMM | Reporting | Before | 2 s | 4 s | 6 s | 10 s | Drop | Reuse (ms) |
| --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: |
| Bloodboxer | Off | 822.9 | 823.0 | 823.0 | 823.0 | 823.0 | -0.1 | 639.2 |
| Bloodboxer | On | 822.8 | 580.9 | 324.9 | 140.9 | 140.9 | 681.9 | 1191.4 |
| Firecracker | Off | 826.0 | 826.0 | 826.0 | 826.0 | 826.0 | 0.0 | 589.5 |
| Firecracker | On | 825.0 | 579.5 | 323.5 | 143.0 | 143.0 | 682.0 | 1177.7 |

## What this measures

- Intel Core i7-7700, Linux 7.1.6, Linux 6.1.155 guest, 2 vCPUs, 1 GiB
  boot RAM, no hotplug or autoscaling. One VM at a time. The order
  reverses on alternate rounds. Both VMMs used the same kernel,
  [initramfs workload](../../tests/reclaim-init.c) and command line.
- The guest writes a pattern to one byte per 4 KiB page, verifies it
  before release and calls `MADV_DONTNEED` inside the guest. The host
  samples `smaps_rollup` at one-second intervals. Bloodboxer includes
  its API supervisor and child. Firecracker v1.19.0 runs in one process.
- The guest verifies the retained pattern, checks zeroes on reuse,
  rewrites the freed pages and verifies the pattern again. Reusing
  discarded pages costs time because the host must back them again.
  These timings include guest work and serial round trips.
- The guest controls the timing and size of each report. Reported
  pages can include memory that was never resident. Process PSS
  excludes host kernel overhead and does not measure scheduler
  reservations or concurrent sandbox density.

## Snapshot check

In a separate Bloodboxer run with dirty tracking, the guest held
768 MiB across a Full save. A fresh process restored it, released
704 MiB, waited ten seconds and saved a Diff. The test inspected
the delta directly and found **174,944 pages** with a nonzero
first byte in the base and an all-zero replacement. A second fresh
process restored the chain, checked the retained data and reused
the released range. The Diff was 875.5 MiB because this format
writes even fully zeroed dirty pages. The [device implementation](../../balloon.blood)
preserves the underlying private snapshot file.

## Reproduce

Run `./scripts/prepare-reclaim.sh` with Docker, curl and cpio. Copy
`build/boot-fixture/` to an isolated Linux x86-64 KVM host. Place
Firecracker v1.19.0 beside the Bloodboxer binary and run from that
directory with enough space for a full RAM image and its delta.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=intel-no-pmu
./scripts/benchmark-reclaim.py --firecracker ./firecracker --rounds 3 >paired.json
```

The CPU setting reproduces the Intel run. Use the default CPU detection
on other hardware. The [raw samples](paired.json) include executable
and fixture hashes. See the [usage guide](../../docs/guide.md#return-free-pages-to-the-host)
for driver requirements and API configuration.
