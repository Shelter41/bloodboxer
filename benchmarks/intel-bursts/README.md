# Elastic growth from 512 MiB and 50 simultaneous requests

Bloodboxer reached 4 GiB from a 512 MiB guarantee and verified 3 GiB of
live data in all three trials. The previous build lost the worker in all
three. Firecracker v1.19.0 used fixed 4 GiB guests. It completed the
single-guest workload faster.

[Raw measurements and hashes](bursts.json) · [Idle CPU samples](reporter.json) ·
[Guest kernel diagnostic](previous-kernel.txt)

## One job keeps its pages

The [harness](../../scripts/benchmark-bursts.py) grows an anonymous working
set through 416, 656, 992, 1,552, 2,336 and 3,072 MiB without releasing
pages. The guest checks a byte per 4 KiB page before each increase, then
rechecks that byte on every page at the end. Bloodboxer waits for
the driver to reach each target before the next step. Timings include
these waits and diagnostic queries, ending at the last allocation before
the final verification. Boot is excluded. Table values are medians.

| VMM | Free in kernel zones after 416 MiB | After 1,552 MiB | Time to touch 3 GiB |
| --- | ---: | ---: | ---: |
| Previous Bloodboxer | 44.1 MiB | 11.6 MiB | Worker killed at the 2,336 MiB step |
| Bloodboxer | 113.5 MiB | 81.8 MiB | 3.711 s |
| Firecracker, fixed | 3,491.4 MiB | 2,363.4 MiB | 3.430 s |

The guest sums free pages outside the Movable zone from
`/proc/zoneinfo`. These counts show remaining space. In a separate
verbose boot of the previous build with
its original reporter, Linux logged a `vmemmap` allocation failure and
virtio-mem error -12. The device had plugged 2,688 of the requested
3,584 MiB despite the pool admitting the full request. The worker died
shortly afterwards.

With earlier growth at 70% on small elastic guests, Linux can place
more of the initial working set in movable RAM. After verification the
worker kept 64 MiB. The device returned to 512 MiB and the charge to
640 MiB in 13.23 s with a one-second idle delay per step.
A faster allocation or a denied grant can still exhaust guest RAM.

## Fifty guests competing for fourteen grants

Each guest held 64 MiB, then all 50 started growing to 416 MiB together.
Each ran one simultaneous gzip command on 32 MiB of synthetic logs once
the pool settled. The command includes dispatch, fork, exec, the pipe,
verification and reply. PSS is the sum of process proportional set sizes
before gzip, including Bloodboxer supervisors. Allocation time excludes
waiting for the pool to settle. The p95 is the 48th of 50 sorted times.

| VMM | Loaded PSS | Median allocation | Median gzip | p95 gzip |
| --- | ---: | ---: | ---: | ---: |
| Previous Bloodboxer | 22.70 GiB | 4,372.3 ms | 1,289.8 ms | 1,371.1 ms |
| Bloodboxer | 22.70 GiB | 4,372.2 ms | 1,345.2 ms | 1,374.9 ms |
| Firecracker, fixed | 29.45 GiB | 4,198.1 ms | 1,315.3 ms | 1,360.1 ms |

Bloodboxer used 22.9% less PSS than the fixed-size reference.
The previous elastic build had a similar footprint. Median gzip took
2.3% longer than Firecracker in this run. This is one batch
per VMM on an eight-thread host. PSS excludes some host kernel memory.
These measurements do not establish maximum density or a speed advantage.

The 35,584 MiB pool allowed 50 guarantees of 512 MiB plus 128 MiB
overhead each and 3,584 MiB to share. Fourteen guests received 256 MiB each. The pool
reported 36 waiting guests requesting 9,216 MiB in total. After gzip only
guests with a grant released their pages. Every guest received a grant
within 7.63 s of starting handoff. The charge returned to 32,000 MiB
after 10.55 s, with no pending demand. All guests verified their retained
64 MiB. The earlier build took 10.59 s to settle. The pool has no FIFO
guarantee. Firecracker has no equivalent shared admission in this test.

## Idle cost of the reporter

The [idle comparison](../../scripts/benchmark-reporter.py) kept 40
guests running concurrently, ten per VMM and reporter combination.
Each had 512 MiB at boot and held 64 MiB. After two seconds of settling,
the harness sampled host thread runtime from `schedstat` for 15 seconds.
Values are median CPU milliseconds per wall second per VM, including
guest execution and the Bloodboxer supervisor where applicable.

| VMM | Previous guest image | Updated guest image |
| --- | ---: | ---: |
| Bloodboxer | 3.21 | 3.13 |
| Firecracker | 3.17 | 3.14 |

The updated guest includes the zone diagnostic and the new reporter.
The 25 ms checks run only at 25–69% utilization on small guests.
Guests sitting in that range can incur extra wakeups even between jobs.
The low-use idle measurement excludes that cost.

## Reproduce

Tested on an isolated Intel Core i7-7700, 64 GB, Linux 7.1.6 with KVM,
Blood 0.0.25, a Linux 6.1.155 guest, one vCPU per guest and no guest swap.
The growth and burst comparisons use the same updated initramfs on all
three VMMs. Both Bloodboxer builds use elastic reservations. Firecracker
starts at the configured ceiling with free-page reporting and skips
pool and hotplug queries. All three execute the guest reporter.

Build with `./scripts/prepare-reservation.sh` and copy
`build/boot-fixture/` to an isolated Linux x86-64 KVM host. Supply
the previous Bloodboxer executable and reservation guest as `baseline`
and `old.cpio`, and Firecracker v1.19.0 as `firecracker`. Run from that
directory. Check available host memory before running the 50-guest test.

```sh
export BLOOD_THREADS=2 BLOODBOXER_CPU=host
./scripts/test-memory-pool.py
./scripts/benchmark-reservation.py --check
./scripts/benchmark-bursts.py --baseline ./baseline --firecracker ./firecracker >bursts.json
./scripts/benchmark-reporter.py --previous-guest old.cpio --firecracker ./firecracker >reporter.json
```

For a smaller contention test, pass `--guests 5 --grants 2` to
`benchmark-bursts.py`. The separate idle test always uses 40 guests.
