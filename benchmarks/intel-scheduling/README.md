# CPU scheduling and device exits

At eight vCPUs the new dispatcher reduced median serial ping by **30.2%**
against the previous Bloodboxer build. Firecracker still completed serial
commands faster. The change did little for the longest replies after
restoring a busy guest.

The previous [SMP build](../intel-smp/README.md) sent one message in each
direction over a socketpair per CPU. Now workers publish exits on one
eventfd. [Blood](../../smp.blood) drains the ready CPUs in batches and
hands each run page back through a semaphore. The single-vCPU path,
snapshot format and guest hardware are unchanged. See the [handoff
protocol](../../docs/development.md#multiple-vcpus).

## Warm requests

Host wall time in microseconds, measured from request to complete reply.
The [command benchmark](../../scripts/benchmark-commands.py) rotated the
three binaries over six fresh boots each. Each case had ten warm-ups
and 40 measured requests per boot. These are pooled p50s over 240 requests.
Serial used an initramfs. Vsock used a fresh writable Ubuntu ext4 image
and transparent huge pages. Compare binaries within a row.

| Transport | vCPUs | Request | Previous | Bloodboxer | Firecracker v1.19.0 |
| --- | ---: | --- | ---: | ---: | ---: |
| [Serial](serial-4.json) | 4 | Ping | 208.40 | 185.74 | 175.96 |
| Serial | 4 | `/bin/true` | 898.93 | 840.00 | 706.45 |
| [Vsock](vsock-4.json) | 4 | Ping | 123.09 | 112.24 | 112.25 |
| Vsock | 4 | `/bin/true` | 597.58 | 593.77 | 605.13 |
| [Serial](serial-8.json) | 8 | Ping | 213.38 | 148.97 | 165.37 |
| Serial | 8 | `/bin/true` | 927.05 | 799.91 | 718.42 |
| [Vsock](vsock-8.json) | 8 | Ping | 354.34 | 300.75 | 323.09 |
| Vsock | 8 | `/bin/true` | 1,611.51 | 1,542.16 | 1,563.54 |

The eight-vCPU vsock result depends on the boot. Bloodboxer and
Firecracker each had one boot with a median near 600 µs for `/bin/true`
and five around 1,550–1,600 µs. Their pooled p95s were 1,750 and
1,674 µs respectively. Treat small differences as inconclusive.
Raw wall and guest timings in nanoseconds are available for
[serial 4](raw-serial-4.json), [serial 8](raw-serial-8.json),
[vsock 4](raw-vsock-4.json) and [vsock 8](raw-vsock-8.json).

## First reply under load

The [load benchmark](../../scripts/benchmark-smp.py) pins one counter
loop to every guest CPU and verifies progress before and after restore.
It checks that the paused VM stays quiet for 80 ms before taking a full
snapshot and again after loading it into a fresh process. The timer
starts with the resume request, excludes snapshot load and both holds,
and stops at the first correct serial reply. The API column measures
just the time to acknowledge that same request. Each binary had one
warm-up and six measured trials at four vCPUs or twelve at eight.

| vCPUs | Binary | Pause | Full save | Resume API | First reply | Slowest reply |
| ---: | --- | ---: | ---: | ---: | ---: | ---: |
| [4](load-4.json) | Previous | 0.38 | 112.41 | 0.81 | 9.80 | 14.15 |
| 4 | Bloodboxer | 0.37 | 105.96 | 0.87 | 7.47 | 12.92 |
| 4 | Firecracker | 0.43 | 150.04 | 2.08 | 7.12 | 7.93 |
| [8](load-8.json) | Previous | 0.46 | 113.17 | 0.91 | 9.53 | 187.19 |
| 8 | Bloodboxer | 0.96 | 119.91 | 0.91 | 9.80 | 190.78 |
| 8 | Firecracker | 2.70 | 150.86 | 3.58 | 11.17 | 14.08 |

Times are medians in milliseconds except the last column. At eight vCPUs,
the new build took longer to pause and save than the previous one.
Both had two replies above 170 ms. In a [separate run](short-8.json)
with both holds shortened to 5 ms, no reply exceeded 36 ms in nine trials
per binary. Both holds changed together, so this cannot isolate which
interval matters.

![Each Bloodboxer build has two slow replies with long holds and none with short holds](../../.github/assets/intel-scheduling.png)

In the new build's two slow trials, the resume API returned in under
1 ms. The dispatcher waited less than 0.15 ms for a host CPU and no
individual thread recorded more than 3.6 ms in the run queue. Linux
`schedstat` counters are sampled sequentially around the request.
They can miss unfinished waits and include work just after the reply.
They give little evidence for host CPU starvation as the sole cause.

## Where the time went

The [follow-up clock traces](../intel-resume/README.md) measured the CPU
time Linux charged to the guest agent and tested freezing the clock.

A [separate, instrumented run](ports-8.json) timed the host's read of the
ping, the reply to the guest's COM1 input instruction and the guest's
output instruction for `+`. The two slow responses reached the UART input
instruction in 1.35 and 5.57 ms. The next **181.11 and 189.63 ms** passed
between the input and output instructions. That interval includes guest
interrupt handling, scheduling and any further delay before the next
exit reaches the dispatcher. It cannot identify a specific kernel path.
[Trace rows](ports-8.txt) give the two intervals in microseconds, starting
with the warm-up. These samples stay separate from the release timings.

### Guest scheduling controls

We added a command to the [test guest](../../tests/command-init.c) to
reduce the priority of just the eight pinned loops. The agent kept its
normal priority. All three builds used the same updated guest in the
following tests, with 80 ms holds and nine measured trials per build.
Cells show median resume-to-reply time in milliseconds and the number
of replies above 50 ms.

| Guest workload | Previous | Bloodboxer | Firecracker |
| --- | ---: | ---: | ---: |
| [Normal priority](normal-8.json) | 9.16 (3/9) | 181.30 (7/9) | 10.94 (1/9) |
| [Counters at nice +10](background-8.json) | 24.88 (0/9) | 10.00 (0/9) | 10.72 (0/9) |
| [5 ms running before pause](settle-8.json) | 8.56 (0/9) | 10.01 (0/9) | 10.81 (0/9) |

In the last test the counters stayed at normal priority. The host waited
5 ms after receiving the counter report before asking the VM to pause.
That extra time is outside the resume measurement and would add to a
caller's total wait. The slowest Bloodboxer reply was 14.28 ms.

These results point to guest scheduling around the last console write
and pause. The slow cases varied enough between runs that the regression
in the normal-priority repeat needs further investigation. Neither changing
the guest workers' priority nor sleeping before pause is part of Bloodboxer.
The next check is to trace when the guest agent blocks on input and when
it next runs, with the original workload and no extra wait.

## Reproduce

One four-core, eight-thread Intel Core i7-7700 ran Linux 7.1.6 with
KVM. All guests used the pinned Linux 6.1.155 SMP kernel and 256 MiB.
Bloodboxer used `intel-no-pmu` with compatible hardware. Firecracker
v1.19.0 used its default CPU settings and guest SMT disabled. All three
binaries ran in rotation on the same host. The previous binary matches
the [original SMP measurements](../intel-smp/commands-4.json) by SHA-256.
Each report records its own build and guest hashes. The main comparison
used the original agent, before the guest scheduling controls were added.

Follow the [SMP fixture prerequisites](../intel-smp/README.md#verification-and-reproduction).
On the build machine, prepare the ordinary fixture and the optional
[test-only UART wrapper](../../tests/trace-uart.c).

```sh
./scripts/prepare-milestones.sh
./scripts/prepare-uart-trace.sh
```

From that fixture on an isolated Intel KVM host, supply Firecracker and
an earlier SMP binary. Keep the three workloads sequential.

```sh
export TMPDIR=/tmp BLOODBOXER_CPU=intel-no-pmu BLOOD_THREADS=2
./scripts/benchmark-scheduling.sh ./firecracker ./before results
./scripts/benchmark-smp.py --binary ./uart-trace --firecracker ./firecracker \
    --vcpus 8 --runs 12 --schedstat > results/ports-8.json 2> results/ports-8.txt
./scripts/test-snapshot.py --disk --vcpus 4 --memory-mib 4096 --runs 2 \
    --measure-api > results/disk-4.json
```

The [4 GiB disk test](disk-4.json) also checked clone isolation and
guest progress. For additional coverage, run the SMP checks linked above.
