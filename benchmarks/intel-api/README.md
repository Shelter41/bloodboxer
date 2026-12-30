# Native API startup and restore

Starting Bloodboxer with its native Unix HTTP API and restoring through the
first verified guest reply took **13.76 ms median**, down from **79.68 ms**
with the Python supervisor. The native version finished sooner in all 30
pairs. The saving came from opening the API socket sooner. Once the socket
was available, the original supervisor completed the request faster.

## Results

Intel Core i7-7700, Linux 7.1.6 host, x86-64 KVM, one vCPU, 256 MiB and the
minimal Linux 6.1.155 guest. Blood 0.0.25, Python 3.13.5 and Firecracker
v1.19.0. Files were on tmpfs with warm caches. Bloodboxer used the optional
`intel-no-pmu` profile. Each trial launched a fresh process and restored a
serial guest from a full memory snapshot. Units are host wall-clock ms.

| API | Launch to socket p50 | Request to guest reply p50 | Launch to guest reply p50 | Launch to guest reply p95 |
| --- | ---: | ---: | ---: | ---: |
| [Bloodboxer, original Python API](paired.json) | 70.93 | 8.87 | 79.68 | 83.84 |
| [Bloodboxer, native API](paired.json) | 1.39 | 12.32 | 13.76 | 16.00 |
| [Firecracker](firecracker.json) | — | 13.88 | 15.33 | 17.98 |

The paired run alternated order each round. Both supervisors used the same
Bloodboxer executable, snapshot state, RAM file and guest agent. One warm-up
per path preceded the 30 measured rounds. Firecracker ran separately with
the same kernel, initramfs and command line, using its own snapshot format.
Its launch-to-reply range of 11.28–17.98 ms overlaps Bloodboxer's
8.85–16.26 ms. This is a single-host comparison. It cannot establish a
general advantage over Firecracker or isolate the cost of a language.

Launch starts before creating the API process. Socket readiness is the first
observation of the Unix socket path, polled at 100 µs intervals. Request
timing starts before connecting and sending PUT /snapshot/load with immediate
resume. Both reply measurements end after the host verifies the guest's
one-byte serial response. This excludes snapshot creation, disk cloning and
shutdown. A ping verifies responsiveness. It does not include launching a
program inside the guest. The table uses independent medians and nearest-rank
p95, so the columns need not add up.

## If the API is already running

The [delayed-request series](settled.json) waited 100 ms after observing each
socket. Request to verified guest reply took 13.43 ms median with the native
API and 9.43 ms with Python. The delay is included only in the launch totals.
The native supervisor starts a separate child at load time. The difference
after socket creation needs profiling before attributing it to JSON parsing,
child startup, host scheduling or KVM.

The [writable ext4 test](disk.json) measured 9.43 ms median and 14.40 ms max
from native API launch to guest reply across 12 trials. Preparing a private
disk copy happened outside the timer. Each clone also passed a separate
counter and persistence check. The test covers one root device and a serial
guest. TAP and vsock state remain unsupported for snapshotting.

## Reproduce

Run `./scripts/prepare-milestones.sh` on the build machine. On the
[dedicated Linux KVM host](../intel-milestones/README.md#reproduce), run
the following from the resulting `build/boot-fixture` directory.

```sh
./scripts/build-kernel.sh
./scripts/benchmark-api.sh /path/to/firecracker ./results
```

The [old Python supervisor](python-baseline.py) is retained solely as a
benchmark fixture. The runtime image contains only the native executable
on its base OS. JSON reports include sample timings and hashes of the tested
inputs. The script measures the same four cases with new snapshots on each run.
