# First commands and snapshot latency on Intel KVM

The new synchronous writer reduced the first 1 GiB save from **325.40 ms
to 39.57 ms**. A directly restorable first Diff on Firecracker took
**37.09 ms**. Bloodboxer's existing asynchronous writer beat half of
Firecracker's interruption time for both the base and delta. The first
command and completed saves missed the half-time target.

![Median first reply and snapshot comparisons](../../.github/assets/intel-latency.png)

## First verified command

Each cell gives **median / nearest-rank p95** in milliseconds. One warm-up
and five rotating rounds per guest count and binary. The three experiments
ran separately. At one guest p95 is the slowest of five samples. At 50
guests the 250 samples share five waves of host load.

| Client and simultaneous guests | Bloodboxer | Previous | Firecracker v1.19.0 |
| --- | ---: | ---: | ---: |
| batch × 1 | 8.62 / 9.53 | 9.44 / 11.79 | 9.66 / 11.99 |
| batch × 10 | 18.68 / 22.91 | 19.86 / 24.95 | 21.53 / 28.68 |
| batch × 50 | 86.19 / 107.51 | 85.04 / 109.36 | 100.41 / 122.33 |
| compat × 1 | 9.19 / 11.50 | 9.51 / 9.56 | 9.46 / 12.00 |
| compat × 10 | 20.32 / 25.76 | 20.68 / 24.27 | 22.10 / 26.84 |
| compat × 50 | 93.78 / 109.83 | 99.94 / 111.44 | 105.00 / 123.55 |
| plain × 1 | 8.70 / 10.61 | 11.79 / 12.05 | 9.79 / 10.95 |
| plain × 10 | 19.12 / 24.02 | 22.97 / 26.81 | 24.07 / 30.97 |
| plain × 50 | 86.72 / 115.33 | 101.60 / 127.36 | 130.35 / 155.99 |

* [Batch](batch.json) uses the same Blood polling client and prestarted
  identity helper for all binaries. Both Bloodboxer builds claim prepared
  instances with a single PUT. The current build combines the one-use
  identity and metadata in a [versioned record](../../docs/guide.md#combined-activation-and-batch-clients).
  Previous Bloodboxer fetches them separately. Firecracker receives PUT
  metadata then PATCH resume and gets its fresh identity from ordinary
  V2 metadata.
* [Compat](compat.json) repeats the batch test using separate guest requests
  on the new build too. The guest checks one-shot consumption before
  readiness for separate Bloodboxer reads. The combined workload checks
  both old and new endpoints after the timed commands. Firecracker has
  no equivalent one-use check. The difference includes verification order.
* [Plain](plain.json) uses one Python client per guest, connecting after
  release. Only the new VMM uses a combined host claim and combined guest
  record here. The other binaries use the separate metadata and resume
  sequence. All still use the same staged helper.

At 50 guests the previous build with the same batch client was 1.15 ms
faster at the median. The new build had a slightly better p95. The data
do not establish a general advantage for the new record. Relative to the
batched Firecracker result the first reply still needs to fall from
86.19 to 50.20 ms. The batch API response alone is not a guest command.

| Batch, 50 guests | Bloodboxer | Previous | Firecracker |
| --- | ---: | ---: | ---: |
| prepare_ms | 1255.28 / 1370.14 | 1249.55 / 1360.08 | 1267.80 / 1386.95 |
| client_setup_ms | 1.58 / 1.70 | 1.78 / 1.84 | 1.87 / 1.98 |
| activate_ms | 7.07 / 36.86 | 8.84 / 34.11 | 19.10 / 41.18 |
| ready_ms | 68.97 / 100.14 | 70.31 / 104.90 | 88.94 / 119.09 |

Preparation includes the launcher, private disk and paused restore. Client
setup includes process startup, document framing and preconnection after
all guests are prepared. Both precede release. Activation, readiness and
first reply are cumulative from release. The first reply requires token
renewal, stale-token rejection, fresh entropy, hostname and machine ID,
fork/exec, a private file and directory sync and a verified UDP response.
The harness checks isolation, distinct identities and disk contents after
shutdown. One vCPU and 256 MiB per guest, 64 MiB ext4 disks on RAM-backed
XFS. The [older guest](../intel-isolated/README.md) started its identity
helper after restore and used different builds.

## First base and subsequent 64 MiB change

[Raw samples](persist.json). Two vCPUs, 1 GiB RAM, 64 MiB nonzero fill
before the first save. Dirty tracking enabled on all runs. The first Diff
after boot restores on its own on Firecracker. We verified this before
merging anything. The `full` key in that JSON series identifies the first
base operation. Subsequent deltas follow a drain of residual boot marks
and a guest rewrite of 64 MiB. The harness verifies the guest payload on
both restores. Firecracker merge is outside the save measurements.

| Operation and mode | Completion | Interruption |
| --- | ---: | ---: |
| full sync | 39.57 / 40.86 | 41.03 / 42.07 |
| full async | 57.46 / 59.49 | 11.23 / 11.72 |
| full before | 325.40 / 326.57 | 326.51 / 327.86 |
| full firecracker-first-diff | 37.09 / 38.36 | 38.40 / 39.81 |
| full firecracker | 557.73 / 560.99 | 558.95 / 562.33 |
| diff sync | 20.30 / 21.04 | 21.46 / 22.05 |
| diff async | 32.44 / 33.56 | 7.15 / 7.61 |
| diff before | 20.23 / 20.56 | 21.44 / 21.95 |
| diff firecracker-first-diff | 20.78 / 21.11 | 22.01 / 22.37 |
| diff firecracker | 20.74 / 20.79 | 22.08 / 22.24 |

Sync uses the new Auto writer. Before is the previous synchronous build.
Completion starts after pause at the save request, ending at success
or the first completed async status check (1 ms polling). Interruption
runs from the pause request to a successful ping after resume. The
asynchronous writer already existed. Its shorter interruption comes
with longer completion times. Its HTTP 202 response alone is insufficient
for restore.

## Background copy and bounded finalization

[Raw samples](precopy.json). The guest pings after resuming from the base
capture. The rewrite case also changes 64 MiB immediately, overlapping
Bloodboxer's forked writer. After the base completes, a second pause
captures the remaining changes. Current Bloodboxer uses
[finalization](../../docs/guide.md#finalizing-a-background-copy), previous
Bloodboxer uses an ordinary synchronous delta and Firecracker uses a
tracked first Diff and another Diff. Both pauses end at a verified ping.
Total starts at the initial pause and ends at the final save response.
The restore check runs afterwards. The ping workload skips the rewrite.

| Workload and VMM | Initial interruption | Guest rewrite wall time | Final interruption | Total to save |
| --- | ---: | ---: | ---: | ---: |
| ping bloodboxer | 11.75 / 12.22 | 0.00 / 0.00 | 2.21 / 2.54 | 60.24 / 62.73 |
| ping previous | 11.40 / 12.22 | 0.00 / 0.00 | 2.17 / 2.39 | 59.34 / 62.66 |
| ping firecracker | 37.99 / 39.92 | 0.00 / 0.00 | 2.17 / 2.37 | 39.52 / 41.45 |
| rewrite bloodboxer | 11.75 / 12.64 | 68.20 / 69.96 | 21.47 / 21.76 | 100.57 / 102.73 |
| rewrite previous | 11.70 / 12.47 | 68.50 / 71.06 | 21.08 / 21.75 | 100.78 / 104.08 |
| rewrite firecracker | 37.89 / 39.07 | 5.47 / 5.56 | 21.82 / 22.25 | 64.51 / 65.74 |

Copy-on-write can shift cost into guest writes. The rewrite took 68.20 ms
during the background save versus 5.47 ms after Firecracker's synchronous
base. This workload favors synchronous capture for total latency. The
dirty-byte limit bounds final payload size and cannot bound latency or
prevent earlier copy-on-write costs.

## Scope and reproduction

Intel Core i7-7700, Linux 7.1.6, Linux 6.1.155 guest, Blood 0.0.25.
The snapshot runs use tmpfs with one warm-up and 12 measured fresh boots
per mode, rotating order. Snapshot p95 is the maximum. All filesystems
are RAM-backed. These results exclude physical SSD durability, external
routing, application quiescence and production orchestration. The JSON
records binary hashes. The previous binary is the local lifecycle build
starting `f3a11420`. Both activation controls use the new guest fixture.

Build the command and jail fixtures with `./scripts/prepare-milestones.sh`
and `./scripts/prepare-security.sh`. On an isolated x86-64 KVM machine use
the [jail prerequisites](../intel-isolated/README.md), 50 exclusive
disposable accounts, tmpfs at /tmp and a reflink-capable loop filesystem.
From build/boot-fixture supply executables ./baseline and ./firecracker.

```bash
./scripts/test-jail-io.sh --benchmark --users bbtest{1..50} --counts 1 10 50 --commands 3 --rounds 5 --batch --combined
./scripts/test-jail-io.sh --benchmark --users bbtest{1..50} --counts 1 10 50 --commands 3 --rounds 5 --batch
./scripts/test-jail-io.sh --benchmark --users bbtest{1..50} --counts 1 10 50 --commands 3 --rounds 5 --combined
./scripts/test-dirty.py --precopy
./scripts/run-on-xfs.sh ./scripts/test-dirty.py --disk --precopy
./scripts/test-writer-space.sh
./scripts/benchmark-persist.py --before ./baseline --firecracker ./firecracker --firecracker-first-diff --runs 12
./scripts/benchmark-precopy.py --before ./baseline --firecracker ./firecracker --runs 12
```

The pre-copy tests independently reconstruct every guest RAM byte and
compare with Dense, Sparse and Auto captures at the same pause. They
cover zero overwrites, a rejected byte budget, retry, duplicate
finalization and a private root disk with an independent counter.
