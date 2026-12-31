# First reply after a busy restore

On eight busy vCPUs, the [earlier tests](../intel-scheduling/README.md#first-reply-under-load)
found that the UART delivered a ping promptly even when the guest took
another 180 ms to answer. Linux was sometimes charging the paused interval
to the guest thread that printed the last counter report. With the new
[clock option](../../docs/guide.md#guest-time-while-paused), none of the
24 measured replies exceeded 50 ms.

## Host timings

Each VM ran one normal-priority counter loop per vCPU and a serial command
agent. We paused immediately after reading the counters, waited 80 ms,
saved a full snapshot and checked progress on the source. We loaded a new
VM paused, waited 80 ms and resumed it. Timing starts at the resume
request and ends at the first correct ping reply. It includes the API
round trip and excludes both holds, save and load.

Times are host milliseconds. Pause, save, resume API and reply are medians.
The maximum and count over 50 ms describe the observed replies. Each row
has one discarded warm-up. The three binaries rotated order across trials.

| vCPUs | Build | Pause | Save | Resume API | Reply | Maximum | Over 50 ms |
| ---: | --- | ---: | ---: | ---: | ---: | ---: | ---: |
| [8](load-8.json) | Previous | 0.91 | 112.92 | 1.06 | 12.94 | 189.19 | 5/24 |
| 8 | Freeze | 0.97 | 112.89 | 1.12 | 10.51 | 28.21 | 0/24 |
| 8 | Firecracker | 1.71 | 152.90 | 3.67 | 11.83 | 94.91 | 3/24 |
| [2](load-2.json) | Previous | 0.37 | 108.95 | 0.90 | 7.19 | 7.62 | 0/7 |
| 2 | Freeze | 0.37 | 110.05 | 0.92 | 6.77 | 7.27 | 0/7 |
| 2 | Firecracker | 0.41 | 144.07 | 1.75 | 7.63 | 9.97 | 0/7 |

Median pause and resume were each about 0.06 ms longer with freezing
at eight vCPUs. At two vCPUs, even the previous build had no
long replies. These small samples on one machine cannot establish a
latency bound.

## What happened inside the guest

With `--guest-time`, [PID 1](../../tests/command-init.c) reads
`CLOCK_MONOTONIC` and `CLOCK_THREAD_CPUTIME_ID` before printing counters,
when that write sequence returns and when the ping arrives in userspace.
The host fetches these readings after timing the reply. A write can be
visible on the host while the guest is still inside the write system call.

In the [80 ms trace](trace-8.json), three previous-build replies took
186–187 ms. The agent accumulated 189–191 ms of guest CPU time and
368–372 ms of guest monotonic time around that counter report. All three
pings reached guest userspace within 0.3 ms of finishing the report.
This is consistent with the guest scheduler charging the agent for time
when its vCPU was parked and then running competing workers first.

Doubling both holds to 160 ms produced a [354 ms reply](initial-long-8.json)
with 352 ms charged to the agent in the original two-way test. The
[three-way repeat](long-8.json) had no such outlier on either Bloodboxer
build and one 175 ms Firecracker reply. Scheduling varies between runs.

The [same-binary comparison](modes-8.json) isolates clock policy. With
80 ms holds, two of twelve elapsed-mode replies exceeded 180 ms. Freezing
gave a 9.19 ms median and an 18.09 ms maximum. Firecracker measured
10.66 ms and 14.45 ms respectively. It had the lowest maximum in this run.

## Reproduction

The host was an Intel Core i7-7700 with Linux 7.1.6 and a fixed TSC.
All guests used Linux 6.1.155, 256 MiB and a serial initramfs. Bloodboxer
used Blood 0.0.25, two runtime threads and `portable-avx2`. Firecracker
v1.19.0 used its own CPU defaults. Both VMMs verified progress on every
vCPU before pause, on the resumed source and on the restored guest.

The previous build is [771cbbf](https://github.com/Shelter41/bloodboxer/commit/771cbbfbbeb1b991f0d1e2ee7e5a34c728c8a870).
It predates the clock setting and always uses elapsed time. The measured
candidate explicitly selected `freeze` before it became the default.
The JSON files include executable and guest hashes. In `modes-8.json`,
`baseline` is the same candidate with `elapsed`. In `initial-long-8.json`,
`bloodboxer` is the previous build. All other three-way reports use
`baseline` for the previous build and `bloodboxer` for the candidate.

Run [prepare-commands.sh](../../scripts/prepare-commands.sh) from the project
root. On an idle x86-64 KVM host supporting the profile, run the following
from the prepared `build/boot-fixture` directory. Supply the reference and
previous executable paths. The script runs both policy checks and the
rotating benchmarks. It uses the current guest for all trials. The two
original uninstrumented reports used the earlier command guest to keep
its binary identical to the previous workload.

```sh
./scripts/benchmark-resume.sh "$FIRECRACKER" "$PREVIOUS_BLOODBOXER" results
```

The [clock test](../../scripts/test-pause-clock.py) checks monotonic time
on both sides of repeated pauses, duplicate snapshot errors, two restores
and a running interval. The test does not measure skew between vCPUs.
Scaled TSCs and AMD hosts need separate validation.
